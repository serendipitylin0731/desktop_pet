import json
import re
from math import isqrt
from pathlib import Path
from shutil import copyfile, rmtree
from uuid import uuid4

from PIL import Image

from .catalog import ASSETS, MOTION_BY_KEY, TRANSFORM_COUNT
from .idle import idle_frames
from .imaging import atlas_tiles, jpeg_uri, material, portrait_image, save_png, target_photo
from .outfit_frames import OutfitSweep, ribbon_guide
from .prompts import motion_prompt, portrait_prompt, transform_prompt
from .review import inspect_art, motion_criteria, validate_motion
from .seedream import GenerationError, data_uri, generate
from .store import ORIGINAL_OUTFIT, write_json


class Stopped(GenerationError):
    pass


def reviewed_frames(provider, prompt, images, criteria, references, render, progress, cancelled):
    feedback = []
    for attempt in range(1, 4):
        if cancelled.is_set():
            raise Stopped("已停止生成。")
        correction = " 上次独立审核发现以下问题，请逐项修正：" + "；".join(feedback[-1]) if feedback else ""
        if feedback:
            progress(f"正在按审核意见修正，第 {attempt} 次生成……")
        raw = generate(provider, prompt + correction, images, "2048x2048")
        if cancelled.is_set():
            raise Stopped("已停止生成。")
        try:
            frames = render(raw)
        except (GenerationError, ValueError) as error:
            issues = [str(error)]
        else:
            progress("正在逐帧独立审核姿态、动作、衣着与构图……")
            if cancelled.is_set():
                raise Stopped("已停止生成。")
            issues = inspect_art(provider, criteria, references, frames)
            if cancelled.is_set():
                raise Stopped("已停止生成。")
            if not issues:
                return frames, {"passed": True, "model": provider.review_model, "attempts": attempt,
                                "frames_checked": len(frames), "corrections": feedback}
        feedback.append(issues)
    raise GenerationError("三次生成均未通过审核，已保留原版本。" + "；".join(feedback[-1]))


def make_portrait(project, provider, note, previous, cancelled, outfit_id=ORIGINAL_OUTFIT, progress=lambda _: None):
    source, selection = project.photo_paths(outfit_id)
    with Image.open(source) as image:
        photo = image.convert("RGB")
    mask = None
    if selection.is_file():
        with Image.open(selection) as image:
            mask = image.convert("L")
    selected = mask is not None and bool(mask.getbbox())
    images = [jpeg_uri(target_photo(photo, mask)), data_uri((ASSETS / "style.png").read_bytes(), "png"),
              data_uri((ASSETS / "proportion.png").read_bytes(), "png")]
    if previous:
        images.append(data_uri(project.portrait(previous).read_bytes(), "png"))
    frames, review = reviewed_frames(provider, portrait_prompt(note, selected, previous), images,
                                     "图1是目标人物，忽略虚化背景。核对脸型、发型、眼睛遮挡、衣着和配饰。"
                                     "三头身Q版，全身含双鞋均入画。半身照可以合理补全下半身。用户调整：" + note,
                                     images[:1], lambda raw: [portrait_image(raw)], progress, cancelled)
    image = frames[0]
    version = uuid4().hex
    path = project.portrait(version)
    save_png(image, path)
    try:
        write_json(path.with_name("generation.json"), {"note": note, "model": provider.model, "base": previous, "review": review})
    except OSError:
        rmtree(path.parent, ignore_errors=True)
        raise
    return version


def audit_sitting_anchor(project, sprite, paths, provider, progress, cancelled):
    if cancelled.is_set():
        raise Stopped("已停止生成。")
    progress("正在审核已有坐姿待机及双腿方向……")
    frames = []
    for path in paths:
        with Image.open(path) as image:
            frames.append(image.convert("RGBA"))
    issues = inspect_art(provider, motion_criteria(MOTION_BY_KEY["idle_sit"]),
                         [data_uri(project.portrait(sprite).read_bytes(), "png")], frames)
    if cancelled.is_set():
        raise Stopped("已停止生成。")
    return None if issues else {"passed": True, "model": provider.review_model, "frames_checked": len(frames)}


def make_motion(project, portrait, motion, provider, note, progress, cancelled):
    root = project.assets_for(portrait, motion.key)
    version = uuid4().hex
    work = root / f".{version}.building"
    work.mkdir(parents=True)
    try:
        anchors = {}
        for key in motion.dependencies:
            paths = project.motion_paths(key, portrait)
            if not paths:
                raise GenerationError(f"缺少这套服装的「{MOTION_BY_KEY[key].label}」，请先完成依赖动作。")
            anchors[key] = paths[0]
        start_key, end_key = motion.postures
        start = anchors.get(start_key, project.portrait(portrait))
        end = anchors.get(end_key, start)
        guides = json.loads((ASSETS / "poses" / "geometry.json").read_text(encoding="utf-8"))
        _, stand_top, _, stand_bottom = guides["idle_stand"][0]
        scale = 510 / (stand_bottom - stand_top)
        geometry = guides[motion.key]
        if cancelled.is_set():
            raise Stopped("已停止余下生成。")
        progress(f"{motion.label} · 正在生成{'睁眼与闭眼关键帧' if motion.is_idle else '动作图'}")
        guide_name = f"{motion.key}-1"
        right_hand = motion.key in ("wave", "sit_wave") and bool(re.search(r"(?:用|换成|改成)右手|右手(?:轻轻|缓缓|慢慢)?(?:挥|招|摆|抬)", note))
        if right_hand:
            guide_name += "-right"
        guide = ASSETS / "poses" / f"{guide_name}.jpg"
        images = [data_uri(start.read_bytes(), "png"), data_uri(guide.read_bytes(), "jpeg")]
        if start != end:
            images.append(data_uri(end.read_bytes(), "png"))
        prompt = motion_prompt(motion, note)
        identity = project.portrait(portrait)
        refs = [data_uri(identity.read_bytes(), "png")]
        if start != identity:
            refs.append(images[0])
        if start != end:
            refs.append(data_uri(end.read_bytes(), "png"))

        def render(raw):
            side = isqrt(len(geometry))
            grid = (2, 1) if motion.is_idle else (side, side)
            tiles = atlas_tiles(raw, grid)
            normalized = []
            for i, tile in enumerate(tiles):
                _, top, _, bottom = geometry[0 if motion.is_idle else i]
                height = round((bottom - top) * scale)
                baseline = round(595 + (bottom - stand_bottom) * scale)
                normalized.append(material(tile, height, baseline))
            if motion.is_idle:
                frames = idle_frames(normalized[0], normalized[1], motion)
            else:
                from .motion_frames import key_pose_frames
                progress(f"{motion.label} · 正在对齐固定部位并补齐中间帧")
                with Image.open(start) as a, Image.open(end) as b:
                    frames = key_pose_frames(motion, normalized, a.convert("RGBA"), b.convert("RGBA"), right_hand)
            frames = list(frames)
            if frames and not motion.is_idle:
                for index, anchor in ((0, start), (-1, end)):
                    with Image.open(anchor) as image:
                        frames[index] = image.convert("RGBA")
            validate_motion(motion, frames)
            return frames

        criteria = "图1规定角色和穿着，其后是姿态参考，仅参照姿态。分镜要求：" + motion_criteria(motion)
        frames, review = reviewed_frames(provider, prompt, images, criteria + " 用户调整：" + note,
                                         refs, render, progress, cancelled)
        for i, frame in enumerate(frames, 1):
            if cancelled.is_set():
                raise Stopped("已停止余下生成。")
            path = work / f"f{i:02}.png"
            if not motion.is_idle and i in (1, motion.count):
                copyfile(start if i == 1 else end, path)
            else:
                save_png(frame, path)
        if cancelled.is_set():
            raise Stopped("已停止余下生成。")
        info = {"note": note, "model": provider.model, "count": motion.count, "frame_ms": motion.frame_ms, "review": review}
        if motion.key == "idle_sit":
            info["pose_standard"] = "side-left"
        write_json(work / "generation.json", info)
        work.replace(root / version)
    finally:
        if work.exists():
            rmtree(work, ignore_errors=True)
    return version


def make_transform(project, source, target, provider, note, progress, cancelled):
    root = project.transform_dir(source, target)
    before, after = project.portrait(source), project.portrait(target)
    if cancelled.is_set():
        raise Stopped("已取消生成变装过程。")
    with Image.open(before) as first, Image.open(after) as last:
        sweep = OutfitSweep(first.convert("RGBA"), last.convert("RGBA"))
    images = [data_uri(p.read_bytes(), "png") for p in (before, after)]
    images.append(jpeg_uri(ribbon_guide()))
    progress("正在按两套形象的画风生成 9 张绸带原画……")

    def render(raw):
        tiles = atlas_tiles(raw, (3, 3), ribbon=True)
        frames = list(sweep.frames(tiles))
        with Image.open(before) as a, Image.open(after) as b:
            frames[0], frames[-1] = a.convert("RGBA"), b.convert("RGBA")
        return frames

    frames, review = reviewed_frames(provider, transform_prompt(note), images,
                                     "参考图1和2是两套独立形象，脸、眼镜和发型允许不同。"
                                     "逐格检查起点、终点和从鞋到头的绸带换装。允许过渡时叠色，检查明显残臂、黑底、分身或整个人跳位。用户调整：" + note,
                                     images[:2], render, progress, cancelled)
    version = uuid4().hex
    work = root / f".{version}.building"
    work.mkdir(parents=True)
    try:
        for index, frame in enumerate(frames, 1):
            if cancelled.is_set():
                raise Stopped("已取消生成变装过程。")
            path = work / f"f{index:02}.png"
            if index in (1, TRANSFORM_COUNT):
                copyfile(before if index == 1 else after, path)
            else:
                save_png(frame, path)
        if cancelled.is_set():
            raise Stopped("已取消生成变装过程。")
        write_json(work / "generation.json", {"note": note, "model": provider.model, "count": TRANSFORM_COUNT, "review": review})
        work.replace(root / version)
        write_json(root / "active.json", {"version": version})
    finally:
        if work.exists():
            rmtree(work, ignore_errors=True)
    return version
