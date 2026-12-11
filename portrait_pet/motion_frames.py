"""Register generated key poses to the active idle drawings and render transparent PNG inbetweens."""
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .seedream import GenerationError


def gray(image):
    rgba = np.asarray(image)
    alpha = rgba[:, :, 3].astype(np.float32) / 255
    return (cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY) * alpha + 180 * (1 - alpha)).astype(np.uint8)


def head_patch(image, seated):
    left, top, right, bottom = image.getbbox()
    h = bottom - top
    band = np.asarray(image.getchannel("A"))[top:top + round(h * .23)] > 128
    xs = np.where(band)[1]
    center = np.median(xs) if xs.size else (left + right) / 2
    radius = min((right - left) * .35, h * (.17 if seated else .14))
    return (int(center - radius), int(top + h * .065), int(center + radius), int(top + h * (.39 if seated else .30)))


def register_pose(candidate, reference, seated, target_top, target_bottom):
    # Match the face and hairline, not the overall extent (raised arms change that extent).
    x0, y0, x1, y1 = head_patch(reference, seated)
    template = gray(reference)[y0:y1, x0:x1]
    search = cv2.resize(gray(candidate), None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA)
    search = search[:int(search.shape[0] * .81)]
    best = None
    for ratio in np.linspace(.65, 1.55, 31):
        patch = cv2.resize(template, None, fx=ratio / 2, fy=ratio / 2, interpolation=cv2.INTER_AREA)
        response = cv2.matchTemplate(search, patch, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(response)
        score -= .025 * abs(1 - ratio)
        if best is None or score > best[0]:
            best = (score, ratio, x * 2, y * 2)
    score, ratio, x, y = best
    if score < .36:
        raise GenerationError("动作关键姿势的脸部与待机原图无法对齐，请保持正面、同一人物和完整构图后重新生成。")
    ref_top = reference.getbbox()[1]
    offset = target_top - ref_top
    # Below the neck, register the ground contact separately from the head.
    neck = y1 + offset
    src_neck = y + (y1 - y0) * ratio
    floor = candidate.getbbox()[3]
    if floor <= src_neck + 3:
        raise GenerationError("动作关键姿势缺少下半身，请生成完整全身。")
    yy, xx = np.indices((reference.height, reference.width), dtype=np.float32)
    mx = x + (xx - x0) * ratio
    my = np.where(yy < neck, y + (yy - y0 - offset) * ratio,
                  src_neck + (yy - neck) * (floor - src_neck) / max(1, target_bottom - neck))
    pixels = cv2.remap(np.asarray(candidate.convert("RGBa")), mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR)
    return Image.frombytes("RGBa", reference.size, pixels.tobytes()).convert("RGBA")


def fixed_lower_fraction(key):
    return .82 if key in ("wave", "sit_wave", "stretch", "surprised") else .63


def constrain_pose(image, base, key, right_hand):
    left, top, right, bottom = base.getbbox()
    h, w = bottom - top, right - left
    yy, xx = np.ogrid[:base.height, :base.width]
    y = (yy - top) / h
    x = (xx - (left + right) / 2) / w
    if key == "sit_pout":
        # The sitting silhouette is authoritative even if the model zooms in on the face.
        weight = np.clip((.34 - abs(x)) / .09, 0, 1) * np.clip((.53 - y) / .06, 0, 1) * np.clip((y - .24) / .07, 0, 1)
    else:
        weight = np.clip((fixed_lower_fraction(key) - y) / .045, 0, 1) * np.ones_like(x)
        if key in ("wave", "sit_wave"):
            side = -x if right_hand else x
            weight *= np.clip((side - .06) / .08, 0, 1)
    return Image.composite(image, base, Image.fromarray(np.uint8(weight * 255)))


def displacement(a, b, posture_change=False):
    size = (a.width // 2, a.height // 2)

    def flow_image(im):
        rgba = np.asarray(im)
        # Preserve the silhouette in the flow input even for skin close to the background color.
        luminance = cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY)
        edges = (95 + .62 * luminance) * (rgba[:, :, 3] / 255)
        return cv2.resize(edges.astype(np.uint8), size, interpolation=cv2.INTER_AREA)

    first, last = flow_image(a), flow_image(b)
    initial = None
    if posture_change:
        # A seated shoe can move well outside the optical-flow search radius.
        # Seed that search with the height and lateral silhouette at each body level.
        y, x = np.indices(first.shape, dtype=np.float32)
        def profile(image):
            mask = np.asarray(image.getchannel("A").resize(size)) > 100
            rows = np.where(mask.any(axis=1))[0]
            left = mask[rows].argmax(axis=1)
            right = size[0] - 1 - mask[rows, ::-1].argmax(axis=1)
            return rows, (left + right) / 2
        y0, center0 = profile(a)
        y1, center1 = profile(b)
        to_y = y1[0] + (y - y0[0]) * (y1[-1] - y1[0]) / max(1, y0[-1] - y0[0])
        dx = np.interp(to_y[:, 0], y1, center1) - np.interp(y[:, 0], y0, center0)
        initial = np.stack((np.broadcast_to(dx[:, None], x.shape), to_y - y), axis=-1).astype(np.float32)
    solver = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    solver.setFinestScale(0)
    return cv2.resize(solver.calc(first, last, initial), a.size) * 2


def tween(a, b, forward, backward, grid, t, *, changing_appearance=False):
    warped = []
    for image, flow, fraction in ((a, forward, t), (b, backward, 1 - t)):
        # Invert the source-to-target field at the desired intermediate time.
        coords = grid
        for _ in range(3):
            coords = grid - fraction * cv2.remap(flow, coords, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        warped.append(cv2.remap(np.asarray(image.convert("RGBa")), coords, None, cv2.INTER_LINEAR))
    # Trust the nearer drawing where flow cannot reconcile an occluded arm, hair or knee.
    # Matched texture can blend smoothly. Unmatched ink must retain a single contour.
    error = np.max(cv2.absdiff(*warped), axis=2).astype(np.float32)
    uncertainty = np.clip((cv2.GaussianBlur(error, (7, 7), 0) - 18) / 70, 0, 1)
    # A feature that actually changes between portraits (e.g. disappearing glasses)
    # needs a continuous handoff even when the two drawings have different colors.
    unmatched = t*t*(3 - 2*t) if changing_appearance else float(t >= .5)
    weight = (t + uncertainty * (unmatched - t))[:, :, None]
    pixels = np.uint8(warped[0] * (1 - weight) + warped[1] * weight + .5)
    result = Image.frombytes("RGBa", a.size, pixels.tobytes()).convert("RGBA")
    # Sharpen the moving silhouette when one key exposes background behind a moving limb.
    alpha = pixels[:, :, 3].astype(np.float32) / 255
    mismatch = cv2.absdiff(warped[0][:, :, 3], warped[1][:, :, 3]) / 255
    edge = np.clip((alpha - .34) / .32, 0, 1)
    result.putalpha(Image.fromarray(np.uint8(255 * (alpha + mismatch * (edge - alpha)))))
    return result


def surprise_face(frames, base, peak):
    # Use a single registered open mouth throughout the shot, including the return trip.
    _, top, _, bottom = base.getbbox()
    height = bottom - top
    x0, _, x1, _ = head_patch(base, False)
    cx = (x0 + x1) // 2
    left, right = cx - round(.065 * height), cx + round(.065 * height)
    upper, lower = top + round(.29 * height), top + round(.42 * height)
    roi = gray(peak)[upper:lower, left:right]
    # An open mouth is a compact dark feature below the nose, surrounded by skin.
    radius = max(3, round(height * .027))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1,) * 2)
    contrast = cv2.morphologyEx(roi, cv2.MORPH_BLACKHAT, kernel).astype(np.float32)
    yy, xx = np.indices(contrast.shape)
    prior = np.exp(-((xx - (right-left)/2) / (.044*height))**2 - ((yy + upper - top - .35*height) / (.055*height))**2)
    y, x = np.unravel_index(np.argmax(cv2.GaussianBlur(contrast, (9, 9), 0) * prior), roi.shape)
    mx, my = left + int(x), upper + int(y)
    rx, ry = round(height * .070), round(height * .040)
    mouth = peak.crop((mx-rx, my-ry, mx+rx+1, my+ry+1))
    patch_mask = Image.new("L", mouth.size)
    ImageDraw.Draw(patch_mask).ellipse((1, 1, mouth.width-2, mouth.height-2), fill=255)
    patch_mask = patch_mask.filter(ImageFilter.GaussianBlur(2))
    face = Image.new("L", base.size)
    ImageDraw.Draw(face).ellipse((cx-height*.16, top+height*.13, cx+height*.16, top+height*.44), fill=255)
    face = face.filter(ImageFilter.GaussianBlur(3))
    for index, frame in enumerate(frames):
        t = min(index, 15-index) / 7
        eased = t*t*(3-2*t)
        if not eased:
            yield base
            continue
        expression = base.copy()
        size = (mouth.width, max(3, round(mouth.height * (.23 + .77*eased))))
        mask = patch_mask.resize(size, Image.Resampling.LANCZOS).point(lambda v: int(v * min(1, eased*3)))
        expression.paste(mouth.resize(size, Image.Resampling.LANCZOS), (mx-rx, my-size[1]//2), mask)
        yield Image.composite(expression, frame, face)


def key_pose_frames(motion, candidates, start, end, right_hand=False):
    transition = motion.postures[0] != motion.postures[1]
    poses = [start]
    _, start_top, _, start_bottom = start.getbbox()
    _, end_top, _, end_bottom = end.getbbox()
    cutoff = round(start_top + fixed_lower_fraction(motion.key) * (start_bottom - start_top))
    fixed_lower = start.crop((0, cutoff, start.width, start.height))
    for i in range(1, len(candidates) - int(transition)):
        fraction = i / 3
        use_end = transition and i == 2
        base = end if use_end else start
        seated = motion.postures[int(use_end)] == "idle_sit"
        top, bottom = start_top, start_bottom
        if transition:
            top += (end_top - top) * fraction
            bottom += (end_bottom - bottom) * fraction
        elif motion.key == "sit_doze":
            top += (bottom - top) * .025 * fraction
        registered = register_pose(candidates[i], base, seated, top, bottom)
        poses.append(registered if transition else constrain_pose(registered, base, motion.key, right_hand))
    if motion.key == "stretch":
        # Every moving arm is drawn. Reuse the upward path for the descent.
        yield from poses
        yield from reversed(poses[:7])
        return
    frames = interpolate_poses(motion, poses, start, end, fixed_lower, cutoff, transition)
    if motion.key == "surprised":
        yield from surprise_face(frames, start, poses[-1])
    else:
        yield from frames


def interpolate_poses(motion, poses, start, end, fixed_lower, cutoff, transition):
    if transition:
        poses.append(end)
        steps = list(zip(motion.keyframes, range(4)))
    elif motion.key in ("wave", "sit_wave"):
        steps = [*zip(motion.keyframes, range(4)), (8, 2), (10, 3), (11, 2), (13, 1), (15, 0)]
    else:
        steps = [*zip(motion.keyframes, range(4)), (8, 3), (11, 2), (13, 1), (15, 0)]
    grid = np.stack(np.meshgrid(np.arange(start.width, dtype=np.float32),
                                np.arange(start.height, dtype=np.float32)), axis=2)
    flows = {}
    for (first, a), (last, b) in zip(steps, steps[1:]):
        yield poses[a]
        for index in range(first + 1, last):
            for source, target in ((a, b), (b, a)):
                if (source, target) not in flows:
                    flows[source, target] = displacement(poses[source], poses[target], transition)
            t = (index - first) / (last - first)
            frame = tween(poses[a], poses[b], flows[a, b], flows[b, a], grid, t, changing_appearance=transition)
            if not transition:
                # Preserve the exact floor, shoes and garment hem even during optical interpolation.
                frame.paste(fixed_lower, (0, cutoff))
            yield frame
    yield end
