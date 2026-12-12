import math

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter

from .catalog import IDLE_BLINK_FRAMES, IDLE_BREATH_FRAMES
from .seedream import GenerationError


def eye_centers(base, aligned, sitting):
    w, h = base.size
    # Closing the eyes exposes skin over both dark irises. Find that paired change
    # in the face, allowing a small difference in the heights of the two eyes.
    gain = np.asarray(aligned.convert("L"), dtype=float) - np.asarray(base.convert("L"), dtype=float)
    opaque = (np.asarray(base.getchannel("A")) > 245) & (np.asarray(aligned.getchannel("A")) > 245)
    score = gaussian_filter(np.maximum(gain, 0) * opaque, (max(1, h * .009), max(1, w * .022)))
    y0, y1 = (int(h * .15), int(h * (.49 if sitting else .39)))
    halves = [(int(w * .14), int(w * .49)), (int(w * .51), int(w * .86))]
    bands = [score[y0:y1, x0:x1] for x0, x1 in halves]
    row = int(np.minimum(bands[0].max(axis=1), bands[1].max(axis=1)).argmax())
    dy = max(2, round(h * .014))
    start, end = max(0, row - dy), min(y1 - y0, row + dy + 1)
    eyes = []
    for (x0, _), band in zip(halves, bands):
        y, x = np.unravel_index(band[start:end].argmax(), band[start:end].shape)
        if band[start + y, x] < 10:
            raise GenerationError("两格的睁眼和闭眼差异不清晰，请强调左栏睁眼、右栏轻闭双眼，再生成待机。")
        eyes.append((x0 + x, y0 + start + y))
    return eyes


def align_brows(base, aligned, eyes, spacing):
    w = base.width
    # Register using the brow and hairline above the irises. In a blink the
    # lids change shape, so the eyes themselves would be a poor alignment target.
    center_y = (eyes[0][1] + eyes[1][1]) // 2
    margin = max(1, round(spacing * .14))
    x0, x1 = max(margin, eyes[0][0] - spacing // 3), min(w - margin, eyes[1][0] + spacing // 3)
    y0, y1 = max(margin, center_y - round(spacing * .75)), center_y - round(spacing * .23)
    if x1 > x0 and y1 > y0:
        reference = np.asarray(base.convert("L"), dtype=np.int16)[y0:y1:2, x0:x1:2]
        candidate = np.asarray(aligned.convert("L"), dtype=np.int16)

        def mismatch(offset):
            dx, dy = offset
            sample = candidate[y0 + dy:y1 + dy:2, x0 + dx:x1 + dx:2]
            return np.minimum(abs(sample - reference), 60).mean() + .12 * (abs(dx) + abs(dy))

        offsets = range(-margin, margin + 1)
        dx, dy = min(((x, y) for y in offsets for x in offsets), key=mismatch)
        aligned = aligned.transform(base.size, Image.Transform.AFFINE, (1, 0, dx, 0, 1, dy))
    return aligned


def closed_eyes(opened, closed, sitting):
    """Keep the open pose, including its silhouette, and transfer only its eyelids."""
    left, top, right, bottom = opened.getbbox()
    base = opened.crop((left, top, right, bottom))
    aligned = closed.crop(closed.getbbox()).resize(base.size, Image.Resampling.LANCZOS)
    eyes = eye_centers(base, aligned, sitting)
    spacing = eyes[1][0] - eyes[0][0]
    aligned = align_brows(base, aligned, eyes, spacing)
    opaque = (np.asarray(base.getchannel("A")) > 245) & (np.asarray(aligned.getchannel("A")) > 245)
    w, h = base.size
    yy, xx = np.ogrid[:h, :w]
    mask = np.zeros((h, w))
    for x, y in eyes:
        radius = np.maximum(abs(xx - x) / (.48 * spacing), abs(yy - y - .04 * spacing) / (.43 * spacing))
        mask = np.maximum(mask, np.clip((1 - radius) / .22, 0, 1))
    patch = Image.composite(aligned, base, Image.fromarray((mask * opaque * 255).astype("uint8")))
    result = opened.copy()
    result.paste(patch, (left, top))
    result.putalpha(opened.getchannel("A"))
    return result


def idle_frames(opened, closed, motion):
    blink = closed_eyes(opened, closed, motion.key == "idle_sit")
    _, top, _, bottom = opened.getbbox()
    height = bottom - top
    pivot = top + round(height * .64)
    for index in range(motion.count):
        pose = blink if index in IDLE_BLINK_FRAMES else opened
        phase = (index % IDLE_BREATH_FRAMES) / (IDLE_BREATH_FRAMES - 1)
        rise = height * .006 * (1 - math.cos(math.tau * phase)) / 2
        if rise == 0:
            yield pose
            continue
        # Stretch only above the waist. The feet and the seated contact point stay fixed.
        inverse = (pivot - top) / (pivot - top + rise)
        upper = pose.transform((pose.width, pivot), Image.Transform.AFFINE,
                               (1, 0, 0, 0, inverse, pivot * (1 - inverse)), Image.Resampling.BICUBIC)
        frame = pose.copy()
        frame.paste(upper, (0, 0))
        yield frame
