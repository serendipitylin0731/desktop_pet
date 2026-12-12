from io import BytesIO
from pathlib import Path
from uuid import uuid4

import numpy as np
from PIL import Image, ImageFilter, ImageOps
from scipy import ndimage

from .seedream import GenerationError, data_uri

RESAMPLE = Image.Resampling.LANCZOS
CANVAS = 640
PHOTO_LIMIT = 20 * 1024 * 1024
PHOTO_FORMATS = {"JPEG", "PNG", "WEBP"}


def save_png(image, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        image.save(temp, "PNG")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def load_photo(path):
    try:
        if Path(path).stat().st_size > PHOTO_LIMIT:
            raise ValueError("图片大小上限为 20 MB。")
        with Image.open(path) as photo:
            if photo.format not in PHOTO_FORMATS or getattr(photo, "is_animated", False):
                raise ValueError("请选择静态 JPG、PNG 或 WebP 图片。")
            if min(photo.size) < 128 or photo.width * photo.height > 36_000_000:
                raise ValueError("图片最短边需至少 128 像素，总像素不能超过 3600 万。")
            cropped = ImageOps.exif_transpose(photo).convert("RGBA")
            cropped.thumbnail((1800, 1800), RESAMPLE)
            flattened = Image.new("RGB", cropped.size, "#f1ece8")
            flattened.paste(cropped, mask=cropped.getchannel("A"))
            return flattened
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("图片无法读取或已损坏。") from error


def target_photo(photo, mask):
    if mask is None or not mask.getbbox():
        return photo
    left, top, right, bottom = mask.getbbox()
    pad_x = max(32, round((right - left) * 0.18))
    pad_y = max(40, round((bottom - top) * 0.17))
    box = (max(0, left - pad_x), max(0, top - pad_y),
           min(photo.width, right + pad_x), min(photo.height, bottom + pad_y))
    crop = photo.crop(box)
    protection = mask.crop(box).filter(ImageFilter.MaxFilter(31)).filter(ImageFilter.GaussianBlur(9))
    dim = Image.blend(crop.filter(ImageFilter.GaussianBlur(16)), Image.new("RGB", crop.size, "#aca7a6"), 0.66)
    return Image.composite(crop, dim, protection)


def jpeg_uri(image):
    image = image.copy()
    image.thumbnail((1536, 1536), RESAMPLE)
    out = BytesIO()
    image.convert("RGB").save(out, "JPEG", quality=94, subsampling=0)
    return data_uri(out.getvalue(), "jpeg")


def decoded_image(raw):
    try:
        with Image.open(BytesIO(raw)) as opened:
            if opened.width * opened.height > 18_000_000:
                raise GenerationError("生成图片超出可处理尺寸。")
            return opened.convert("RGBA")
    except (OSError, Image.DecompressionBombError) as error:
        raise GenerationError("生图服务返回了无法打开的图片。") from error


def matte(image):
    rgba = np.array(image, dtype=np.uint8)
    if np.mean(rgba[:, :, 3] <= 12) > 0.20:
        return image
    rgb = rgba[:, :, :3].astype(np.int16)
    edge = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]))
    bg = np.median(edge, axis=0)
    r, g, b = rgb.transpose(2, 0, 1)
    gap = min(bg[0], bg[2]) - bg[1]
    if gap > 30 and bg[0] - bg[1] > 85 and bg[2] > 85:
        strength = np.minimum(r, b) - g
        lower = max(9, gap * 0.16)
        upper = gap * 0.66
        alpha = np.clip((upper - strength) * (255 / (upper - lower)), 0, 255)
    else:
        distance = np.max(np.abs(rgb - bg.astype(np.int16)), axis=2)
        flat = distance < 38
        seed = np.zeros(flat.shape, dtype=bool)
        seed[0], seed[-1], seed[:, 0], seed[:, -1] = flat[0], flat[-1], flat[:, 0], flat[:, -1]
        exterior = ndimage.binary_propagation(seed, mask=flat)
        alpha = np.where(exterior, np.clip((distance - 13) * 10, 0, 255), 255)
    rgba[:, :, 3] = alpha
    fringe = (alpha > 0) & (alpha < 245)
    if np.any(fringe):
        color_sources = ndimage.binary_erosion(alpha >= 245)
        if np.any(color_sources):
            # Sample uncontaminated neighboring colors where the mask antialiases the edge.
            nearest = ndimage.distance_transform_edt(~color_sources, return_distances=False, return_indices=True)
            rgba[fringe, :3] = rgba[nearest[0, fringe], nearest[1, fringe], :3]
    rgba[alpha == 0, :3] = 0
    return Image.fromarray(rgba)


def subject(image, *, tile=False, ribbon=False):
    alpha = np.array(image.getchannel("A"))
    height, width = alpha.shape
    labels, _ = ndimage.label(alpha > 40)
    areas = np.bincount(labels.ravel())
    areas[0] = 0
    largest = int(areas.argmax())
    min_area = .003 if ribbon else (.020 if tile else .035)
    if areas[largest] < width * height * min_area:
        if ribbon:
            raise GenerationError("绸带原画缺失或太细，请要求每格画一条清晰完整的绸带。")
        raise GenerationError("没有识别到完整人物。请在提示词中强调单人、纯色背景和全身入画。")
    keep = areas >= max(16, areas[largest] * 0.012)
    keep[0] = False
    if not ribbon:
        # Ignore stray grid numbers outside the character, before measuring its scale.
        margin = max(2, round(min(width, height) * .025))
        silhouette = ndimage.binary_fill_holes(labels == largest)
        vicinity = ndimage.maximum_filter(silhouette, size=2 * margin + 1)
        nearby = np.unique(labels[vicinity])
        keep &= np.isin(np.arange(len(keep)), nearby)
    subject_mask = ndimage.binary_dilation(keep[labels], iterations=2)
    alpha[~subject_mask] = 0
    cleaned = image.copy()
    cleaned.putalpha(Image.fromarray(alpha))
    left, top, right, bottom = cleaned.getbbox()
    clearance = max(2, round(min(width, height) * (0.012 if tile else 0.010)))
    if min(left, top, width - right, height - bottom) < clearance:
        message = "有角色贴边或跨格，请重生成，并要求每格角色之间留空。" if tile else "人物贴边或背景无法扣除，请重生成并要求四周留空。"
        raise GenerationError(message)
    if ribbon:
        if right - left < width * .3 or right - left < (bottom - top) * 1.7:
            raise GenerationError("需要横向舒展的独立绸带。请保留绸带全貌、去除背景和人物。")
    elif bottom - top < height * 0.29 or right - left < width * 0.09:
        raise GenerationError("人物在画面中太小，请要求角色完整且清晰。")
    return cleaned.crop((left, top, right, bottom))


def material(cropped, target_height=510, baseline=595, center=320):
    width, height = cropped.size
    ratio = min(target_height / height, (CANVAS - 36) / width)
    resized = cropped.resize((max(1, round(width * ratio)), max(1, round(height * ratio))), RESAMPLE)
    out = Image.new("RGBA", (CANVAS, CANVAS))
    x = max(0, min(CANVAS - resized.width, round(center - resized.width / 2)))
    out.alpha_composite(resized, (x, max(0, baseline - resized.height)))
    return out


def portrait_image(raw):
    return material(subject(matte(decoded_image(raw))))


def grid_edges(occupancy, divisions):
    length = len(occupancy)
    step = length / divisions
    edges = [0]
    for i in range(1, divisions):
        expected = round(i * step)
        radius = round(step * 0.14)
        at = np.arange(expected - radius, expected + radius + 1)
        score = occupancy[at] * 30 + np.abs(at - expected) / step
        # Center cuts in the gutter. A grid line one pixel above a raised
        # hand can otherwise fail the clearance check despite ample space.
        cut = int(at[np.argmin(score)])
        if occupancy[cut] == 0:
            low = high = cut
            while low > at[0] and not occupancy[low - 1]:
                low -= 1
            while high < at[-1] and not occupancy[high + 1]:
                high += 1
            cut = (low + high) // 2
        edges.append(cut)
    return edges + [length]


def atlas_tiles(raw, grid=(4, 4), *, ribbon=False):
    img = decoded_image(raw)
    if min(img.size) < 768 or not 0.92 < img.width / img.height < 1.08:
        raise GenerationError("动作图尺寸异常，请重试生成正方形画布。")
    cleaned = matte(img)
    occupancy = np.asarray(cleaned.getchannel("A")) > 96
    columns, rows = grid
    x = grid_edges(occupancy.mean(axis=0), columns)
    y = grid_edges(occupancy.mean(axis=1), rows)
    frames = []
    for row in range(rows):
        for col in range(columns):
            tile = cleaned.crop((x[col], y[row], x[col + 1], y[row + 1]))
            try:
                frames.append(subject(tile, tile=True, ribbon=ribbon))
            except GenerationError as error:
                raise GenerationError(f"第 {len(frames) + 1} 格不可用。{error}") from error
    return frames
