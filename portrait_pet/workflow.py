import json
import re
from time import time_ns
from math import isqrt
from pathlib import Path
from shutil import copyfile, rmtree
from uuid import uuid4

from PIL import Image

from . import VERSION
from .catalog import ASSETS, IDLE_BLINK_FRAMES, MOTION_BY_KEY, TRANSFORM_COUNT, TRANSFORM_FRAME_MS
from .idle import idle_frames
from .imaging import atlas_tiles, jpeg_uri, material, portrait_image, save_png, target_photo
from .outfit_frames import OutfitReview, OutfitSweep
from .prompts import motion_prompt, portrait_prompt, portrait_requirements
from .review import inspect_art, motion_criteria, validate_motion
from .seedream import GenerationError, data_uri, generate
from .store import ORIGINAL_OUTFIT, read_json, write_json


class Stopped(GenerationError):
    pass


def reviewed_frames(provider, prompt, images, criteria, references, render, progress, cancelled, requirements=()):
    feedback = []
    for attempt in range(1, 4):
        if cancelled.is_set():
            raise Stopped("已停止生成。")
        correction = " 上次独立审核发现以下问题，请逐项修正：" + "；".join(feedback[-1]) if feedback else ""
        if feedback:
            progress(f"正在按审核意见修正，第 {attempt} 次生成……")
            if requirements:
                correction += " 仍从同一底图出发，同时完成所有原始要求。"
        raw = generate(provider, prompt + correction, images, "2048x2048")
        if cancelled.is_set():
            raise Stopped("已停止生成。")
        try:
            frames = render(raw)
        except (GenerationError, ValueError) as error:
            issues = [str(error)]
        else:
            progress(f"正在逐项核对 {len(requirements)} 条立绘要求……" if requirements else
                     "正在逐帧独立审核姿态、动作、衣着与构图……")
            if cancelled.is_set():
                raise Stopped("已停止生成。")
            issues = inspect_art(provider, criteria, references, frames, requirements)
            if cancelled.is_set():
                raise Stopped("已停止生成。")
            if not issues:
                return frames, {"passed": True, "model": provider.review_model, "attempts": attempt,
                                "frames_checked": len(frames), "corrections": feedback}
        feedback.append(issues)
    raise GenerationError("三次生成均未通过审核，已保留原版本。" + "；".join(feedback[-1]))


def make_portrait(project, provider, note, previous, cancelled, outfit_id=ORIGINAL_OUTFIT, progress=lambda _: None):
    requirements = portrait_requirements(note)
    selected = False
    if previous and requirements:
        # A local edit should not compete with the original photo or other characters.
        images = [data_uri(project.portrait(previous).read_bytes(), "png")]
        criteria = ("参考1是修改前的立绘。对比修改前后，只在用户未要求变化的部位核对身份、表情、"
                    "服装配饰与姿势。与原图相同不能证明修改已完成。")
    else:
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
        criteria = ("参考1是目标人物照片，忽略虚化背景。半身照可以合理补全下半身。"
                    "只在用户未要求修改的部位核对脸型、发型、眼睛遮挡、衣着和配饰。")
    criteria += "成品为三头身Q版，全身含双鞋均入画。"
    if requirements:
        criteria += "用户的完整要求：" + note
    frames, review = reviewed_frames(provider, portrait_prompt(note, selected, previous), images, criteria,
                                     images[:1], lambda raw: [portrait_image(raw)], progress, cancelled, requirements)
    if requirements:
        review["requirements"] = requirements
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
        blink = None
        for key in motion.dependencies:
            paths = project.motion_paths(key, portrait)
            if not paths:
                raise GenerationError(f"缺少这套服装的「{MOTION_BY_KEY[key].label}」，请先完成依赖动作。")
            anchors[key] = paths[0]
            if motion.key in ("stretch", "sit_nod", "sit_doze") and not re.search(r"睁眼|睁开|闭眼|眨眼|摘.*眼镜", note):
                with Image.open(paths[IDLE_BLINK_FRAMES[0]]) as frame:
                    blink = frame.convert("RGBA")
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
                    frames = key_pose_frames(motion, normalized, a.convert("RGBA"), b.convert("RGBA"),
                                             right_hand, blink=blink)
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
        if provider.review_model == "deepseek-flash":
            review["reasoning_effort"] = "high"
        info = {"note": note, "model": provider.model, "renderer": VERSION,
                "count": motion.count, "frame_ms": motion.frame_ms, "review": review}
        if motion.key == "idle_sit":
            info["pose_standard"] = "side-left"
        write_json(work / "generation.json", info)
        work.replace(root / version)
    finally:
        if work.exists():
            rmtree(work, ignore_errors=True)
    return version


def standing_anchor(project, sprite):
    # Match the actual idle frame shown on the desktop, including its fallback
    # when a standing clip is missing, incomplete or muted.
    if project.playback_enabled(sprite, "idle_stand"):
        frames = project.motion_paths("idle_stand", sprite)
        if frames:
            return frames[0]
    return project.portrait(sprite)


def transform_anchors(project, before, after):
    # Versioned relative paths survive moving a pet to another installation.
    return {"source": before.relative_to(project.folder).as_posix(),
            "target": after.relative_to(project.folder).as_posix()}


def transform_sync_plan(project, changed=None):
    """Find active local clips whose selected standing artwork has changed."""
    sprites = sorted({outfit.sprite for outfit in project.outfits() if outfit.sprite})
    affected = set(sprites) if changed is None else set(changed)
    anchors = {}
    plan = []
    for source in sprites:
        for target in sprites:
            if source == target or (source not in affected and target not in affected):
                continue
            # Only the stored direction owns this clip. Reverse playback
            # reuses it and must not cause a second generation.
            paths = project.transform_paths(source, target, allow_reverse=True)
            if not paths or paths[0].parent.parent != project.transform_dir(source, target):
                continue
            info = read_json(paths[0].parent / "generation.json")
            if info.get("model") != "local-outfit-sweep":
                continue
            for sprite in (source, target):
                if sprite not in anchors:
                    anchors[sprite] = standing_anchor(project, sprite)
            if info.get("anchors") != transform_anchors(project, anchors[source], anchors[target]):
                note = info.get("note")
                plan.append((source, target, note if isinstance(note, str) else ""))
    return plan


def make_transform(project, source, target, provider, note, progress, cancelled):
    root = project.transform_dir(source, target)
    if cancelled.is_set():
        raise Stopped("已取消生成变装过程。")
    before, after = standing_anchor(project, source), standing_anchor(project, target)
    progress("正在核对双向变装的站姿……")
    with Image.open(before) as first, Image.open(after) as last:
        sweep = OutfitSweep(first.convert("RGBA"), last.convert("RGBA"), note)
    review = OutfitReview(sweep)
    version = uuid4().hex
    work = root / f".{version}.building"
    work.mkdir(parents=True)
    try:
        for index, frame in enumerate(sweep.frames(), 1):
            if cancelled.is_set():
                raise Stopped("已取消生成变装过程。")
            path = work / f"f{index:02}.png"
            if index in (1, TRANSFORM_COUNT):
                copyfile(before if index == 1 else after, path)
            else:
                save_png(frame, path)
            with Image.open(path) as saved:
                review.check(saved)
            progress(f"双向变装已合成并检查 {index}/{TRANSFORM_COUNT} 帧")
        if cancelled.is_set():
            raise Stopped("已取消生成变装过程。")
        write_json(work / "generation.json", {
            "note": note, "model": "local-outfit-sweep", "renderer": VERSION,
            "pair_revision": time_ns(),
            "anchors": transform_anchors(project, before, after),
            "count": TRANSFORM_COUNT, "frame_ms": TRANSFORM_FRAME_MS, "review": review.result(),
        })
        work.replace(root / version)
        write_json(root / "active.json", {"version": version})
    finally:
        if work.exists():
            rmtree(work, ignore_errors=True)
    return version
