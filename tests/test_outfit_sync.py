import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from PIL import Image, ImageDraw

from portrait_pet.catalog import MOTION_BY_KEY, TRANSFORM_COUNT
from portrait_pet.store import Library, ORIGINAL_OUTFIT, read_json, write_json
from portrait_pet.studio import Studio
from portrait_pet.workflow import Stopped, make_transform, standing_anchor, transform_sync_plan


class OutfitSyncTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project = Library(Path(directory.name)).create("站姿衔接")
        self.source = self.outfit(ORIGINAL_OUTFIT, "seagreen")
        self.target = self.outfit(self.project.create_outfit("新衣"), "slateblue")
        self.cancelled = threading.Event()
        self.progress = Mock()
        # Exercise the production coordinator without creating a GUI or loading credentials.
        self.studio = Mock(project=self.project, busy=False)
        self.studio.sync_transforms = partial(Studio.sync_transforms, self.studio)
        for name in ("generate", "inspect_art"):
            remote = patch(f"portrait_pet.workflow.{name}", side_effect=AssertionError("本地换装不能调用 API"))
            remote.start()
            self.addCleanup(remote.stop)

    @staticmethod
    def draw(path, color):
        path.parent.mkdir(parents=True, exist_ok=True)
        image = Image.new("RGBA", (200, 220))
        draw = ImageDraw.Draw(image)
        draw.rectangle((70, 80, 130, 205), fill=color)
        draw.ellipse((55, 20, 145, 108), fill="peachpuff")
        image.save(path)

    def outfit(self, outfit_id, color):
        sprite = uuid4().hex
        self.draw(self.project.portrait(sprite), color)
        self.project.add_portrait_candidate(outfit_id, sprite)
        self.project.select_outfit_version(outfit_id, sprite)
        return sprite

    def idle(self, sprite, color):
        folder = self.project.assets_for(sprite, "idle_stand") / uuid4().hex
        self.draw(folder / "f01.png", color)
        first = (folder / "f01.png").read_bytes()
        for number in range(2, MOTION_BY_KEY["idle_stand"].count + 1):
            (folder / f"f{number:02}.png").write_bytes(first)
        write_json(folder / "generation.json", {"note": "自然呼吸"})
        return folder.name

    def legacy_clip(self, source, target, model):
        root = self.project.transform_dir(source, target)
        folder = root / uuid4().hex
        folder.mkdir(parents=True)
        for number in range(1, 26):
            (folder / f"f{number:02}.png").touch()
        write_json(folder / "generation.json", {"model": model, "note": "银白 轻柔", "count": 25})
        write_json(root / "active.json", {"version": folder.name})

    def test_pair_update_replaces_both_playback_directions_and_keeps_prior_on_cancel(self):
        p, a, b = self.project, self.source, self.target
        self.legacy_clip(a, b, "local-outfit-sweep")
        self.legacy_clip(b, a, "other")
        self.assertNotEqual(p.transform_pair(a, b)[0], p.transform_pair(a, b)[1][::-1])
        for src, dst in [(a, b), (b, a)]:
            make_transform(p, src, dst, None, "", self.progress, self.cancelled)
            paths = p.transform_paths(src, dst)
            self.assertEqual(p.transform_pair(src, dst), (paths, paths[::-1]))
            self.assertEqual(p.transform_paths(dst, src, allow_reverse=True), paths[::-1])
            self.assertFalse(transform_sync_plan(p))
        old = p.transform_pair(a, b)
        self.cancelled.set()
        with self.assertRaises(Stopped):
            make_transform(p, a, b, None, "", self.progress, self.cancelled)
        self.assertEqual(p.transform_pair(a, b), old)

    def test_parallel_sync_obeys_dependencies_and_commits_in_queue_order(self):
        p, sprite = self.project, self.source
        planned = ["idle_stand", "nod", "heart", "jump", "wave"]
        barrier = threading.Barrier(3, timeout=5)
        def render(project, version, motion, provider, note, report, cancel):
            if motion.key == "idle_stand":
                return self.idle(sprite, "teal")
            self.assertTrue(project.motion_paths("idle_stand", version))
            if motion.key in planned[1:4]:
                barrier.wait()
            else:
                self.assertIn("nod", p.data["motion_versions"][sprite])
            ident = uuid4().hex
            write_json(p.assets_for(sprite, motion.key) / ident / "generation.json", {})
            report("审核")
            return ident
        with patch("portrait_pet.studio.make_motion", side_effect=render):
            count = Studio.generate_clips(self.studio, p, None, p.outfits()[:1], planned,
                                          {}, set(), self.progress, self.cancelled, sync=True)
        self.assertEqual(count, 5)
        for signal in (self.studio.motion_started, self.studio.motion_saved):
            self.assertEqual([call.args[0] for call in signal.emit.call_args_list], planned)
        self.assertEqual(list(p.data["motion_versions"][sprite]), planned)

    def test_parallel_sync_keeps_successful_siblings_and_stops_dispatch_on_failure_or_cancel(self):
        p, sprite = self.project, self.source
        p.select_motion("idle_stand", self.idle(sprite, "teal"), sprite)
        planned = ["nod", "heart", "jump", "wave"]
        for stop in [False, True]:
            barrier = threading.Barrier(3, timeout=5)
            def render(project, version, motion, provider, note, report, cancel):
                barrier.wait()
                if motion.key == "nod":
                    if stop:
                        cancel.set()
                        raise Stopped("取消")
                    raise RuntimeError("审核失败")
                ident = uuid4().hex
                write_json(p.assets_for(sprite, motion.key) / ident / "generation.json", {})
                return ident
            with patch("portrait_pet.studio.make_motion", side_effect=render) as make:
                with self.assertRaises(Stopped if stop else RuntimeError):
                    Studio.generate_clips(self.studio, p, None, p.outfits()[:1], planned,
                                          {}, set(), self.progress, self.cancelled, sync=True)
                self.assertEqual(make.call_count, 3)
            self.assertEqual(set(p.data["motion_versions"][sprite]), {"idle_stand", "heart", "jump"})

    def test_only_enabled_complete_standing_versions_supply_endpoints(self):
        p, a, b = self.project, self.source, self.target
        p.select_motion("idle_stand", self.idle(a, "teal"), a)
        p.select_motion("idle_stand", self.idle(b, "plum"), b)
        start = p.motion_paths("idle_stand", a)[0]
        p.motion_paths("idle_stand", b)[-1].unlink()
        make_transform(p, a, b, None, "无特效", self.progress, self.cancelled)
        paths = p.transform_paths(a, b)
        self.assertEqual(paths[0].read_bytes(), start.read_bytes())
        self.assertEqual(paths[-1].read_bytes(), p.portrait(b).read_bytes())
        info = read_json(paths[0].parent / "generation.json")
        self.assertEqual(info["anchors"], {"source": start.relative_to(p.folder).as_posix(),
                                           "target": p.portrait(b).relative_to(p.folder).as_posix()})
        self.assertFalse(transform_sync_plan(p))
        p.set_playback(a, "idle_stand", False)
        self.assertEqual(standing_anchor(p, a), p.portrait(a))
        self.assertEqual(transform_sync_plan(p), [(a, b, "无特效")])

    def test_revising_both_outfits_refreshes_one_local_clip_in_the_same_task(self):
        p, a, b = self.project, self.source, self.target
        self.legacy_clip(a, b, "local-outfit-sweep")
        self.legacy_clip(b, a, "old-remote-model")
        remote = p.transform_paths(b, a)
        with patch("portrait_pet.studio.make_motion", side_effect=[self.idle(a, "teal"), self.idle(b, "plum")]), \
                patch("portrait_pet.studio.make_transform", wraps=make_transform) as rebuild:
            count = Studio.generate_clips(self.studio, p, None, p.outfits(), ["idle_stand"], {}, {"idle_stand"},
                                          self.progress, self.cancelled)
        self.assertEqual(count, 2)
        self.studio.start_job.assert_not_called()
        self.studio.transform_saved.emit.assert_called_once_with(a, b)
        self.assertEqual(rebuild.call_count, 1)
        paths = p.transform_paths(a, b)
        self.assertEqual(len(paths), TRANSFORM_COUNT)
        self.assertEqual(read_json(paths[0].parent / "generation.json")["note"], "银白 轻柔")
        for path, sprite in ((paths[0], a), (paths[-1], b)):
            self.assertEqual(path.read_bytes(), p.motion_paths("idle_stand", sprite)[0].read_bytes())
        self.assertEqual(p.transform_paths(b, a), remote)
        self.assertFalse(transform_sync_plan(p))

    def test_sync_one_outfit_then_change_or_disable_standing_pose(self):
        p, a, b = self.project, self.source, self.target
        c = self.outfit(p.create_outfit("其他"), "coral")
        self.legacy_clip(a, b, "local-outfit-sweep")
        self.legacy_clip(a, c, "local-outfit-sweep")
        unrelated = p.transform_paths(a, c)
        with patch("portrait_pet.studio.make_motion", return_value=self.idle(b, "plum")):
            Studio.generate_clips(self.studio, p, None, [p.outfits()[1]], ["idle_stand"], {}, set(),
                                  self.progress, self.cancelled, sync=True)
        reverse = p.transform_paths(b, a, allow_reverse=True)
        self.assertEqual(reverse[0].read_bytes(), p.motion_paths("idle_stand", b)[0].read_bytes())
        self.assertEqual(p.transform_paths(a, c), unrelated)
        Studio.standing_changed(self.studio, {b})
        self.studio.start_job.assert_not_called()
        p.select_motion("idle_stand", self.idle(b, "navy"), b)
        Studio.standing_changed(self.studio, {b})
        self.studio.start_job.assert_called_once()
        task, _, trigger = self.studio.start_job.call_args.args
        self.assertIs(trigger, self.studio.wardrobe_page.submit_transform)
        self.assertEqual(p.transform_paths(b, a, allow_reverse=True), reverse)
        self.cancelled.set()
        with self.assertRaises(Stopped):
            task(self.progress, self.cancelled)
        self.assertEqual(p.transform_paths(b, a, allow_reverse=True), reverse)
        self.cancelled.clear()
        self.assertEqual(task(self.progress, self.cancelled), 1)
        self.assertFalse(transform_sync_plan(p, {b}))
        p.set_playback(a, "idle_stand", False)
        Studio.standing_changed(self.studio)
        self.assertEqual(self.studio.start_job.call_args.args[0](self.progress, self.cancelled), 2)
        self.assertEqual(p.transform_paths(a, b)[-1].read_bytes(), p.portrait(b).read_bytes())
        self.assertFalse(transform_sync_plan(p))
