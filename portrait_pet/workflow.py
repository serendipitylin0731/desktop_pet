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
from .seedream import GenerationError, data_uri, generate
from .store import ORIGINAL_OUTFIT, write_json


class Stopped(GenerationError):
    pass


def make_portrait(project, provider, note, previous, cancelled, outfit_id=ORIGINAL_OUTFIT):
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
    raw = generate(provider, portrait_prompt(note, selected, previous), images, "2048x2048")
    if cancelled.is_set():
        raise Stopped("已取消生成。")
    return save_character(project, raw, provider, note, previous)


def save_character(project, raw, provider, note, base):
    image = portrait_image(raw)
    version = uuid4().hex
    path = project.portrait(version)
    save_png(image, path)
    try:
        write_json(path.with_name("generation.json"), {"note": note, "model": provider.model, "base": base})
    except OSError:
        rmtree(path.parent, ignore_errors=True)
        raise
    return version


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
        raw = generate(provider, motion_prompt(motion, note), images, "2048x2048")
        if cancelled.is_set():
            raise Stopped("已停止余下生成。")
        progress(f"{motion.label} · 正在{'对齐眼部并合成呼吸循环' if motion.is_idle else '分离帧与处理透明边缘'}")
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
        elif motion.keyframes:
            from .motion_frames import key_pose_frames
            progress(f"{motion.label} · 正在对齐固定部位并补齐中间帧")
            with Image.open(start) as a, Image.open(end) as b:
                frames = key_pose_frames(motion, normalized, a.convert("RGBA"), b.convert("RGBA"), right_hand)
        else:
            frames = normalized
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
        write_json(work / "generation.json", {"note": note, "model": provider.model, "count": motion.count})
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
    raw = generate(provider, transform_prompt(note), images, "2048x2048")
    if cancelled.is_set():
        raise Stopped("已取消生成变装过程。")
    progress(f"正在保留服装细节并补齐 {TRANSFORM_COUNT} 帧变装过程……")
    tiles = atlas_tiles(raw, (3, 3), ribbon=True)
    version = uuid4().hex
    work = root / f".{version}.building"
    work.mkdir(parents=True)
    try:
        for index, frame in enumerate(sweep.frames(tiles), 1):
            if cancelled.is_set():
                raise Stopped("已取消生成变装过程。")
            path = work / f"f{index:02}.png"
            if index in (1, TRANSFORM_COUNT):
                copyfile(before if index == 1 else after, path)
            else:
                save_png(frame, path)
        if cancelled.is_set():
            raise Stopped("已取消生成变装过程。")
        write_json(work / "generation.json", {"note": note, "model": provider.model, "count": TRANSFORM_COUNT})
        work.replace(root / version)
        write_json(root / "active.json", {"version": version})
    finally:
        if work.exists():
            rmtree(work, ignore_errors=True)
    return version
