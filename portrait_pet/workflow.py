import json
from pathlib import Path
from shutil import rmtree
from uuid import uuid4

from PIL import Image

from .catalog import ASSETS
from .imaging import atlas_tiles, jpeg_uri, material, portrait_image, save_png, target_photo
from .prompts import motion_prompt, portrait_prompt
from .seedream import GenerationError, data_uri, generate
from .store import write_json


class Stopped(GenerationError):
    pass


def make_portrait(project, provider, note, previous, cancelled):
    photo = Image.open(project.source).convert("RGB")
    mask = Image.open(project.selection).convert("L") if project.selection.is_file() else None
    selected = mask is not None and bool(mask.getbbox())
    images = [jpeg_uri(target_photo(photo, mask)), data_uri((ASSETS / "style.png").read_bytes(), "png"),
              data_uri((ASSETS / "proportion.png").read_bytes(), "png")]
    if previous:
        images.append(data_uri(project.portrait(previous).read_bytes(), "png"))
    raw = generate(provider, portrait_prompt(note, selected, previous), images, "2048x2048")
    if cancelled.is_set():
        raise Stopped("已取消生成。")
    image = portrait_image(raw)
    version = uuid4().hex
    path = project.portrait(version)
    save_png(image, path)
    try:
        write_json(path.with_name("generation.json"), {"note": note, "model": provider.model, "base": previous})
    except OSError:
        rmtree(path.parent, ignore_errors=True)
        raise
    return version


def make_motion(project, portrait, motion, provider, note, progress, cancelled):
    root = project.assets_for(portrait, motion.key)
    work = root / f".{uuid4().hex}.building"
    work.mkdir(parents=True)
    version = uuid4().hex
    try:
        avatar = data_uri(project.portrait(portrait).read_bytes(), "png")
        use_sit = motion.group == "坐姿动作" or motion.key in ("stand2sit", "sit2stand")
        sit = project.motion_paths("idle_sit") if use_sit else []
        sit_uri = data_uri(sit[0].read_bytes(), "png") if sit else ""
        guides = json.loads((ASSETS / "poses" / "geometry.json").read_text(encoding="utf-8"))
        _, stand_top, _, stand_bottom = guides["idle_stand"][0]
        scale = 510 / (stand_bottom - stand_top)
        geometry = guides[motion.key]
        sheets = motion.count // 16
        for sheet in range(sheets):
            if cancelled.is_set():
                raise Stopped("已停止余下生成。")
            progress(f"{motion.label} · 正在生成第 {sheet + 1}/{sheets} 张动作图")
            guide = ASSETS / "poses" / f"{motion.key}-{sheet + 1}.jpg"
            images = [avatar, data_uri(guide.read_bytes(), "jpeg")]
            if sit_uri:
                images.append(sit_uri)
            raw = generate(provider, motion_prompt(motion, sheet, note, bool(sit_uri)), images, "2048x2048")
            if cancelled.is_set():
                raise Stopped("已停止余下生成。")
            progress(f"{motion.label} · 正在分离帧与处理透明边缘")
            for index, frame in enumerate(atlas_tiles(raw), start=sheet * 16):
                _, top, _, bottom = geometry[index]
                target_height = round((bottom - top) * scale)
                baseline = round(595 + (bottom - stand_bottom) * scale)
                save_png(material(frame, target_height, baseline), work / f"f{index + 1:02}.png")
        write_json(work / "generation.json", {"note": note, "model": provider.model, "count": motion.count})
        work.replace(root / version)
    finally:
        if work.exists():
            rmtree(work, ignore_errors=True)
    return version
