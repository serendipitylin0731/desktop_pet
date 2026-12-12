"""Register generated key poses to the active idle drawings and render transparent PNG inbetweens."""
import math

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
    if key in ("nod", "sit_nod", "sit_doze"):
        return .62
    if key.startswith("sit_"):
        return .88
    return .82


def constrain_pose(image, base, key, right_hand):
    _, top, _, bottom = base.getbbox()
    h = bottom - top
    seated = key.startswith("sit_")
    x0, _, x1, _ = head_patch(base, seated)
    yy, xx = np.ogrid[:base.height, :base.width]
    y = (yy - top) / h
    x = (xx - (x0 + x1) / 2) / h
    weight = np.clip((fixed_lower_fraction(key) - y) / (.09 if seated else .055), 0, 1) * np.ones_like(x)
    if key == "sit_pout":
        # Keep the eyes open even if the expression sheet includes a blink.
        weight *= np.clip((.13 - abs(x)) / .035, 0, 1) * np.clip((.47 - y) / .03, 0, 1) * np.clip((y - .36) / .025, 0, 1)
    elif key in ("heart", "sit_heart", "sit_clap"):
        weight *= np.clip((y - (.43 if seated else .36)) / .035, 0, 1)
    elif key in ("wave", "sit_wave"):
        side = -x if right_hand else x
        # Cover the palm as it crosses the chest, without replacing the
        # opposite arm or eye. Seated hands start further across the lap.
        if seated:
            limit = .07 - .36 * np.clip((y - .37) / .22, 0, 1)
        else:
            limit = .07 - .19 * np.clip((y - .29) / .10, 0, 1)
        weight *= np.clip((side - limit) / .05, 0, 1)
    elif key in ("glasses", "sit_glasses", "kiss"):
        weight *= np.clip((y - (.23 if seated else .18)) / .035, 0, 1)
        if not seated:
            side = -x if right_hand else x
            weight *= np.clip((side + .13) / .05, 0, 1)
    elif key in ("nod", "sit_nod", "sit_doze"):
        # Fade inside the collar, keeping shoulders and the hands underneath.
        limit = .56 if seated else .47
        weight *= np.clip((limit - y) / .085, 0, 1)
        # Keep the hair behind the neck where the bowed head reveals it.
        collar = np.clip((y - limit + .18) / .06, 0, 1)
        weight *= 1 - collar * (1 - np.asarray(image.getchannel("A")) / 255)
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


def landmarks(image):
    """Measure the hairline and sole band, ignoring translucent edges and the hem."""
    mask = np.asarray(image.getchannel("A")) > 128
    rows = np.flatnonzero(mask.any(axis=1))
    if len(rows) < 16:
        raise GenerationError("角色轮廓缺失，请保留完整头部和双脚。")
    top, floor = rows[[0, -1]]
    height = floor - top
    crown = mask[top + int(.04 * height):top + int(.18 * height)]
    head = np.where(crown)[1]
    soles = mask[floor - int(.055 * height):floor + 1]
    feet = np.flatnonzero(soles.mean(axis=0) > .27)
    if not head.size or not feet.size:
        raise GenerationError("无法定位头部或鞋底，请两脚贴地，鞋尖完整入画。")
    return np.array([top, floor, head.mean(), feet[0], feet[-1]], dtype=np.float32)


def align_posture(image, target):
    # Translate the head without scaling it. Gradually transfer the correction
    # to the knees and feet so a wide squat cannot become a last-frame slide.
    top, floor, head, left, right = landmarks(image)
    y0, y1, cx, x0, x1 = target
    y, x = np.indices((image.height, image.width), dtype=np.float32)
    u = np.clip(((y - y0) / (y1 - y0) - .43) / .5, 0, 1)
    weight = u * u * (3 - 2*u)
    # Limit the compression to keep the inverse map monotone even if the
    # drawing shows crossed legs.
    span = max(1, x1 - x0)
    width = max(.5 * span, span - .8 * (right - left))
    side = np.clip((x - (x0 + x1)/2) / width + .5, 0, 1)
    foot_shift = (left - x0) * (1 - side) + (right - x1) * side
    mx = x + (head - cx) * (1 - weight) + foot_shift * weight
    my = y + (top - y0) * (1 - weight) + (floor - y1) * weight
    pixels = cv2.remap(np.asarray(image.convert("RGBa")), mx, my, cv2.INTER_LINEAR)
    return Image.frombytes("RGBa", image.size, pixels.tobytes()).convert("RGBA")


def posture_frames(motion, poses):
    first, last = landmarks(poses[0]), landmarks(poses[-1])
    poses = [poses[0], align_posture(poses[1], (2*first + last)/3),
             align_posture(poses[2], (first + 2*last)/3), poses[-1]]
    grid = np.indices((poses[0].height, poses[0].width), dtype=np.float32)[::-1].transpose(1, 2, 0).copy()
    # A single easing curve through both intermediate drawings. Restarting
    # easing at each key would introduce two unintended stops.
    knot = motion.keyframes[1] / (motion.count - 1)
    ease = (knot - 1/3) / (knot * (1 - knot) * (1 - 2*knot))
    for segment, (start, end) in enumerate(zip(motion.keyframes, motion.keyframes[1:])):
        a, b = poses[segment:segment+2]
        forward = displacement(a, b, True)
        backward = displacement(b, a, True)
        yield a
        for i in range(start + 1, end):
            t = i / (motion.count - 1)
            progress = t + ease * t * (1 - t) * (2*t - 1)
            yield tween(a, b, forward, backward, grid, progress * 3 - segment, changing_appearance=True)
    yield poses[-1]


def surprise_face(frames, base, peak, peak_index):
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
    ImageDraw.Draw(face).ellipse((cx-height*.088, top+height*.24, cx+height*.088, top+height*.42), fill=255)
    face = face.filter(ImageFilter.GaussianBlur(3))
    for index, frame in enumerate(frames):
        t = min(1, index / peak_index, (len(frames) - 1 - index) / peak_index)
        eased = t*t*(3-2*t)
        if not eased:
            yield base
            continue
        expression = base.copy()
        size = (mouth.width, max(3, round(mouth.height * (.23 + .77*eased))))
        mask = patch_mask.resize(size, Image.Resampling.LANCZOS).point(lambda v: int(v * min(1, eased*3)))
        expression.paste(mouth.resize(size, Image.Resampling.LANCZOS), (mx-rx, my-size[1]//2), mask)
        yield Image.composite(expression, frame, face)


def rocking_frames(motion, base, poses):
    """Drive one connected head, neck and torso from the two drawn leans."""
    top, floor, cx, *_ = landmarks(base)
    height = floor - top

    # Position relative to the planted shoes is invariant to atlas recentering.
    # The two leans set the range. Never paste a redrawn head over an idle neck.
    def lean(image):
        y0, y1, x, left, right = landmarks(image)
        return (x - (left + right) / 2) / (y1 - y0)

    spread = abs(lean(poses[3]) - lean(poses[1]))
    amplitude = np.clip(math.atan(spread / 1.2), math.radians(2.6), math.radians(4))
    y, x = np.indices((base.height, base.width), dtype=np.float32)
    hip = top + .73 * height
    # A shared rotation down past the collar, tapering into the lap. The
    # forward arm meets the knees higher up than the back of the jacket.
    front = np.clip((cx - x) / (.26 * height), 0, 1)
    u = np.clip(((y - top) / height - .50) / (.27 - .12 * front), 0, 1)
    strength = 1 - u*u*(3 - 2*u)
    source = np.asarray(base.convert("RGBa"))
    for i in range(motion.count):
        if i in (0, motion.count-1):
            yield base
            continue
        angle = strength * np.float32(amplitude * math.sin(math.tau * i / (motion.count - 1)))
        sin, cos = np.sin(angle), np.cos(angle)
        mx = cx + (x-cx)*cos - (y-hip)*sin
        my = hip + (x-cx)*sin + (y-hip)*cos
        pixels = cv2.remap(source, mx, my, cv2.INTER_CUBIC)
        result = Image.frombytes("RGBa", base.size, pixels.tobytes()).convert("RGBA")
        fixed = math.ceil(top + .77 * height)
        result.paste(base.crop((0, fixed, base.width, base.height)), (0, fixed))
        yield result


def head_motion(candidate, base, key):
    # Matching a lowered face against an upright one can lock onto a single
    # eye and enlarge the head. Use the hair silhouette for these actions.
    def crown(image):
        top, floor, cx, *_ = landmarks(image)
        band = np.asarray(image.getchannel("A"))[int(top):int(top + (floor-top)*.29)] > 128
        return top, floor - top, cx, np.percentile(band.sum(axis=1), 92)

    top, height, cx, width = crown(base)
    y0, _, x0, span = crown(candidate)
    if span < 8:
        raise GenerationError("头部轮廓不完整，点头时请保持完整头部入画。")
    dy = height * (.041 if key == "sit_doze" else .032)
    ratio = span / width
    y, x = np.indices((base.height, base.width), dtype=np.float32)
    # Taper at the neck instead of moving the whole torso.
    fade = np.clip((.5 - (y-top) / height) / .16, 0, 1)
    mx = x0 + (x - cx) * ratio
    my = y0 + (y - top - dy*fade) * ratio
    pixels = cv2.remap(np.asarray(candidate.convert("RGBa")), mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR)
    return Image.frombytes("RGBa", base.size, pixels.tobytes()).convert("RGBA")


def right_arm_moved(base, pose):
    # The drawing may use either hand at the bridge of the glasses. Inspect
    # the vacated sleeve on the torso, not the fingers near the midline.
    _, top, _, bottom = base.getbbox()
    h = bottom - top
    x0, _, x1, _ = head_patch(base, False)
    cx = (x0 + x1) // 2
    diff = cv2.absdiff(np.asarray(base.convert("RGBa")), np.asarray(pose.convert("RGBa")))
    band = diff[top + round(h*.52):top + round(h*.77)]
    gap = round(h*.09)
    return band[:, :max(0, cx-gap)].sum() > band[:, cx+gap:].sum()


def key_pose_frames(motion, candidates, start, end, right_hand=False):
    key = motion.key
    if key == "sit_rock":
        yield from rocking_frames(motion, start, candidates)
        return
    _, start_top, _, start_bottom = start.getbbox()
    height = start_bottom - start_top
    if motion.is_transition:
        _, end_top, _, end_bottom = end.getbbox()
        poses = [start]
        for i, base in enumerate((start, end), 1):
            top = start_top + (end_top - start_top) * i/3
            bottom = start_bottom + (end_bottom - start_bottom) * i/3
            poses.append(register_pose(candidates[i], base, motion.postures[i-1] == "idle_sit", top, bottom))
        yield from posture_frames(motion, [*poses, end])
        return

    poses = [start]
    seated = motion.postures[0] == "idle_sit"
    for i, candidate in enumerate(candidates[1:], 1):
        top, bottom = start_top, start_bottom
        if key in ("nod", "sit_nod", "sit_doze") and i < 3:
            # Intermediate expressions are guides, never additional blinks.
            continue
        if key == "jump":
            # Stagger takeoff and the apex. A changing arm span must not
            # scale the entire sprite or drag its feet below the ground.
            top += height * (0, .024, .069, .038, 0, -.056, -.094, -.115, -.119)[i]
            bottom -= height * (0, 0, 0, 0, 0, .063, .13, .16, .165)[i]
        if key in ("nod", "sit_nod", "sit_doze"):
            registered = head_motion(candidate, start, key)
        else:
            registered = register_pose(candidate, start, seated, top, bottom)
        if key == "jump":
            source = landmarks(registered)
            target = source.copy()
            target[0] = top
            target[1] = bottom
            target[2] = landmarks(start)[2]
            target[3:] += target[2] - source[2]
            registered = align_posture(registered, target)
        elif key not in ("glasses", "kiss"):
            registered = constrain_pose(registered, start, key, right_hand)
        poses.append(registered)
    if key in ("glasses", "kiss"):
        right_hand = right_arm_moved(start, poses[3])
        poses[1:] = [constrain_pose(pose, start, key, right_hand) for pose in poses[1:]]
    yield from gesture_frames(motion, poses, right_hand)


def gesture_frames(motion, poses, right_hand=False):
    key, start = motion.key, poses[0]
    steps = list(zip(motion.keyframes, range(len(poses))))
    halfway = motion.count // 2
    if key in ("nod", "sit_nod", "sit_doze"):
        # Keep a single direction all the way to the chosen expression.
        # Alternate drawings often blink independently of each other.
        steps = [(0, 0), (motion.keyframes[-1], 1)]
    elif key in ("wave", "sit_wave"):
        # Repeat the drawn wrist sweep, then retrace the lift. Blending two
        # distant hands across the silhouette leaves a translucent second arm.
        for index in (*motion.keyframes, 5, 6, 7, 3, 2, 1, 0):
            yield poses[index]
        return
    elif key == "sit_clap":
        steps += [(8, 2), (10, 3), (11, 2), (13, 1), (15, 0)]
    elif key == "kiss":
        steps.append((motion.count - 1, 0))
    if steps[-1][0] < halfway - 1:
        steps.append((halfway - 1, len(poses) - 1))
    frames = list(interpolate_poses(poses, steps))
    # Mirror the actual drawings and inbetweens for the return trip.
    if key in ("jump", "stretch", "cheer"):
        # Tiles 8 and 9 show the same apex from the original drawings.
        frames += frames[halfway-2::-1]
    elif len(frames) == halfway:
        frames += frames[::-1]
    if key == "surprised":
        frames = surprise_face(frames, start, poses[-1], motion.keyframes[-1])
    for i, frame in enumerate(frames):
        if key == "glasses":
            # At contact move the bridge, fingertip and both lenses together.
            contact = min(i, len(frames) - 1 - i)
            if contact > motion.keyframes[-2]:
                _, y0, _, y1 = start.getbbox()
                h = y1 - y0
                shift = h * .006 * (contact - motion.keyframes[-2]) / (motion.keyframes[-1] - motion.keyframes[-2])
                y, x = np.indices((start.height, start.width), dtype=np.float32)
                lift = np.clip((.14 - abs((y-y0)/h - .26)) / .065, 0, 1)
                pixels = cv2.remap(np.asarray(frame.convert("RGBa")), x, y + shift*lift, cv2.INTER_LINEAR)
                frame = Image.frombytes("RGBa", frame.size, pixels.tobytes()).convert("RGBA")
        if frame is not start and key != "jump":
            # Restore untouched pixels *after* interpolation too. Flow can
            # otherwise shift an immobile shoe, the other arm or an eyeglass.
            frame = constrain_pose(frame, start, key, right_hand)
        yield frame


def interpolate_poses(poses, steps):
    start = poses[0]
    grid = np.stack(np.meshgrid(np.arange(start.width, dtype=np.float32),
                                np.arange(start.height, dtype=np.float32)), axis=2)
    for (first, a), (last, b) in zip(steps, steps[1:]):
        yield poses[a]
        if last - first < 2:
            continue
        if a == b:
            yield from [poses[a]] * (last - first - 1)
            continue
        forward = displacement(poses[a], poses[b])
        backward = displacement(poses[b], poses[a])
        for index in range(first + 1, last):
            t = (index - first) / (last - first)
            if last - first >= 7:
                t = t*t*(3 - 2*t)
            yield tween(poses[a], poses[b], forward, backward, grid, t, changing_appearance=True)
    yield poses[steps[-1][1]]
