"""Register generated key poses to the active idle drawings and render transparent PNG inbetweens."""
import math

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .catalog import SEATED_REACHES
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
    if key in (*SEATED_REACHES, "sit_wave"):
        return .75
    if key.startswith("sit_"):
        return .88
    return .82


def align_lap(image, base, top, h):
    """Fit the exposed knee and jacket to the resting legs before joining them."""
    # Matching the face cannot align a knee which the artist drew further
    # forward. Measure both sides immediately below the resting hands.
    y0, y1 = round(top+.725*h), round(top+.767*h)

    def edges(frame):
        rows = np.asarray(frame.getchannel("A"))[y0:y1] > 128
        rows = rows[rows.any(axis=1)]
        if not len(rows):
            raise GenerationError("坐姿双膝轮廓缺失。请保持侧坐抱膝，手抬起后露出完整的双腿。")
        return np.median([rows.argmax(axis=1), frame.width-1-rows[:, ::-1].argmax(axis=1)], axis=1)

    target = edges(base)
    shift = edges(image) - target
    span = target[1] - target[0]
    if span < .16*h or max(abs(shift)) > .19*h:
        raise GenerationError("坐姿膝盖或下摆偏移过多，请只移动手臂，膝盖与髋部对齐原图。")
    if max(abs(shift)) < 1:
        return image
    start = round(top+.485*h)
    x = np.arange(image.width, dtype=np.float32)
    dx = np.interp(x, target, shift).astype(np.float32)
    y = np.arange(start, y1, dtype=np.float32)[:, None]
    u = np.clip((y-start) / max(1, y0-start), 0, 1)
    mx = x + dx * u*u*(3-2*u)
    pixels = cv2.remap(np.asarray(image.convert("RGBa")), mx,
                       np.broadcast_to(y, mx.shape), cv2.INTER_LINEAR)
    result = image.copy()
    result.paste(Image.frombytes("RGBa", (image.width, y1-start), pixels.tobytes()).convert("RGBA"), (0, start))
    return result


def constrain_pose(image, base, key, right_hand, *, tile=None):
    _, top, _, bottom = base.getbbox()
    seated_hands = key in (*SEATED_REACHES, "sit_wave", "sit_clap")
    if seated_hands:
        # Use the opaque silhouette used in review, not antialiasing specks.
        top, bottom, *_ = landmarks(base)
    h = bottom - top
    if seated_hands:
        image = align_lap(image, base, top, h)
    seated = key.startswith("sit_")
    x0, _, x1, _ = head_patch(base, seated)
    yy, xx = np.ogrid[:base.height, :base.width]
    y = (yy - top) / h
    x = (xx - (x0 + x1) / 2) / h
    # The retreating fingers can occupy most of the upper knee. A broad
    # feather here brings back a translucent copy of the idle hands.
    fade = .022 if seated_hands else .09 if seated else .055
    weight = np.clip((fixed_lower_fraction(key) - y) / fade, 0, 1) * np.ones_like(x)
    if key == "sit_pout":
        # Keep the eyes open even if the expression sheet includes a blink.
        weight *= np.clip((.13 - abs(x)) / .035, 0, 1) * np.clip((.47 - y) / .03, 0, 1) * np.clip((y - .36) / .025, 0, 1)
    elif key in ("sit_heart", "sit_glasses", "sit_chin"):
        # Hold the hair, eyes, hem and seated base on the original drawing.
        # Open a corridor for a hand only as it arrives at the cheek/bridge.
        reach = 1 if tile is None else np.clip((tile-2) / 5, 0, 1)
        torso = np.clip((y - .446) / .022, 0, 1)
        if key == "sit_glasses":
            corridor = np.clip((.086 + .46 * (y-.29) - abs(x)) / .024, 0, 1)
            palm = corridor * np.clip((y - (.46 - .195*reach)) / .018, 0, 1)
        elif key == "sit_chin":
            corridor = np.clip((.133 - abs(x-.111)) / .026, 0, 1)
            palm = corridor * np.clip((y - (.46 - .116*reach)) / .018, 0, 1)
        else:
            palm = 0
        weight *= np.maximum(torso, palm) * np.clip((.425 - abs(x)) / .025, 0, 1)
    elif key in ("heart", "sit_clap"):
        weight *= np.clip((y - (.43 if seated else .39)) / .025, 0, 1)
        if seated:
            weight *= np.clip((.755 - y) / .022, 0, 1)
    elif key in ("stretch", "cheer", "surprised"):
        # Hands pass the ears. Keep the middle of the face and the waist
        # registered to idle even when a drawing changes the head scale.
        face = np.clip((.165 - abs(x)) / .035, 0, 1) * np.clip((.39-y)/.03, 0, 1)
        if key == "surprised":
            face *= np.clip((.32-y)/.03, 0, 1)
        weight *= 1 - face
        weight *= 1 - np.clip((.115-abs(x))/.03, 0, 1) * np.clip((y-.49)/.06, 0, 1)
    elif key in ("wave", "sit_wave"):
        side = -x if right_hand else x
        # Cover the palm as it crosses the chest, without replacing the
        # opposite arm or eye. Seated hands start further across the lap.
        if seated:
            limit = .163 - .54 * np.clip((y - .385) / .19, 0, 1)
        else:
            limit = .07 - .19 * np.clip((y - .29) / .10, 0, 1)
        weight *= np.clip((side - limit) / .05, 0, 1)
    elif key in ("glasses", "kiss"):
        if key == "glasses":
            fingers = np.clip((.052 + .58 * (y-.25) - abs(x)) / .025, 0, 1)
            weight *= np.maximum(np.clip((y-.34)/.035, 0, 1), fingers * np.clip((y-.228)/.014, 0, 1))
        else:
            weight *= np.clip((y - .285) / .022, 0, 1)
        side = -x if right_hand else x
        # At waist level keep the resting arm even when both hands moved.
        limit = -.13 + .13 * np.clip((y-.42)/.13, 0, 1)
        weight *= np.clip((side - limit) / .025, 0, 1)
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
    unmatched = t*t*(3 - 2*t)
    if not changing_appearance:
        # Keep a single outline at disocclusions while allowing the
        # opaque interior of a turning shoe or sleeve to change gradually.
        overlap = np.minimum(warped[0][:, :, 3], warped[1][:, :, 3]) / 255
        unmatched = overlap * unmatched + (1 - overlap) * float(t >= .5)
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
    # On a rounded or tilted shoe a single row can push a whole toe
    # under a column-coverage threshold. Track the mass near both edges
    # of the sole band so that one pixel cannot shift the entire stance.
    soles = mask[floor - round(.07 * height):floor + 1]
    feet = np.nonzero(soles)[1]
    if not head.size or not feet.size:
        raise GenerationError("无法定位头部或鞋底，请两脚贴地，鞋尖完整入画。")
    left, right = np.quantile(feet, (.04, .96))
    return np.array([top, floor, head.mean(), left, right], dtype=np.float32)


def align_posture(image, target, hip_shift=0):
    # Translate the head without scaling it. Gradually transfer the correction
    # to the knees and feet so a wide squat cannot become a last-frame slide.
    top, floor, head, left, _ = landmarks(image)
    y0, y1, cx, x0, _ = target
    y, x = np.indices((image.height, image.width), dtype=np.float32)
    u = np.clip(((y - y0) / (y1 - y0) - .43) / .5, 0, 1)
    weight = u * u * (3 - 2*u)
    # The right edge can suddenly be a supporting palm or hip. Track the
    # leading shoe at screen left without squeezing the stance to fit a hand.
    mx = x + (head - cx) * (1 - weight) + (left - x0) * weight - hip_shift * 4*weight*(1 - weight)
    my = y + (top - y0) * (1 - weight) + (floor - y1) * weight
    pixels = cv2.remap(np.asarray(image.convert("RGBa")), mx, my, cv2.INTER_LINEAR)
    return Image.frombytes("RGBa", image.size, pixels.tobytes()).convert("RGBA")


def _posture_track(motion, start, end):
    """Plan head, ground and sole positions separately in standing-to-seated time."""
    stand, sit = (end, start) if motion.key == "sit2stand" else (start, end)
    first, last = landmarks(stand), landmarks(sit)
    t = np.linspace(0, 1, motion.count, dtype=np.float32)
    if motion.key == "sit2stand":
        t = t[::-1]
    # Hinge forward over the knees before transferring the weight to the
    # supporting hand. Keep the feet planted at the start of the squat.
    progress = t*t*(3 - 2*t)
    reach = np.sin(np.pi*t)**2 * (first[1] - first[0])
    targets = first + progress[:, None] * (last - first)
    targets[:, 2] -= .035 * reach
    turn = np.clip((t - .12) / .82, 0, 1)
    targets[:, 3:] = first[3:] + (turn*turn*(3 - 2*turn))[:, None] * (last[3:] - first[3:])
    return targets, progress, reach


def posture_heads(frames, targets, progress, standing_height):
    """Move facial features on a single path between the actual idle drawings."""
    # Register the endpoint heads in the same local coordinates. The torso,
    # joint motion and supporting hands still come from the drawn key poses.
    h = standing_height
    radius, margin = round(.36*h), round(.04*h)
    y, x = np.indices((round(.48*h), radius*2), dtype=np.float32)
    grid = np.stack((x, y), axis=2)

    def head(image, target):
        top, _, cx = target[:3]
        rgba = cv2.remap(np.asarray(image.convert("RGBa")), x + cx-radius, y + top-margin,
                         cv2.INTER_LINEAR)
        return Image.frombytes("RGBa", (x.shape[1], x.shape[0]), rgba.tobytes()).convert("RGBA")

    a, b = head(frames[0], targets[0]), head(frames[-1], targets[-1])
    forward, backward = displacement(a, b), displacement(b, a)
    def collar(frame, target):
        top, _, cx = map(round, target[:3])
        radius = round(.15*h)
        y0 = top + round(.35*h)
        band = np.asarray(frame.getchannel("A"))[y0:top+round(.46*h), max(0,cx-radius):cx+radius]
        widths = (band > 128).sum(axis=1)
        return y0 - top + int(np.argmin(widths))

    initial, final = collar(frames[0], targets[0]), collar(frames[-1], targets[-1])
    rows, cols = np.indices((frames[0].height, frames[0].width), dtype=np.float32)
    side = np.clip((abs(x-radius)/h-.07)/.08, 0, 1)
    for i, frame in enumerate(frames):
        if i in (0, len(frames)-1):
            yield frame
            continue
        t = float(abs(progress[i]-progress[0]))
        face = tween(a, b, forward, backward, grid, t, changing_appearance=True)
        top, _, cx = targets[i, :3]
        neck = initial + (final-initial)*t
        delta = np.clip(collar(frame, targets[i])-neck, -.06*h, .06*h)
        # Match both ends of the neck before compositing. Taper to zero
        # well above the legs, preserving the support foot and shoe angle.
        mix = np.clip((.65 - (rows-top)/h)/.22, 0, 1)
        mix *= np.clip(((rows-top)/h - .24)/.12, 0, 1)
        pixels = cv2.remap(np.asarray(frame.convert("RGBa")), cols, (rows+mix*delta).astype(np.float32), cv2.INTER_LINEAR)
        result = Image.frombytes("RGBa", frame.size, pixels.tobytes()).convert("RGBA")
        edge = neck + (.01+.028*side)*h
        mask = Image.fromarray(np.uint8(255*np.clip((edge+margin-y)/(.015*h), 0, 1)))
        result.paste(face, (round(cx)-radius, round(top)-margin), mask)
        yield result


def posture_frames(motion, poses):
    # A four-drawing source can be recovered from frames 1/16/25/40 of a
    # legacy clip. New sheets explicitly draw the joint changes at nine keys.
    legacy = len(poses) == 4
    if legacy:
        # The two old squat poses were drawn at 15/39 and 24/39 of
        # the movement. Keep the same relative timing at the new rate.
        keys = tuple(round(k * (motion.count - 1) / 39) for k in (0, 15, 24, 39))
    elif len(poses) == len(motion.keyframes):
        keys = motion.keyframes
    else:
        raise GenerationError("站坐切换需要完整的九格原画或旧版四张关键姿势。")
    targets, progress, reach = _posture_track(motion, poses[0], poses[-1])
    # A small counterbalance on legacy squats keeps the hips behind the head.
    middle = [align_posture(pose, targets[k], .03*reach[k] if legacy else 0)
              for k, pose in zip(keys[1:-1], poses[1:-1])]
    poses = [poses[0], *middle, poses[-1]]
    grid = np.indices((poses[0].height, poses[0].width), dtype=np.float32)[::-1].transpose(1, 2, 0).copy()
    for segment, (start, end) in enumerate(zip(keys, keys[1:])):
        a, b = poses[segment:segment+2]
        yield a
        if end == start + 1:
            continue
        # The dense drawings need only a local match. A global silhouette
        # shift at palm contact would pull the shoes towards the hand.
        forward = displacement(a, b, legacy)
        backward = displacement(b, a, legacy)
        for i in range(start + 1, end):
            # The head follows the eased path, but wrists and knees can
            # still be moving as the head settles. Keep enough travel
            # for them in the last few frames, and on the first push up.
            eased = (progress[i] - progress[start]) / (progress[end] - progress[start])
            fraction = .5 * (eased + (i - start) / (end - start))
            frame = tween(a, b, forward, backward, grid, fraction)
            yield align_posture(frame, targets[i])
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
    left = band[:, :max(0, cx-gap)].sum()
    right = band[:, cx+gap:].sum()
    if max(left, right) <= 1.3 * min(left, right):
        return None  # Both sleeves moved. Keep the original print orientation.
    return bool(left > right)


def align_reaching_hand(poses, key):
    """Choose the moving sleeve once, including when a drawing switches hands."""
    start = poses[0]
    top, floor, cx, *_ = landmarks(start)
    drawings = poses.copy()
    sides = [right_arm_moved(start, pose) for pose in drawings[1:]]
    right_hand = sides.count(True) > sides.count(False)
    for i, side in enumerate(sides, 1):
        image = poses[i]
        if side is None:
            side = right_hand
        if key == "glasses" and i >= 5 and side != right_hand:
            # Reuse a correctly handed contact instead of flipping the
            # glasses and clothing when the artist changed sides at the peak.
            near = (4, 6, 7) if i == 5 else (7, 6, 8)
            matching = next((j for j in near if sides[j-1] == right_hand), None)
            if matching:
                image, side = drawings[matching], right_hand
        if side != right_hand:
            # Keep the other side of the garment and the hair parting fixed.
            arm = image.transform(start.size, Image.Transform.AFFINE,
                                  (-1, 0, 2*float(cx), 0, 1, 0), Image.Resampling.BICUBIC)
            y, x = np.ogrid[:start.height, :start.width]
            depth = (y-top)/(floor-top)
            outward = (x-cx) * (-1 if right_hand else 1)/(floor-top)
            # At chest height a full half-image reflection also reverses
            # printed lettering and asymmetric badges for a single frame.
            # Allow the fingertip to cross the centre only near the face.
            limit = -.07 + .144 * np.clip((depth-.38)/.11, 0, 1)
            near = np.clip((outward-limit)/.025, 0, 1)
            hand = np.clip((depth-.232)/.018, 0, 1)
            mask = Image.fromarray(np.uint8(255*near*hand))
            image = Image.composite(arm, start, mask)
        poses[i] = constrain_pose(image, start, key, right_hand)
    return right_hand


def stretch_eyes(frames, start, blink):
    """Keep glasses and both eyelids together while the arms pass the face."""
    from .idle import closed_eyes
    try:
        closed = closed_eyes(start, blink, False)
    except GenerationError:
        # A legacy idle may have no separately drawn blink.
        yield from frames
        return
    top, floor, cx, *_ = landmarks(start)
    y, x = np.ogrid[:start.height, :start.width]
    h = floor - top
    area = np.maximum(abs(x-cx)/(.183*h), abs((y-top)/h-.26)/.106)
    mask = Image.fromarray(np.uint8(255*np.clip((1-area)/.16, 0, 1)))
    for i, frame in enumerate(frames):
        yield Image.composite(closed if 4 <= i <= 11 else start, frame, mask)


def steady_wave(poses, seated, right_hand):
    # After the lift, use the same exposed clothing and lap throughout
    # both wrist sweeps. Other drawings sometimes put the lifted hand
    # back on the knee while also drawing it beside the ear.
    top, floor, cx, *_ = landmarks(poses[0])
    height = floor - top
    y, x = np.ogrid[:poses[0].height, :poses[0].width]
    outward = (x - cx) * (-1 if right_hand else 1) / height
    side = np.clip((outward - (.142 if seated else .10)) / .05, 0, 1)
    upper = np.clip(((.57 if seated else .51) - (y-top)/height) / .05, 0, 1)
    mask = Image.fromarray(np.uint8(255 * side * upper))
    return [*poses[:5], *(Image.composite(pose, poses[4], mask) for pose in poses[5:])]


def seated_bow(start, drawing, blink, dozing, *, standing=False):
    """Use the drawn head inclination, tapering to zero above the resting arms."""
    from .idle import closed_eyes
    top, floor, cx, *_ = landmarks(start)
    height = floor - top
    target = head_motion(drawing, start, "nod" if standing else "sit_doze" if dozing else "sit_nod")
    # Measure the bow in the face interior. Never cross-fade two silhouettes
    # of the same glasses, hair clips or long hair draped over a shoulder.
    flow = displacement(start, target)
    band = flow[round(top+.23*height):round(top+.42*height),
                max(0, round(cx-.16*height)):round(cx+.16*height)]
    dx, dy = np.median(band, axis=(0, 1))
    dx = np.clip(dx, -.022*height, .022*height)
    if standing:
        dx, dy = 0, np.clip(dy, .026*height, .032*height)
    else:
        dy = np.clip(dy, .036*height, .057*height) * (1.1 if dozing else 1)
    closed = start
    if dozing:
        try:
            closed = closed_eyes(start, blink if blink is not None else drawing, True)
        except GenerationError:
            closed = closed_eyes(start, drawing, True)
    y, x = np.indices((start.height, start.width), dtype=np.float32)
    depth = (y-top)/height
    neck = np.clip((.48-depth)/.17 if standing else (.59-depth)/.19, 0, 1)
    weight = neck*neck*(3 - 2*neck)
    # The face rotates down a little farther than the crown.
    vertical = weight * (.32 + .68*np.clip(depth/(.28 if standing else .35), 0, 1))
    outward = [start]
    for i in range(1, 8):
        t = i/7
        amount = t*t*(3 - 2*t)
        pose = closed if dozing and i >= 4 else start
        pixels = cv2.remap(np.asarray(pose.convert("RGBa")), x - amount*dx*weight,
                           y - amount*dy*vertical, cv2.INTER_CUBIC)
        frame = Image.frombytes("RGBa", start.size, pixels.tobytes()).convert("RGBA")
        edge = round(top+.60*height)
        frame.paste(start.crop((0, edge, start.width, start.height)), (0, edge))
        outward.append(frame)
    yield from outward
    yield from reversed(outward)


def center_jump(base, drawing, index):
    frame = _align_jump_face(base, drawing, index)
    # Leave the ground as the legs straighten. On the return stroke
    # the knees then bend immediately on contact, without a standing beat.
    if index in (3, 4):
        _, top, _, floor = base.getbbox()
        rise = min(frame.getbbox()[1], round((floor-top) * (.012 if index == 3 else .032)))
        lifted = Image.new("RGBA", frame.size)
        lifted.paste(frame, (0, -rise))
        return lifted
    return frame


def _align_jump_face(base, drawing, index):
    # A raised hand can become the highest point. Match the eyes instead
    # of using either wrist to place the face during flight.
    top, floor, cx, *_ = landmarks(base)
    height = floor - top
    x, y = round(cx), round(top + .27*height)
    rx, ry = round(.14*height), round(.04*height)
    patch = gray(base)[max(0, y-ry):y+ry, max(0, x-rx):x+rx]
    if patch.size == 0 or patch.std() < 5:
        return drawing
    result = cv2.matchTemplate(gray(drawing), patch, cv2.TM_CCOEFF_NORMED)
    _, score, _, (left, upper) = cv2.minMaxLoc(result)
    if score < .55 or abs(left+rx-x) > .05*height:
        return drawing
    dy = height * (0, .029, .055, .013, -.025, -.072, -.113, -.132)[index]
    if abs(upper+ry-y-dy) > .055*height:
        return drawing
    rows, cols = np.indices((base.height, base.width), dtype=np.float32)
    weight = np.clip((floor-rows-.17*height)/(.43*height), 0, 1)
    mx = cols + (left+rx-x)*weight
    my = rows + (upper+ry-y-dy)*weight
    pixels = cv2.remap(np.asarray(drawing.convert("RGBa")), mx, my, cv2.INTER_CUBIC)
    return Image.frombytes("RGBa", drawing.size, pixels.tobytes()).convert("RGBA")


def key_pose_frames(motion, candidates, start, end, right_hand=False, *, blink=None):
    key = motion.key
    if key == "nod":
        yield from seated_bow(start, candidates[-1], None, False, standing=True)
        return
    if key in ("sit_nod", "sit_doze") and blink is not None:
        yield from seated_bow(start, candidates[-1], blink, key == "sit_doze")
        return
    if key == "sit_rock":
        yield from rocking_frames(motion, start, candidates)
        return
    _, start_top, _, start_bottom = start.getbbox()
    height = start_bottom - start_top
    if motion.is_transition:
        if len(candidates) != len(motion.keyframes):
            raise GenerationError("站坐切换需要九格完整原画，请按三行三列绘制每个过渡姿势。")
        targets, progress, _ = _posture_track(motion, start, end)
        poses = [start]
        for k, candidate in zip(motion.keyframes[1:-1], candidates[1:-1]):
            ref = int(k >= motion.count / 2)
            top, bottom = targets[k, :2]
            poses.append(register_pose(candidate, (start, end)[ref], motion.postures[ref] == "idle_sit", top, bottom))
        frames = list(posture_frames(motion, [*poses, end]))
        yield from posture_heads(frames, targets, progress, max(targets[:, 1]-targets[:, 0]))
        return

    poses = [start]
    seated = motion.postures[0] == "idle_sit"
    for i, candidate in enumerate(candidates[1:], 1):
        top, bottom = start_top, start_bottom
        if key in (*SEATED_REACHES, "jump", "stretch", "cheer") and i == 8:
            # A second rendering at contact can shift the fingertip by an
            # entire eye. Hold the exact same drawing for both frames.
            break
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
            registered = center_jump(start, align_posture(registered, target), i)
        elif key not in ("glasses", "kiss"):
            registered = constrain_pose(registered, start, key, right_hand, tile=i)
        poses.append(registered)
    if key in ("glasses", "kiss"):
        right_hand = align_reaching_hand(poses, key)
    if key in ("wave", "sit_wave"):
        poses = steady_wave(poses, seated, right_hand)
    frames = gesture_frames(motion, poses, right_hand)
    if key == "stretch" and blink is not None:
        frames = stretch_eyes(frames, start, blink)
    yield from frames


def order_seated_reach(poses):
    """Correct adjacent out-of-order drawings in a one-way lift, preserving both ends."""
    _, top, _, floor = poses[0].getbbox()
    h = floor - top
    crop = (0, round(top + .32*h), poses[0].width, round(top + .75*h))
    samples = [np.asarray(im.crop(crop).convert("RGBa").resize((112, 40), Image.Resampling.BOX))
               for im in poses]

    def distance(a, b):
        return cv2.absdiff(a, b).mean()

    # In a four-frame window only the outer two links change when the
    # middle pair is reversed. Keep the artist's order for ambiguous cases.
    ordered = list(poses)
    for i in range(1, len(ordered)-2):
        a, b, c, d = samples[i-1:i+3]
        if distance(a, c) + distance(b, d) < .85 * (distance(a, b) + distance(c, d)):
            samples[i], samples[i+1] = c, b
            ordered[i], ordered[i+1] = ordered[i+1], ordered[i]
    return ordered


def gesture_frames(motion, poses, right_hand=False):
    key, start = motion.key, poses[0]
    steps = list(zip(motion.keyframes, range(len(poses))))
    halfway = motion.count // 2
    if key in SEATED_REACHES:
        # Keep the same anatomy on the way down, without flow across hands.
        reach = order_seated_reach(poses[:halfway])
        yield from reach
        yield from reversed(reach)
        return
    if key in ("nod", "sit_nod", "sit_doze"):
        # Keep a single direction all the way to the chosen expression.
        # Alternate drawings often blink independently of each other.
        steps = [(0, 0), (motion.keyframes[-1], 1)]
    elif key == "sit_clap":
        # A generated separation may already be back on the knees. Reuse
        # the chest-height approach between contacts, then lower only once.
        for index in (0, 1, 2, 3, 4, 5, 6, 4, 3, 5, 6, 4, 3, 2, 1, 0):
            yield poses[index]
        return
    elif key in ("wave", "sit_wave"):
        # Repeat the drawn wrist sweep, then retrace the lift.
        # Blending distant hands across the silhouette leaves a second arm.
        for index in (*motion.keyframes, 5, 6, 7, 3, 2, 1, 0):
            yield poses[index]
        return
    elif key in ("glasses", "heart", "surprised"):
        steps = steps[:8]
    elif key == "kiss":
        # A palm moves from the lips to outside the silhouette. Optical
        # flow through occlusion can leave fragments of two wrists.
        for index in (0, 1, 1, 2, 2, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 0):
            yield poses[index]
        return
    if steps[-1][0] < halfway - 1:
        steps.append((halfway - 1, len(poses) - 1))
    frames = list(interpolate_poses(poses, steps))
    # Mirror the actual drawings and inbetweens for the return trip.
    if len(frames) == halfway:
        frames += frames[::-1]
    if key == "surprised":
        frames = surprise_face(frames, start, poses[-1], motion.keyframes[-1])
    for i, frame in enumerate(frames):
        if key == "glasses":
            # At contact move the bridge, fingertip and both lenses together.
            contact = min(i, len(frames) - 1 - i)
            if contact > 5:
                _, y0, _, y1 = start.getbbox()
                h = y1 - y0
                shift = h * .008 * (contact - 5) / 2
                y, x = np.indices((start.height, start.width), dtype=np.float32)
                lift = np.clip((.14 - abs((y-y0)/h - .26)) / .065, 0, 1)
                pixels = cv2.remap(np.asarray(frame.convert("RGBa")), x, y + shift*lift, cv2.INTER_LINEAR)
                shifted = Image.frombytes("RGBa", frame.size, pixels.tobytes()).convert("RGBA")
                # Avoid a premultiplied-alpha round trip on the stationary feet.
                frame = frame.copy()
                frame.paste(shifted.crop((0, 0, frame.width, round(y0+.41*h))))
        if frame is not start and key not in ("jump", "glasses"):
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
