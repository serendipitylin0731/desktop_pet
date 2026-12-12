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


def ribbon_fixture(missing=None):
    atlas = Image.new("RGB", (810, 810), "#ff00ff")
    draw = ImageDraw.Draw(atlas)
    for i in range(9):
        if i != missing:
            x, y = i % 3 * 270 + 30, i // 3 * 270 + 135
            draw.polygon([(x, y-7), (x+90, y+i), (x+206, y-4), (x+110, y+13)], fill="#ccaa75")
    buf = BytesIO()
    atlas.save(buf, "PNG")
    return buf.getvalue()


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
        self.assertIn("睁闭状态和遮挡", api.call_args.args[1])
        self.assertEqual(len(api.call_args.args[2]), 4)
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
                layout = {"stand2sit": "四张关键姿势", "stretch": "九张连续抬臂原画"}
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
        with patch("portrait_pet.workflow.generate", return_value=ribbon_fixture()) as api:
            make_transform(self.project, first, next_version, self.config, "保留微笑", lambda _: None, self.cancelled)
        self.assertEqual(api.call_count, 1)
        transformed = self.project.transform_paths(first, next_version)
        self.assertEqual(len(transformed), TRANSFORM_COUNT)
        base = np.asarray(Image.open(self.project.portrait(first)))
        for path in transformed[1:9]:
            with Image.open(path) as frame:
                np.testing.assert_array_equal(np.asarray(frame)[:250], base[:250])
        prompt = api.call_args.args[1]
        self.assertIn(f"{1000 / TRANSFORM_FRAME_MS:.1f} 帧/秒", prompt)
        self.assertIn(f"{TRANSFORM_COUNT * TRANSFORM_FRAME_MS / 1000:.2f} 秒", prompt)
        self.assertIn("保留微笑", prompt)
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
            self.assertEqual(len(frames), 40)
            self.assertIs(frames[0], poses[0])
            self.assertIs(frames[-1], poses[-1])
            track = np.stack([landmarks(f) for f in frames])
            self.assertLessEqual(np.abs(np.diff(track[:, 0])).max(), 3)
            self.assertLessEqual(np.abs(np.diff(track[:, 3:].mean(axis=1))).max(), 3)
            self.assertIn("鞋底", posture_measurements(frames))
            frames[18] = drawings[2]
            with self.assertRaisesRegex(GenerationError, "突跳"):
                posture_measurements(frames)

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
        with patch("portrait_pet.workflow.generate", return_value=ribbon_fixture(missing=4)):
            with self.assertRaises(GenerationError):
                make_transform(self.project, a, b, self.config, "", lambda _: None, self.cancelled)
        self.assertEqual(self.project.transform_paths(a, b), frames)
        write_json(folder / "generation.json", {"count": TRANSFORM_COUNT})
        self.assertEqual(self.project.transform_paths(a, b), [])

    def test_transform_changes_head_shape_and_optional_features(self):
        from portrait_pet.outfit_frames import OutfitSweep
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
        tiles = atlas_tiles(ribbon_fixture(), (3, 3), ribbon=True)
        frames = list(OutfitSweep(before, after).frames(tiles))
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
        self.assertEqual(sum(m.count for m in MOTIONS), 464)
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
