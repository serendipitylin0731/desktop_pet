import tempfile
import json
import threading
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

from portrait_pet.catalog import ASSETS, IDLE_BREATH_FRAMES, MOTIONS, MOTION_BY_KEY, TRANSFORM_COUNT, TRANSFORM_FRAME_MS, generation_order
from portrait_pet.idle import idle_frames
from portrait_pet.imaging import atlas_tiles, load_photo, portrait_image, target_photo
from portrait_pet.prompts import portrait_prompt, portrait_requirements
from portrait_pet.seedream import GenerationError, Provider, data_uri
from portrait_pet.review import inspect_art
from portrait_pet.store import Library, write_json
from portrait_pet.workflow import Stopped, make_motion, make_portrait, make_transform


def render_fixture(grid=1, missing=None, background="#f92be3"):
    side = 268
    img = Image.new("RGB", (grid * side, grid * side), background)
    draw = ImageDraw.Draw(img)
    for idx in range(grid * grid):
        if idx == missing:
            continue
        x, y = idx % grid * side, idx // grid * side
        draw.ellipse((x + 91, y + 34, x + 177, y + 116), fill="#53403A")
        draw.rounded_rectangle((x + 105, y + 105, x + 162, y + 226), 15, fill="#536d64")
        draw.rectangle((x + 105, y + 169, x + 126 + idx, y + 223), fill="#43332f")
    out = BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def idle_pair_fixture():
    sheet = Image.new("RGB", (800, 800), "#ff00ff")
    draw = ImageDraw.Draw(sheet)
    for col in (0, 1):
        x = col * 400
        draw.rounded_rectangle((x + 135, 290, x + 265, 692), 15, fill="#536d64")
        draw.ellipse((x + 103, 110, x + 297, 317), fill="#f8ceae")
        for eye in (x + 163, x + 237):
            if col:
                draw.line((eye - 11, 237, eye + 11, 237), fill="#50332f", width=3)
            else:
                draw.ellipse((eye - 11, 225, eye + 11, 246), fill="#50332f")
        # An incidental redraw in the closed key must never move the mouth or shoes.
        draw.line((x + 189, 277 + 7 * col, x + 211, 277 + 7 * col), fill="#895149", width=3)
    out = BytesIO()
    sheet.save(out, "PNG")
    return out.getvalue()


def pose_grid_fixture(side=2):
    pose = Image.open(BytesIO(idle_pair_fixture())).crop((0, 65, 400, 735)).resize((230, 380))
    sheet = Image.new("RGB", (400 * side, 400 * side), "#ff00ff")
    for i in range(side * side):
        sheet.paste(pose, ((i % side) * 400 + 85, (i // side) * 400 + 10))
    out = BytesIO()
    sheet.save(out, "PNG")
    return out.getvalue()


class PipelineTest(unittest.TestCase):
    def setUp(self):
        reviewer = patch("portrait_pet.workflow.inspect_art", return_value=[])
        self.review = reviewer.start()
        self.addCleanup(reviewer.stop)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name)
        self.library = Library(self.home)
        self.project = self.library.create("合成测试")
        self.config = Provider("test-only-key", "doubao-seedream-5-5-261028")
        self.cancelled = threading.Event()

    def test_visual_review_retries_with_feedback_and_never_publishes_a_rejection(self):
        self.project.source.write_bytes(render_fixture())
        self.review.side_effect = [["双鞋缺失，请画出鞋尖"], []]
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()) as api:
            version = make_portrait(self.project, self.config, "", None, self.cancelled)
        self.assertEqual(api.call_count, 2)
        self.assertIn("双鞋缺失", api.call_args.args[1])
        self.assertEqual(self.project.portrait_info(version)["review"]["attempts"], 2)
        self.review.side_effect = None
        self.review.return_value = ["坐姿不符"]
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()) as api:
            with self.assertRaisesRegex(GenerationError, "三次生成均未通过审核"):
                make_portrait(self.project, self.config, "", None, self.cancelled)
            self.assertEqual(api.call_count, 3)
        self.review.side_effect = GenerationError("审核暂不可用")
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()) as api:
            with self.assertRaisesRegex(GenerationError, "审核暂不可用"):
                make_portrait(self.project, self.config, "", None, self.cancelled)
            self.assertEqual(api.call_count, 1)
        self.assertEqual([p.name for p in self.project.portrait(version).parent.parent.iterdir()], [version])

    def test_reviewer_routes_credentials_and_fails_closed_on_invalid_verdict(self):
        im = Image.new("RGBA", (12, 12), "green")
        provider = Provider("generation-key", "generator", "deepseek-flash", "review-key")
        for verdict, valid in (({"passed": True, "issues": []}, True), ({"passed": False, "issues": []}, False)):
            body = {"choices": [{"message": {"content": json.dumps(verdict)}}]}
            with patch("portrait_pet.review.urllib.request.urlopen", return_value=BytesIO(json.dumps(body).encode())) as api:
                if valid:
                    self.assertEqual(inspect_art(provider, "test", [], [im]), [])
                else:
                    with self.assertRaises(GenerationError):
                        inspect_art(provider, "test", [], [im])
                request = api.call_args.args[0]
                self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
                self.assertEqual(request.get_header("Authorization"), "Bearer review-key")

    def test_motion_review_effort_and_abrupt_pose_changes(self):
        from portrait_pet.review import check_cadence
        from portrait_pet.prompts import motion_prompt
        provider = Provider("image", "seedream", "deepseek-flash", "review")
        reply = {"choices": [{"message": {"content": '{"passed":true,"issues":[]}'}}]}
        base = Image.new("RGBA", (128, 128), "#825f40")
        peak = base.copy()
        ImageDraw.Draw(peak).rectangle((20, 40, 72, 98), fill="white")
        with patch("portrait_pet.review.urllib.request.urlopen",
                   return_value=BytesIO(json.dumps(reply).encode())) as api:
            inspect_art(provider, "test", [], [base]*16)
            payload = json.loads(api.call_args.args[0].data)
            self.assertEqual(payload["thinking"]["type"], "enabled")
            self.assertEqual(payload["reasoning_effort"], "high")
            self.assertNotIn("temperature", payload)
        for key in ("heart", "surprised"):
            motion = MOTION_BY_KEY[key]
            self.assertEqual(len(motion.keyframes), 9)
            self.assertNotIn("四格只画", motion_prompt(motion, ""))
            with self.assertRaisesRegex(GenerationError, "跳回"):
                check_cadence(motion, [base]*4 + [peak] + [base]*11)
            with self.assertRaisesRegex(GenerationError, "变化过大"):
                check_cadence(motion, [base] + [peak]*14 + [base])
            reach = [Image.blend(base, peak, i/7) for i in range(8)]
            check_cadence(motion, reach + reach[::-1])

    def test_portrait_edit_uses_only_preview_and_retries_unmet_requests(self):
        note = "前面不用刘海，头发向两边披下来"
        base = "b" * 32
        path = self.project.portrait(base)
        path.parent.mkdir(parents=True)
        path.write_bytes(render_fixture())
        original = path.read_bytes()
        self.review.side_effect = [["第一项未完成，眉毛上方仍有一整片斜发"], []]
        # No source photo exists. Corrections must keep using the user's
        # selected version, not the previous failed attempt or a style sample.
        with patch("portrait_pet.workflow.generate", return_value=render_fixture(background="#ff00ff")) as api:
            version = make_portrait(self.project, self.config, note, base, self.cancelled)
        self.assertEqual(api.call_count, 2)
        for call in api.call_args_list:
            prompt, refs = call.args[1:3]
            self.assertEqual(refs, [data_uri(original, "png")])
            self.assertIn(note, prompt)
            self.assertIn("露出的额头", prompt)
            self.assertIn("两边都散开", prompt)
            self.assertNotIn("图2", prompt)
            self.assertNotIn("以图1为准", prompt)
        self.assertIn("仍有一整片斜发", api.call_args.args[1])
        self.assertEqual(self.review.call_args.args[2], refs)
        self.assertEqual(self.review.call_args.args[4], portrait_requirements(note))
        self.assertEqual(path.read_bytes(), original)
        info = self.project.portrait_info(version)
        self.assertEqual((info["base"], info["note"]), (base, note))
        self.assertEqual(info["review"]["attempts"], 2)
        self.assertEqual(info["review"]["requirements"], portrait_requirements(note))

    def test_custom_portraits_support_photo_and_unrelated_appearance_changes(self):
        self.assertIn("露出的额头", portrait_prompt("不要前面的刘海，改成头发向两边披下来", False, None))
        for note in ("不要去掉刘海", "不要齐刘海，改成空气刘海", "去掉眼镜，换成蓝色鞋子"):
            self.assertNotIn("露出的额头", portrait_prompt(note, False, "preview"))
        note = "换成深蓝色外套\n去掉眼镜，保留发夹"
        goals = ["换成深蓝色外套", "去掉眼镜", "保留发夹"]
        self.assertEqual(portrait_requirements(note), goals)
        self.project.source.write_bytes(render_fixture())
        self.project.selection.write_bytes(render_fixture())
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()) as api:
            first = make_portrait(self.project, self.config, note, None, self.cancelled)
            prompt, refs = api.call_args.args[1:3]
            self.assertEqual(len(refs), 3)
            self.assertIn("选中人物", prompt)
            self.assertLess(prompt.index(note), prompt.index("图1"))
            self.assertEqual(self.review.call_args.args[4], goals)
            make_portrait(self.project, self.config, "", first, self.cancelled)
            self.assertEqual(len(api.call_args.args[2]), 4)
            self.assertIn("图4", api.call_args.args[1])

    def test_portrait_review_requires_evidence_for_every_change(self):
        image = Image.new("RGBA", (48, 64), "teal")
        goals = ["去掉眼镜", "袖口换成白色"]
        first = {"id": 1, "met": True, "observed": "鼻梁上没有镜框"}
        second = {"id": 2, "met": True, "observed": "双侧袖口均为白色"}
        for checks, valid in (([first, second], True), ([first], False), ([first, first], False),
                              ([first, dict(second, observed="")], False), (None, False),
                              ([first, dict(second, met="true")], False)):
            verdict = {"passed": True, "issues": [], "checks": checks}
            body = {"choices": [{"message": {"content": json.dumps(verdict)}}]}
            with patch("portrait_pet.review.urllib.request.urlopen", return_value=BytesIO(json.dumps(body).encode())) as api:
                if not valid:
                    with self.assertRaises(GenerationError):
                        inspect_art(self.config, "立绘", [], [image], goals)
                    continue
                self.assertEqual(inspect_art(self.config, "立绘", [], [image], goals), [])
                messages = json.loads(api.call_args.args[0].data)["messages"]
                self.assertNotIn("影响播放", messages[0]["content"])
                self.assertIn("袖口换成白色", messages[1]["content"][0]["text"])
                self.assertEqual(sum(c["type"] == "image_url" for c in messages[1]["content"]), 2)
        verdict = {"passed": True, "issues": [], "checks": [first, dict(second, met=False, observed="袖口仍是黑色")]}
        body = {"choices": [{"message": {"content": json.dumps(verdict)}}]}
        with patch("portrait_pet.review.urllib.request.urlopen", return_value=BytesIO(json.dumps(body).encode())):
            issues = inspect_art(self.config, "立绘", [], [image], goals)
            self.assertIn("袖口仍是黑色", issues[0])
            self.assertIn("袖口换成白色", issues[0])

    def test_selection_crops_and_prioritizes_target(self):
        source = Image.new("RGB", (1200, 600), "#365314")
        ImageDraw.Draw(source).rectangle((700, 0, 1199, 599), fill="#b45309")
        mask = Image.new("L", source.size)
        ImageDraw.Draw(mask).rectangle((810, 24, 1100, 599), fill=255)
        out = target_photo(source, mask)
        self.assertLess(out.width, 450)
        self.assertEqual(out.getpixel((out.width // 2, out.height // 2)), (180, 83, 9))
        self.assertIs(source, target_photo(source, None))
        self.assertIs(source, target_photo(source, Image.new("L", source.size)))

    def test_portrait_and_atlas_have_clean_transparency(self):
        sprite = portrait_image(render_fixture(background="#e3417e"))
        self.assertEqual(sprite.size, (640, 640))
        self.assertEqual(sprite.getbbox()[3], 595)
        self.assertEqual(sprite.getpixel((0, 0))[3], 0)
        frames = atlas_tiles(render_fixture(4))
        self.assertEqual(len(frames), 16)
        self.assertNotEqual(frames[0].tobytes(), frames[-1].tobytes())
        with self.assertRaisesRegex(GenerationError, "第 8 格"):
            atlas_tiles(render_fixture(4, missing=7))

    def test_input_validation_rejects_mislabeled_format(self):
        path = self.home / "not-a-png.png"
        Image.new("RGB", (200, 200)).save(path, "GIF")
        with self.assertRaisesRegex(ValueError, "JPG"):
            load_photo(path)
        Image.new("RGB", (100, 200)).save(path, "PNG")
        with self.assertRaisesRegex(ValueError, "128"):
            load_photo(path)

    def test_version_workflow_and_exact_motion_counts(self):
        # Keep review stubs from retaining a complete set of PNGs in memory.
        self.addCleanup(self.review.reset_mock)
        self.project.source.write_bytes(render_fixture())
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()) as api:
            first = make_portrait(self.project, self.config, "保留围巾", None, self.cancelled)
            next_version = make_portrait(self.project, self.config, "保留嘴角微笑", first, self.cancelled)
        self.assertIn("围巾", api.call_args_list[0].args[1])
        self.assertIn("睁闭状态和遮挡", api.call_args_list[0].args[1])
        self.assertEqual(api.call_args.args[2], [data_uri(self.project.portrait(first).read_bytes(), "png")])
        self.project.data.update(portraits=[first, next_version], approved=first)
        self.project.save()
        for key in ("idle_stand", "idle_sit", "jump", "stand2sit", "stretch"):
            motion = MOTION_BY_KEY[key]
            if motion.is_idle:
                sheet = idle_pair_fixture()
            elif motion.keyframes:
                sheet = pose_grid_fixture(3 if len(motion.keyframes) == 9 else 2)
            else:
                sheet = render_fixture(4)
            with patch("portrait_pet.workflow.generate", return_value=sheet) as api:
                version = make_motion(self.project, first, motion, self.config, "动作轻一点", lambda _: None, self.cancelled)
            self.review.reset_mock()
            self.assertEqual(api.call_count, 1)
            prompt, refs = api.call_args.args[1:3]
            source, target = motion.postures
            before = self.project.portrait(first) if motion.is_idle else self.project.motion_paths(source, first)[0]
            self.assertEqual(refs[0], data_uri(before.read_bytes(), "png"))
            after = self.project.motion_paths(target, first)[0] if target != source else before
            self.assertEqual(refs[2:], [data_uri(after.read_bytes(), "png")] if source != target else [])
            self.assertIn("轻一点", prompt)
            self.assertIn(f"{1000 / motion.frame_ms:.1f} 帧/秒", prompt)
            self.assertIn(f"{motion.count * motion.frame_ms / 1000:.2f} 秒", prompt)
            self.assertIn(motion.timing_hint, prompt)
            self.project.select_motion(key, version)
            frames = self.project.motion_paths(key)
            self.assertEqual(len(frames), motion.count)
            self.assertEqual(frames[-1].name, f"f{motion.count:02}.png")
            if motion.is_idle:
                self.check_idle_cycle(frames)
            else:
                layout = {"stretch": "九张连续抬臂原画"}
                self.assertIn(layout.get(key, "九张关键姿势"), prompt)
                self.assertEqual(frames[0].read_bytes(), before.read_bytes())
                self.assertEqual(frames[-1].read_bytes(), after.read_bytes())
                if key == "stretch":
                    with Image.open(before) as img:
                        ref = np.asarray(img)[530:]
                    for path in frames:
                        with Image.open(path) as img:
                            np.testing.assert_array_equal(np.asarray(img)[530:], ref)
                    self.assertEqual(frames[2].read_bytes(), frames[-3].read_bytes())
                else:
                    self.assertGreater(len({path.read_bytes() for path in frames}), 3)
        with patch("portrait_pet.workflow.generate") as api, patch("portrait_pet.workflow.inspect_art") as reviewer:
            make_transform(self.project, first, next_version, None, "薄荷青 轻柔", lambda _: None, self.cancelled)
        api.assert_not_called()
        reviewer.assert_not_called()
        transformed = self.project.transform_paths(first, next_version)
        self.assertEqual(len(transformed), TRANSFORM_COUNT)
        standing = self.project.motion_paths("idle_stand", first)[0]
        self.assertEqual(transformed[0].read_bytes(), standing.read_bytes())
        self.assertEqual(transformed[-1].read_bytes(), self.project.portrait(next_version).read_bytes())
        with Image.open(standing) as image:
            base = np.array(image)
        for path in transformed[1:9]:
            with Image.open(path) as frame:
                np.testing.assert_array_equal(np.asarray(frame)[:250], base[:250])
        info = json.loads((transformed[0].parent / "generation.json").read_text(encoding="utf-8"))
        self.assertEqual(info["note"], "薄荷青 轻柔")
        self.assertEqual(info["frame_ms"], TRANSFORM_FRAME_MS)
        self.assertTrue(info["review"]["passed"])
        self.assertEqual(info["review"]["frames_checked"], TRANSFORM_COUNT)
        self.project.data["approved"] = next_version
        self.project.save()
        reloaded = self.library.lookup(self.project.id)
        self.assertEqual(reloaded.approved, next_version)
        self.assertEqual(reloaded.motion_paths("jump"), [])
        self.assertEqual(reloaded.portraits(), [next_version, first])
        reloaded.data["approved"] = first
        self.assertEqual(len(reloaded.motion_paths("jump")), 16)

    def test_posture_path_cancels_foot_slide_and_checks_for_discontinuities(self):
        from portrait_pet.motion_frames import landmarks, posture_frames
        from portrait_pet.review import posture_measurements

        def pose(y, cx, foot):
            image = Image.new("RGBA", (256, 256))
            draw = ImageDraw.Draw(image)
            draw.ellipse((cx-33, y, cx+33, y+65), fill="#412923")
            draw.polygon([(cx-14, y+49), (cx+14, y+49), (foot+16, 228), (foot-16, 228)], fill="#536d64")
            draw.rectangle((foot-24, 218, foot+24, 232), fill="#43332f")
            return image

        drawings = [pose(30, 128, 128), pose(45, 145, 151), pose(62, 152, 158), pose(78, 140, 98)]
        for key, poses in (("stand2sit", drawings), ("sit2stand", drawings[::-1])):
            frames = list(posture_frames(MOTION_BY_KEY[key], poses))
            self.assertEqual(len(frames), 32)
            self.assertIs(frames[0], poses[0])
            self.assertIs(frames[-1], poses[-1])
            track = np.stack([landmarks(f) for f in frames])
            self.assertLessEqual(np.abs(np.diff(track[:, 0])).max(), 4)
            self.assertLessEqual(np.abs(np.diff(track[:, 3])).max(), 3)
            self.assertIn("鞋底", posture_measurements(frames))
            frames[8] = drawings[2]
            with self.assertRaisesRegex(GenerationError, "突跳"):
                posture_measurements(frames)

    def test_round_toe_does_not_shift_the_whole_stance_when_a_row_disappears(self):
        from portrait_pet.motion_frames import landmarks
        pose = Image.new("RGBA", (256, 256))
        pen = ImageDraw.Draw(pose)
        pen.ellipse((75, 30, 179, 140), fill="brown")
        pen.rectangle((110, 120, 165, 230), fill="teal")
        pen.rectangle((90, 227, 109, 230), fill="navy")
        before = landmarks(pose)[3]
        pen.rectangle((90, 227, 109, 227), fill=(0, 0, 0, 0))
        self.assertLess(abs(landmarks(pose)[3] - before), 4)

    def test_posture_guides_transfer_weight_and_reverse_the_same_nine_poses(self):
        from scripts.draw_pose_guides import figure, motion_pose
        from portrait_pet.motion_frames import key_pose_frames, landmarks
        from portrait_pet.prompts import motion_prompt
        from portrait_pet.review import validate_motion

        down, up = MOTION_BY_KEY["stand2sit"], MOTION_BY_KEY["sit2stand"]
        self.assertEqual(down.keyframes, (0, 4, 8, 12, 16, 20, 24, 28, 31))
        self.assertEqual(up.keyframes, tuple(31-i for i in reversed(down.keyframes)))
        guides = [motion_pose(down.key, i) for i in range(9)]
        self.assertEqual(guides[::-1], [motion_pose(up.key, i) for i in range(9)])
        standing, squat, braced, seated = (guides[i][0] for i in (0, 3, 5, 8))
        self.assertLess(squat["head"][0], standing["head"][0])
        self.assertGreater(squat["hip"][0], standing["hip"][0])
        self.assertLess(squat["kl"][1] - squat["hip"][1], 10)
        self.assertLess(braced["hip"][1], seated["hip"][1])
        self.assertAlmostEqual(braced["hr"][1], braced["fr"][1], delta=3)
        for motion, sequence in ((down, guides), (up, guides[::-1])):
            self.assertEqual((motion.count, motion.frame_ms), (32, 45))
            prompt = motion_prompt(motion, "")
            self.assertIn("45 毫秒", prompt)
            self.assertIn("32 帧，播放时长 1.44 秒", prompt)
            self.assertIn("、".join(str(i * 45) for i in motion.keyframes), prompt)
            self.assertIn("第九格复制图3", prompt)
            self.assertIn("深蹲", prompt)
            drawings = [figure(*guide) for guide in sequence]
            frames = list(key_pose_frames(motion, drawings, drawings[0], drawings[-1]))
            validate_motion(motion, frames)
            with self.assertRaisesRegex(GenerationError, "起止姿势"):
                validate_motion(motion, frames[::-1])
            with self.assertRaisesRegex(GenerationError, "起止姿势"):
                validate_motion(motion, [drawings[0]] * 32)
            self.assertEqual(len({f.tobytes() for f in frames}), 32)
            self.assertIs(frames[0], drawings[0])
            self.assertIs(frames[-1], drawings[-1])
            track = np.stack([landmarks(f) for f in frames])
            self.assertLessEqual(np.abs(np.diff(track[:, 3])).max(), 6)
            self.assertLessEqual(np.abs(np.diff(track[:, 1])).max(), 2)
            with self.assertRaisesRegex(GenerationError, "九格"):
                list(key_pose_frames(motion, drawings[:-1], drawings[0], drawings[-1]))

    def test_legacy_clips_keep_their_timing_and_incomplete_new_clips_stay_unavailable(self):
        sprite, version = "a"*32, "b"*32
        for key in ("sit2stand", "stand2sit", "sit_doze", "wave"):
            motion = MOTION_BY_KEY[key]
            folder = self.project.assets_for(sprite, key) / version
            folder.mkdir(parents=True)
            for number in range(1, 17):
                (folder / f"f{number:02}.png").touch()
            write_json(folder / "generation.json", {"count": 16})
            self.project.select_motion(key, version, sprite)
            self.assertEqual(len(self.project.motion_paths(key, sprite)), 16)
            self.assertEqual(motion.interval_for(16), 90)
            if motion.is_transition:
                write_json(folder / "generation.json", {"count": 32, "frame_ms": 45})
                self.assertFalse(self.project.motion_paths(key, sprite))
                for number in range(17, 33):
                    (folder / f"f{number:02}.png").touch()
                self.assertEqual(self.project.motion_counts(sprite)[key], 32)
                self.assertEqual(motion.interval_for(32), 45)
            longer = 40 if motion.is_transition else 32
            write_json(folder / "generation.json", {"count": longer})
            self.assertFalse(self.project.motion_paths(key, sprite))
            for number in range(17, longer + 1):
                (folder / f"f{number:02}.png").touch()
            self.assertEqual(self.project.motion_counts(sprite)[key], longer)
            self.assertEqual(motion.interval_for(longer), {"wave": 45, "sit_doze": 80}.get(key, 40))

    def test_gesture_holds_do_not_move_the_idle_feet_or_alternate_expressions(self):
        from portrait_pet.motion_frames import key_pose_frames
        base = Image.new("RGBA", (192, 192))
        draw = ImageDraw.Draw(base)
        draw.ellipse((63, 24, 129, 94), fill="#653625")
        draw.rectangle((69, 80, 123, 177), fill="#536d64")
        peak = base.copy()
        ImageDraw.Draw(peak).rectangle((82, 58, 114, 61), fill="white")
        for key in ("nod", "sit_nod", "sit_doze"):
            frames = list(key_pose_frames(MOTION_BY_KEY[key], [base, peak, base, peak], base, base))
            self.assertEqual(len(frames), 16)
            self.assertEqual(frames[6].tobytes(), frames[9].tobytes())
            self.assertNotEqual(frames[6].tobytes(), base.tobytes())
            for i, frame in enumerate(frames):
                self.assertEqual(frame.tobytes(), frames[-i-1].tobytes())
                np.testing.assert_array_equal(np.asarray(frame)[130:], np.asarray(base)[130:])

    def test_reviewer_gets_matched_face_closeups_and_measured_motion(self):
        from portrait_pet.review import bridge_motion, face_detail, motion_criteria
        base = Image.new("RGBA", (256, 256))
        ImageDraw.Draw(base).rectangle((80, 24, 176, 224), fill="white")
        frames = []
        for i in range(16):
            frame = base.copy()
            y = 74 - (2 if 7 <= i <= 8 else 0)
            ImageDraw.Draw(frame).rectangle((106, y, 151, y + 2), fill="black")
            frames.append(frame)
        self.assertIn("75.0、73.0、73.0、75.0", bridge_motion(frames))
        self.assertEqual(bridge_motion([base] * 16), "")
        self.assertTrue(face_detail(frames).startswith("data:image/jpeg;base64,"))
        criteria = motion_criteria(MOTION_BY_KEY["glasses"])
        self.assertIn("F08至F09", criteria)
        self.assertNotIn("第四格", criteria)

    def test_nod_preserves_face_and_raised_hands_hold_one_apex(self):
        from portrait_pet.motion_frames import key_pose_frames
        base = Image.new("RGBA", (256, 256))
        pen = ImageDraw.Draw(base)
        pen.ellipse((80, 20, 176, 103), fill="#f2c294")
        pen.rectangle((99, 95, 157, 224), fill="blue")
        pen.rectangle((101, 67, 111, 75), fill="black")
        peak = base.copy()
        ImageDraw.Draw(peak).rectangle((100, 55, 154, 87), fill="red")
        for key in ("nod", "cheer", "stretch", "jump"):
            motion = MOTION_BY_KEY[key]
            poses = [base] * len(motion.keyframes)
            poses[-1] = peak
            frames = list(key_pose_frames(motion, poses, base, base))
            self.assertEqual(len(frames), 16)
            self.assertEqual(frames[7].tobytes(), frames[8].tobytes())
            if key == "jump":
                self.assertLess(frames[11].getbbox()[3], frames[12].getbbox()[3])
                self.assertLess(frames[12].getbbox()[3], frames[13].getbbox()[3])
            if key == "nod":
                self.assertNotEqual(frames[7].tobytes(), base.tobytes())
                self.assertEqual(frames[7].getpixel((106, 77))[:3], (0, 0, 0))
                self.assertEqual(frames[7].getpixel((130, 69)), base.getpixel((130, 69)))

    def test_ordinary_motion_timing_and_final_frame_review(self):
        from portrait_pet.motion_frames import key_pose_frames
        from portrait_pet.prompts import motion_prompt
        from portrait_pet.review import motion_criteria, validate_motion
        base = Image.new("RGBA", (192, 192))
        draw = ImageDraw.Draw(base)
        draw.ellipse((62, 24, 130, 91), fill="#794835")
        draw.ellipse((71, 43, 121, 87), fill="#ffe0c4")
        for x in (84, 108):
            draw.ellipse((x-3, 54, x+3, 61), fill="#261710")
        draw.rectangle((68, 83, 124, 171), fill="#326752")
        reply = {"choices": [{"message": {"content": '{"passed":true,"issues":[]}'}}]}
        for motion in MOTIONS:
            if motion.is_idle or motion.is_transition:
                continue
            with self.subTest(key=motion.key):
                self.assertEqual((motion.count, motion.frame_ms), (16, 90))
                self.assertIn("1.44 秒", motion_prompt(motion, ""))
                keys = [base.copy() for _ in motion.keyframes]
                for i, key in enumerate(keys):
                    ImageDraw.Draw(key).ellipse((92, 71, 100, 72+i), fill="#6c3025")
                frames = list(key_pose_frames(motion, keys, base, base))
                self.assertEqual(len(frames), 16)
                self.assertEqual(frames[0].tobytes(), base.tobytes())
                self.assertEqual(frames[-1].tobytes(), base.tobytes())
                validate_motion(motion, frames)
                # Exercise real sheet creation, close-up indices and the request,
                # stubbing only the network call.
                with patch("portrait_pet.review.urllib.request.urlopen",
                           return_value=BytesIO(json.dumps(reply).encode())) as api:
                    self.assertEqual(inspect_art(self.config, motion_criteria(motion), [], frames), [])
                    api.assert_called_once()

    def test_seated_hand_drawings_hold_contact_and_lock_head_and_lap(self):
        from portrait_pet.motion_frames import constrain_pose, gesture_frames
        from portrait_pet.prompts import motion_prompt
        from portrait_pet.review import validate_motion
        base = Image.new("RGBA", (224, 224))
        draw = ImageDraw.Draw(base)
        draw.ellipse((59, 12, 165, 110), fill="#543332")
        draw.rectangle((53, 87, 171, 209), fill="#386666")
        for key in ("sit_heart", "sit_glasses", "sit_chin", "sit_wave"):
            with self.subTest(action=key):
                motion = MOTION_BY_KEY[key]
                self.assertEqual(motion.keyframes, tuple(range(9)))
                self.assertIn("3列3行", motion_prompt(motion, ""))
                poses = [base]
                for tile in range(1, 9):
                    drawn = base.copy()
                    d = ImageDraw.Draw(drawn)
                    d.rectangle((90, 35, 125, 45), fill="red")
                    d.rectangle((90, 170, 125, 180), fill="red")
                    d.rectangle((128, 128-tile, 142, 138-tile), fill="#ffbb99")
                    poses.append(constrain_pose(drawn, base, key, False, tile=tile))
                frames = list(gesture_frames(motion, poses))
                validate_motion(motion, frames)
                self.assertTrue(all(f.getpixel((100, 40)) == base.getpixel((100, 40))
                                    and f.getpixel((100, 176)) == base.getpixel((100, 176)) for f in frames))
                if key != "sit_wave":
                    self.assertIs(frames[7], frames[8])
                    self.assertEqual(frames[:8], frames[15:7:-1])
                frames[2] = drawn
                with self.assertRaisesRegex(GenerationError, "头部跳动"):
                    validate_motion(motion, frames)

    def test_lift_removes_idle_fingers_and_aligns_exposed_knee(self):
        from portrait_pet.motion_frames import constrain_pose, order_seated_reach
        base = Image.new("RGBA", (256, 256))
        draw = ImageDraw.Draw(base)
        draw.rectangle((68, 18, 188, 218), fill="#244466")
        draw.rectangle((75, 146, 108, 161), fill="#ffccaa")
        raised = base.copy()
        draw = ImageDraw.Draw(raised)
        draw.rectangle((49, 134, 188, 180), fill="#244466")
        pose = constrain_pose(raised, base, "sit_heart", False, tile=7)
        # The old feather left a second, translucent hand at the knee.
        self.assertEqual(pose.getpixel((98, 158)), (36, 68, 102, 255))
        self.assertEqual(pose.getpixel((60, 165))[3], 0)
        self.assertEqual(pose.getpixel((69, 165))[3], 255)
        drawings = [Image.new("RGBA", base.size, (n, 60, 90, 255)) for n in (0, 45, 140, 78, 200)]
        self.assertEqual([im.getpixel((128, 128))[0] for im in order_seated_reach(drawings)],
                         [0, 45, 78, 140, 200])

    def test_wave_keeps_hand_at_chest_and_replays_only_whole_drawings(self):
        from portrait_pet.motion_frames import constrain_pose, gesture_frames
        base = Image.new("RGBA", (192, 192))
        ImageDraw.Draw(base).rectangle((51, 16, 141, 176), fill="#447765")
        candidate = base.copy()
        ImageDraw.Draw(candidate).rectangle((88, 89, 105, 99), fill="#ffe0c4")
        for right_hand in (True, False):
            frame = constrain_pose(candidate, base, "wave", right_hand)
            self.assertEqual(frame.getpixel((96, 94)), candidate.getpixel((96, 94)))
        for key in ("wave", "sit_wave"):
            motion = MOTION_BY_KEY[key]
            self.assertEqual(len(motion.keyframes), 9)
            poses = [base.copy() for _ in motion.keyframes]
            with patch("portrait_pet.motion_frames.tween", side_effect=AssertionError):
                result = list(gesture_frames(motion, poses))
            self.assertEqual([id(frame) for frame in result],
                             [id(poses[i]) for i in (*range(9), 5, 6, 7, 3, 2, 1, 0)])

    def test_contact_frames_keep_the_same_sleeve_and_repeat_the_clap(self):
        from portrait_pet.motion_frames import align_reaching_hand, gesture_frames, steady_wave
        base = Image.new("RGBA", (256, 256))
        ImageDraw.Draw(base).rectangle((65, 12, 191, 235), fill="#80455a")
        poses = [base.copy() for _ in range(9)]
        for i, pose in enumerate(poses[1:], 1):
            ImageDraw.Draw(pose).rectangle((145, 94, 171, 148), fill=(i*25, 85, 20))
        clap = list(gesture_frames(MOTION_BY_KEY["sit_clap"], poses))
        self.assertEqual(len(clap), 16)
        for i in (5, 6, 7):
            self.assertIs(clap[i], clap[i+4])
        self.assertIs(clap[7], poses[4])
        self.assertIs(clap[8], poses[3])
        with patch("portrait_pet.motion_frames.tween", side_effect=AssertionError):
            kiss = list(gesture_frames(MOTION_BY_KEY["kiss"], poses))
        self.assertEqual(len(kiss), 16)
        self.assertIs(kiss[-1], poses[0])
        for pose in poses[5:]:
            ImageDraw.Draw(pose).rectangle((105, 155, 140, 165), fill="red")
        for pose in steady_wave(poses, True, False)[5:]:
            self.assertEqual(pose.getpixel((120, 160)), base.getpixel((120, 160)))
        with patch("portrait_pet.motion_frames.right_arm_moved",
                   side_effect=[False, False, False, False, True, False, True, True]):
            self.assertFalse(align_reaching_hand(poses, "glasses"))
        self.assertEqual(poses[7].getpixel((165, 137)), poses[6].getpixel((165, 137)))
        frames = list(gesture_frames(MOTION_BY_KEY["glasses"], poses))
        self.assertEqual(len(frames), 16)
        self.assertEqual(frames[7].tobytes(), frames[8].tobytes())
        self.assertEqual(frames[-1].tobytes(), base.tobytes())

    def test_seated_bow_and_stretch_use_the_idle_eyelids(self):
        from portrait_pet.motion_frames import seated_bow, stretch_eyes
        base = Image.new("RGBA", (256, 256))
        draw = ImageDraw.Draw(base)
        draw.rectangle((64, 20, 192, 225), fill="#f2c294")
        for x in (108, 148):
            draw.ellipse((x-8, 68, x+8, 82), fill="black")
        closed = base.copy()
        draw = ImageDraw.Draw(closed)
        draw.rectangle((92, 62, 163, 84), fill="#f2c294")
        for x in (108, 148):
            draw.line((x-8, 77, x+8, 77), fill="black", width=2)
        frames = list(stretch_eyes([closed]*16, base, closed))
        self.assertEqual(frames[2].getpixel((108, 72)), base.getpixel((108, 72)))
        self.assertEqual(frames[7].getpixel((108, 72)), closed.getpixel((108, 72)))
        for dozing in (False, True):
            frames = list(seated_bow(base, closed, closed, dozing))
            self.assertEqual(len(frames), 16)
            self.assertNotEqual(frames[7].tobytes(), base.tobytes())
            for i, pose in enumerate(frames):
                self.assertEqual(pose.tobytes(), frames[15-i].tobytes())
                np.testing.assert_array_equal(np.asarray(pose)[154:], np.asarray(base)[154:])

    def test_rock_moves_head_and_shoulders_together_even_with_bad_redraws(self):
        from portrait_pet.motion_frames import key_pose_frames
        from portrait_pet.review import validate_motion
        motion = MOTION_BY_KEY["sit_rock"]
        base = Image.new("RGBA", (256, 256))
        draw = ImageDraw.Draw(base)
        draw.ellipse((93, 30, 187, 116), fill="#683c38")
        draw.rectangle((104, 103, 176, 193), fill="#255565")
        draw.ellipse((66, 146, 139, 226), fill="#6c443d")
        draw.rectangle((61, 208, 135, 230), fill="#603628")
        # Simulate a redraw that detached the head and left a second sleeve.
        bad = base.copy()
        bad.paste((0, 0, 0, 0), (0, 98, 256, 110))
        ImageDraw.Draw(bad).rectangle((24, 104, 83, 118), fill=(71, 55, 49, 140))
        frames = list(key_pose_frames(motion, [base, bad, base, bad], base, base))
        validate_motion(motion, frames)
        for frame in frames:
            np.testing.assert_array_equal(np.asarray(frame)[186:], np.asarray(base)[186:])
        for i, sign in ((4, -1), (11, 1)):
            mask = np.asarray(frames[i])[:, :, 3] > 128
            head = np.where(mask[40:64])[1].mean() - 140
            shoulder = np.where(mask[114:126])[1].mean() - 140
            self.assertGreater(sign*head, sign*shoulder)
            self.assertGreater(sign*shoulder, 1)
        with self.assertRaisesRegex(GenerationError, "16帧"):
            validate_motion(motion, frames+frames)
        with self.assertRaisesRegex(GenerationError, "左右侧倾"):
            validate_motion(motion, [base]*16)
        disconnected = frames.copy()
        disconnected[4] = bad
        with self.assertRaisesRegex(GenerationError, "第5帧"):
            validate_motion(motion, disconnected)
        # The collar can be wrong while the entire silhouette is connected.
        shifted = base.copy()
        shifted.paste((0, 0, 0, 0), (0, 0, 256, 98))
        shifted.paste(base.crop((0, 0, 230, 98)), (18, 0))
        disconnected[4] = shifted
        with self.assertRaisesRegex(GenerationError, "头肩错位"):
            validate_motion(motion, disconnected)

    def test_legacy_transform_playback_and_incomplete_replacement(self):
        a, b, version = "a"*32, "b"*32, "c"*32
        root = self.project.transform_dir(a, b)
        folder = root / version
        folder.mkdir(parents=True)
        write_json(root / "active.json", {"version": version})
        frames = [folder / f"f{i:02}.png" for i in range(1, 17)]
        for path in frames:
            path.touch()
        write_json(folder / "generation.json", {"count": 16})
        self.assertEqual(self.project.transform_paths(a, b), frames)
        self.assertEqual(self.project.transform_paths(b, a, allow_reverse=True), frames[::-1])
        for v in (a, b):
            out = self.project.portrait(v)
            out.parent.mkdir(parents=True)
            portrait_image(render_fixture()).save(out)
        first = portrait_image(render_fixture())
        with patch("portrait_pet.workflow.OutfitSweep.frames", return_value=[first]):
            with self.assertRaisesRegex(GenerationError, "不完整"):
                make_transform(self.project, a, b, None, "", lambda _: None, self.cancelled)
        broken = first.copy()
        ImageDraw.Draw(broken).rectangle((300, 120, 350, 180), fill=(0, 0, 0, 0))
        with patch("portrait_pet.workflow.OutfitSweep.frames", return_value=[first, broken]):
            with self.assertRaisesRegex(GenerationError, "第2帧"):
                make_transform(self.project, a, b, None, "", lambda _: None, self.cancelled)
        with self.assertRaises(Stopped):
            make_transform(self.project, a, b, None, "", lambda _: self.cancelled.set(), self.cancelled)
        self.assertEqual(self.project.transform_paths(a, b), frames)
        self.assertEqual(set(root.iterdir()), {folder, root / "active.json"})
        write_json(folder / "generation.json", {"count": TRANSFORM_COUNT})
        self.assertEqual(self.project.transform_paths(a, b), [])

    def test_transform_changes_head_shape_and_optional_features(self):
        from portrait_pet.outfit_frames import OutfitReview, OutfitSweep
        before = Image.new("RGBA", (640, 640))
        draw = ImageDraw.Draw(before)
        draw.rectangle((240, 230, 400, 594), fill="#40815d")
        draw.ellipse((232, 85, 408, 258), fill="#d59773")
        for x in (280, 355):
            draw.ellipse((x-16, 150, x+16, 178), outline="red", width=5)
            draw.ellipse((x-3, 160, x+3, 167), fill="black")
        after = Image.new("RGBA", before.size)
        draw = ImageDraw.Draw(after)
        draw.rectangle((230, 225, 410, 594), fill="#444866")
        draw.ellipse((209, 85, 431, 290), fill="#f8c392")
        draw.arc((268, 165, 296, 195), 15, 165, fill="black", width=3)
        draw.polygon([(315, 125), (395, 142), (344, 216)], fill="#453543")
        sweep = OutfitSweep(before, after)
        review = OutfitReview(sweep)
        frames = list(sweep.frames())
        self.assertEqual(len(frames), TRANSFORM_COUNT)
        for frame in frames:
            review.check(frame)
        self.assertTrue(review.result()["passed"])
        face = (200, 80, 440, 225)
        origin, target = (im.crop(face).tobytes() for im in (before, after))
        self.assertNotEqual(origin, target)
        self.assertEqual(frames[6].crop(face).tobytes(), origin)
        # Once the transition has crossed the head, the closed eyes and the absence
        # of glasses come from the actual target drawing, including in reverse playback.
        inner_face = (270, 145, 373, 200)
        self.assertEqual(frames[-2].crop(inner_face).tobytes(), after.crop(inner_face).tobytes())
        self.assertGreater(len({im.crop(inner_face).tobytes() for im in frames}), 3)
        self.assertEqual(frames[0].tobytes(), before.tobytes())
        self.assertEqual(frames[-1].tobytes(), after.tobytes())

        # All opaque face pixels move through the same color mixture. The
        # lenses can fade, but they cannot drift relative to the original eyes.
        original = np.array(before.crop(inner_face), dtype=np.float32)
        target = np.array(after.crop(inner_face), dtype=np.float32)
        for frame, opacity in zip(frames, sweep.weights[:, 170] / 255):
            actual = np.asarray(frame.crop(inner_face))
            np.testing.assert_allclose(actual, original*(1-opacity) + target*opacity, atol=1)
        soles = (230, 555, 410, 594)
        self.assertEqual(frames[14].crop(soles).tobytes(), after.crop(soles).tobytes())
        # Check decoded colors independently of the renderer's schedule.
        for box in (inner_face, (230, 310, 410, 491), soles):
            pixels = np.stack([np.asarray(f.crop(box).convert("RGBa"), dtype=np.int16) for f in frames])
            steps = np.abs(np.diff(pixels, axis=0)).mean(axis=(1, 2, 3))
            self.assertGreater(steps.sum(), 1)
            self.assertLess(steps.max(), .15*steps.sum())
            self.assertLess(np.abs(np.diff(steps)).max(), .05*steps.sum())

    def test_change_registers_moving_eyes_without_double_pupils_in_either_direction(self):
        from portrait_pet.outfit_frames import OutfitReview, OutfitSweep

        def head(y, glasses):
            im = Image.new("RGBA", (320, 320))
            pen = ImageDraw.Draw(im)
            pen.rectangle((125, 120, 195, 285), fill="teal")
            pen.ellipse((98, 30, 222, 153), fill="#ffd8bb")
            for x in (142, 178):
                if glasses:
                    pen.ellipse((x-14, y-12, x+14, y+12), outline="#673d3c", width=2)
                pen.ellipse((x-6, y-6, x+6, y+6), fill="#160f10")
            return im

        before, after = head(105, False), head(91, True)
        for a, b, sign in ((before, after, -1), (after, before, 1)):
            sweep = OutfitSweep(a, b, "无特效")
            review = OutfitReview(sweep)
            centers = []
            for f in sweep.frames():
                review.check(f)
                # Dark iris core must remain a single object of similar size,
                # even halfway through the fade when a cross-dissolve loses it.
                ys = np.nonzero(np.asarray(f)[76:118, 131:153, 0] < 80)[0]
                self.assertGreater(ys.size, 80)
                self.assertLess(np.ptp(ys), 15)
                centers.append(ys.mean())
            self.assertTrue(review.result()["aligned_eyes"])
            self.assertLess(np.max(np.abs(np.diff(centers))), 2)
            self.assertGreaterEqual((sign*np.diff(centers)).min(), -.1)

    def test_change_audit_rejects_single_frame_head_swap_even_when_render_matches_schedule(self):
        from portrait_pet.outfit_frames import OutfitReview, OutfitSweep
        before = Image.new("RGBA", (200, 220))
        ImageDraw.Draw(before).rectangle((60, 19, 140, 200), fill="teal")
        after = before.copy()
        ImageDraw.Draw(after).rectangle((60, 19, 140, 80), fill="peachpuff")
        sweep = OutfitSweep(before, after, "无特效")
        sweep.weights[:20, :90] = 0
        sweep.weights[20:, :90] = 255
        review = OutfitReview(sweep)
        for frame in sweep.frames():
            review.check(frame)
        with self.assertRaisesRegex(GenerationError, "头部变化过快"):
            review.result()

    def test_transform_effects_are_deterministic_and_outside_both_silhouettes(self):
        from portrait_pet.outfit_frames import OutfitReview, OutfitSweep, effect_style
        image = Image.new("RGBA", (200, 220))
        draw = ImageDraw.Draw(image)
        draw.rectangle((70, 80, 130, 205), fill="seagreen")
        draw.ellipse((55, 20, 145, 108), fill="peachpuff")
        quiet = list(OutfitSweep(image, image, "无特效").frames())
        self.assertTrue(all(f.tobytes() == image.tobytes() for f in quiet))
        self.assertEqual(effect_style("#987654轻柔")[0], (152, 118, 84))
        self.assertLess(effect_style("轻柔")[1], effect_style("明亮")[1])
        self.assertNotEqual(effect_style("薄荷青")[0], effect_style("玫瑰粉")[0])
        sweep = OutfitSweep(image, image, "银白")
        review = OutfitReview(sweep)
        a = list(sweep.frames())
        b = list(OutfitSweep(image, image, "银白").frames())
        self.assertEqual([f.tobytes() for f in a], [f.tobytes() for f in b])
        self.assertNotEqual(a[10].tobytes(), image.tobytes())
        solid = np.asarray(image)[:, :, 3] > 0
        for frame in a:
            review.check(frame)
            np.testing.assert_array_equal(np.asarray(frame)[solid], np.asarray(image)[solid])
        self.assertTrue(review.result()["passed"])
        review = OutfitReview(sweep)
        review.check(a[0])
        stray = a[1].copy()
        stray.putpixel((4, 186), (255, 255, 255, 255))
        with self.assertRaisesRegex(GenerationError, "光效越界"):
            review.check(stray)
        with self.assertRaisesRegex(GenerationError, "缺少完整人物"):
            OutfitSweep(image, Image.new("RGBA", image.size))
        broken = image.copy()
        ImageDraw.Draw(broken).rectangle((0, 102, 199, 115), fill=(0, 0, 0, 0))
        with self.assertRaisesRegex(GenerationError, "轮廓分离"):
            OutfitSweep(image, broken)

    def check_idle_cycle(self, paths):
        frames = []
        for path in paths:
            with Image.open(path) as im:
                frames.append(np.array(im))
        base = frames[0]
        ys, _ = np.nonzero(base[:, :, 3] > 128)
        height = ys.max() - ys.min() + 1
        pivot = ys.min() + round(height * .65)
        for frame in frames:
            np.testing.assert_array_equal(frame[pivot:], base[pivot:])
        # Each breath has a brief blink at a different phase.
        blinks = [i for i in range(IDLE_BREATH_FRAMES)
                  if not np.array_equal(frames[i], frames[i + IDLE_BREATH_FRAMES])]
        self.assertEqual(blinks, [8, 10])
        for i in blinks:
            changed = np.any(frames[i] != frames[i + IDLE_BREATH_FRAMES], axis=2)
            self.assertLess(np.nonzero(changed)[0].max(), ys.min() + height * .28)
        # The lighter closed-eye fixture replaces the dark irises on frames 11 and 33.
        for blink, opened in ((10, 34), (32, 8)):
            self.assertGreater(frames[blink][:, :, :3].sum(), frames[opened][:, :, :3].sum())
        self.assertFalse(np.array_equal(base, frames[IDLE_BREATH_FRAMES // 2]))
        self.assertTrue(np.array_equal(frames[-1], frames[0]))

    def test_indistinguishable_eye_keys_are_rejected(self):
        motion = MOTION_BY_KEY["idle_stand"]
        pose = portrait_image(render_fixture())
        with self.assertRaisesRegex(GenerationError, "闭眼"):
            list(idle_frames(pose, pose, motion))

    def test_cancelled_and_incomplete_motion_is_not_published(self):
        self.project.source.write_bytes(render_fixture())
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()):
            version = make_portrait(self.project, self.config, "", None, self.cancelled)
        self.project.data["approved"] = version
        self.project.save()
        motion = MOTION_BY_KEY["idle_stand"]
        stop = self.cancelled
        def cancel(*_):
            stop.set()
            return render_fixture(4)
        with patch("portrait_pet.workflow.generate", side_effect=cancel), self.assertRaises(Stopped):
            make_motion(self.project, version, motion, self.config, "", lambda _: None, stop)
        self.assertEqual(self.project.motion_versions(motion.key), [])
        self.assertEqual(list(self.project.assets_for(version, motion.key).iterdir()), [])

    def test_all_presets_have_posture_dependencies_and_batches_skip_completed(self):
        for motion in MOTIONS:
            bases = {"站立动作": ("idle_stand",), "坐姿动作": ("idle_sit",)}
            required = () if motion.is_idle else bases.get(motion.group, ("idle_stand", "idle_sit"))
            self.assertEqual(motion.dependencies, required)
        queued = ["stand2sit", "idle_sit", "jump", "idle_stand"]
        self.assertEqual(generation_order(queued, {"jump"}, queued, batch=True),
                         ["idle_stand", "idle_sit", "stand2sit"])
        self.assertEqual(generation_order(["jump"], {"idle_stand", "jump"}, [], batch=False), ["jump"])
        with self.assertRaisesRegex(ValueError, "坐姿待机"):
            generation_order(["stand2sit"], {"idle_stand"}, [], batch=False)

    def test_reference_assets_match_catalog(self):
        import json
        geometry = json.loads((ASSETS / "poses/geometry.json").read_text())
        self.assertEqual(len(MOTIONS), 22)
        self.assertEqual(sum(m.count for m in MOTIONS), 448)
        for motion in MOTIONS:
            self.assertEqual(len(geometry[motion.key]), 1 if motion.is_idle else len(motion.keyframes) or motion.count)
            self.assertTrue((ASSETS / "poses" / f"{motion.key}-1.jpg").is_file())

    def test_waving_guide_matches_requested_hand(self):
        from uuid import uuid4
        sprite = uuid4().hex
        source = self.project.portrait(sprite)
        source.parent.mkdir(parents=True)
        source.write_bytes(render_fixture())
        with patch("portrait_pet.workflow.generate") as api:
            with self.assertRaisesRegex(GenerationError, "坐姿待机"):
                make_motion(self.project, sprite, MOTION_BY_KEY["sit_wave"], self.config, "", lambda _: None, self.cancelled)
            api.assert_not_called()
        for key in ("wave", "sit_wave"):
            dep = MOTION_BY_KEY[key].dependencies[0]
            with patch("portrait_pet.workflow.generate", return_value=idle_pair_fixture()):
                version = make_motion(self.project, sprite, MOTION_BY_KEY[dep], self.config, "", lambda _: None, self.cancelled)
            self.project.select_motion(dep, version, sprite)
            for note, suffix in (("挥手幅度轻一些", ""), ("右手轻轻挥动", "-right")):
                with self.subTest(key=key, note=note):
                    motion = MOTION_BY_KEY[key]
                    with patch("portrait_pet.workflow.generate", side_effect=Stopped("已停止")) as api:
                        with self.assertRaises(Stopped):
                            make_motion(self.project, sprite, motion, self.config, note, lambda _: None, self.cancelled)
                    prompt, refs = api.call_args.args[1:3]
                    guide = ASSETS / "poses" / f"{key}-1{suffix}.jpg"
                    self.assertEqual(refs[1], data_uri(guide.read_bytes(), "jpeg"))
                    self.assertIn("唯一挥动的手", prompt)


if __name__ == "__main__":
    unittest.main()
