"""Draw the neutral motion references shipped with the Seedream workflow."""
import json
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portrait_pet.catalog import ASSETS, MOTIONS

CELL = 256
STAND = {
    "head": (128, 67), "neck": (128, 100), "hip": (128, 161),
    "el": (95, 135), "er": (161, 135), "hl": (93, 162), "hr": (163, 162),
    "kl": (110, 192), "kr": (146, 192), "fl": (108, 222), "fr": (148, 222),
}
SIT = {
    "head": (129, 111), "neck": (130, 144), "hip": (134, 213),
    "el": (98, 179), "er": (161, 178), "hl": (111, 185), "hr": (142, 184),
    "kl": (104, 183), "kr": (148, 184), "fl": (103, 223), "fr": (148, 223),
}
SQUAT = {**STAND, "head": (128, 91), "neck": (128, 124), "hip": (128, 189),
         "el": (87, 158), "er": (168, 158), "hl": (91, 196), "hr": (163, 196),
         "kl": (100, 186), "kr": (156, 186), "fl": (105, 223), "fr": (151, 223)}
COLORS = {"outline": "#4f485a", "body": "#a59db2", "limb": "#c8c0d1", "face": "#e6e0eb"}


def pose_at(keyframes, position):
    for (a_time, a), (b_time, b) in zip(keyframes, keyframes[1:]):
        if a_time <= position <= b_time:
            u = (position - a_time) / (b_time - a_time)
            return {joint: (x + (b[joint][0] - x) * u, y + (b[joint][1] - y) * u)
                    for joint, (x, y) in a.items()}
    return keyframes[-1][1]


def shift(pose, x, y, joints=None):
    names = pose.keys() if joints is None else joints
    return {**pose, **{n: (pose[n][0] + x, pose[n][1] + y) for n in names}}


def motion_pose(key, index, count):
    t = index / (count - 1)
    base = SIT if key.startswith("sit_") else STAND
    expression = "neutral"
    if key in ("stand2sit", "sit2stand"):
        t = 1 - t if key == "sit2stand" else t
        braced = {**SIT, "hr": (181, 218), "er": (166, 183), "hl": (98, 200)}
        return pose_at([(0, STAND), (0.38, SQUAT), (0.72, braced), (1, SIT)], t), expression
    if key == "jump":
        lift = {**STAND, "el": (87, 130), "er": (169, 130), "hl": (76, 112), "hr": (180, 112),
                "kl": (106, 179), "kr": (149, 179), "fl": (115, 205), "fr": (141, 205)}
        return pose_at([(0, STAND), (0.18, SQUAT), (0.44, shift(lift, 0, -34)), (0.60, shift(lift, 0, -24)),
                        (0.80, SQUAT), (1, STAND)], t), "open" if 0.30 < t < 0.72 else expression
    if key in ("wave", "sit_wave"):
        head_y = base["head"][1]
        raised = {**base, "er": (168, head_y + 38), "hr": (172, head_y - 4)}
        outer = {**raised, "hr": (190, head_y + 9)}
        return pose_at([(0, base), (0.26, raised), (0.40, outer), (0.54, raised),
                        (0.68, outer), (0.79, raised), (1, base)], t), expression
    if key == "stretch":
        changed = {**base, "el": (88, 74), "er": (168, 74), "hl": (94, 25), "hr": (162, 25)}
        midway = {**base, "el": (73, 127), "er": (183, 127), "hl": (65, 100), "hr": (191, 100)}
        return pose_at([(0, base), (.21, midway), (.46, changed), (.60, changed), (1, base)], t), "blink" if t > .21 else expression
    elif key == "cheer":
        lifted = shift(base, 0, -5)
        changed = {**lifted, "el": (83, 89), "er": (173, 89), "hl": (80, 56), "hr": (176, 56)}
        expression = "open" if 0.25 < t < 0.78 else expression
    elif key == "surprised":
        changed = {**base, "el": (99, 118), "er": (157, 118), "hl": (104, 81), "hr": (152, 81)}
        expression = "open" if 0.25 < t < 0.72 else expression
    elif key == "sit_clap":
        apart = {**base, "el": (99, 169), "er": (159, 169), "hl": (104, 153), "hr": (152, 153)}
        touch = {**apart, "hl": (124, 153), "hr": (131, 153)}
        return pose_at([(0, base), (0.26, apart), (0.40, touch), (0.54, apart),
                        (0.68, touch), (0.79, apart), (1, base)], t), expression
    elif key == "sit_chin":
        changed = {**base, "head": (139, 119), "neck": (136, 146),
                   "er": (148, 184), "hr": (153, 145)}
    else:
        return original_pose(key, base, t, expression)
    return pose_at([(0, base), (0.39, changed), (0.64, changed), (1, base)], t), expression


def original_pose(key, base, t, expression):
    if key.endswith("nod") or key == "sit_doze":
        delta = 9 if key.endswith("nod") else 17
        changed = shift(base, 3, delta, ("head",))
        if (key.endswith("nod") and 0.35 < t < 0.67) or (key == "sit_doze" and 0.24 < t < 0.80):
            expression = "blink"
    elif key.endswith("heart"):
        changed = {**base, "el": (102, base["neck"][1] + 39), "er": (154, base["neck"][1] + 39),
                   "hl": (122, base["neck"][1] + 25), "hr": (135, base["neck"][1] + 25)}
    elif key.endswith("glasses"):
        changed = {**base, "er": (162, base["neck"][1] + 18), "hr": (133, base["head"][1] + 7)}
    elif key == "kiss":
        touch = {**base, "er": (164, 119), "hr": (130, 89)}
        extend = {**base, "er": (162, 118), "hr": (183, 97)}
        return pose_at([(0, base), (0.35, touch), (0.63, extend), (1, base)], t), "pout" if 0.24 < t < 0.72 else expression
    elif key == "sit_pout":
        changed = shift(base, 0, 3, ("head",))
        expression = "pout" if 0.22 < t < 0.80 else expression
    else:  # sit_rock
        upper = ("head", "neck", "el", "er", "hl", "hr")
        return shift(base, math.sin(t * 4 * math.pi) * 10, abs(math.sin(t * 4 * math.pi)) * 3, upper), expression
    return pose_at([(0, base), (0.39, changed), (0.64, changed), (1, base)], t), expression


def figure(pose, expression, head_radius=35):
    out = Image.new("RGBA", (CELL, CELL))
    draw = ImageDraw.Draw(out)
    edge, body, limb, face = (COLORS[n] for n in ("outline", "body", "limb", "face"))
    def oval(center, x, y, color, outline=None):
        cx, cy = center
        draw.ellipse((cx - x, cy - y, cx + x, cy + y), fill=color, outline=outline, width=3)
    def segment(points, width, color):
        for thickness, fill in ((width + 5, edge), (width, color)):
            draw.line(points, fill=fill, width=thickness, joint="curve")
            for point in points:
                oval(point, thickness // 2, thickness // 2, fill)
    hx, hy = pose["hip"]
    nx, ny = pose["neck"]
    segment([pose["neck"], pose["hip"]], 39, body)
    for i, sign in (("l", -1), ("r", 1)):
        segment([(hx + 10 * sign, hy), pose[f"k{i}"], pose[f"f{i}"]], 18, body)
        oval(pose[f"f{i}"], 12, 8, limb, edge)
    for i, sign in (("l", -1), ("r", 1)):
        segment([(nx + 19 * sign, ny + 14), pose[f"e{i}"], pose[f"h{i}"]], 12, limb)
        oval(pose[f"h{i}"], 8, 8, face, edge)
    x, y = pose["head"]
    oval((x, y), 33, head_radius, face, edge)
    for offset in ((5, 22) if expression == "side" else (-13, 13)):
        if expression == "blink":
            draw.arc((x + offset - 5, y + 1, x + offset + 5, y + 9), 195, 345, fill=edge, width=3)
        else:
            oval((x + offset, y + 3), 3, 5, edge)
    if expression in ("pout", "open"):
        oval((x, y + 16), 4, 4 if expression == "pout" else 6, edge)
    else:
        draw.arc((x - 6, y + 12, x + 6, y + 19), 10, 170, fill=edge, width=2)
    # A raised hand belongs in front of the face during the relevant poses.
    for name in ("hl", "hr"):
        px, py = pose[name]
        if abs(px - x) < 34 and py < y + 36:
            oval((px, py), 8, 8, face, edge)
    return out


def transform_guide():
    atlas = Image.new("RGB", (CELL * 4, CELL * 4), "#ff00ff")
    for index in range(16):
        figure_layer = figure(STAND, "neutral", head_radius=31)
        draw = ImageDraw.Draw(figure_layer)
        if index >= 8:
            draw.rounded_rectangle((111, 108, 145, 155), 6, fill="#7f99a6")
        if 2 <= index <= 13:
            y = 221 - (index - 2) * 10
            draw.arc((80, y - 11, 176, y + 11), 0, 345, "#f4d3a0", 7)
        atlas.paste(figure_layer, (index % 4 * CELL, index // 4 * CELL), figure_layer)
    atlas.save(ASSETS / "poses" / "wardrobe.jpg", quality=89, subsampling=0, optimize=True)


def main():
    assets = ASSETS / "poses"
    assets.mkdir(exist_ok=True)
    mannequin = figure(STAND, "neutral", head_radius=31)
    portrait_guide = Image.new("RGB", mannequin.size, "#f5f0e9")
    portrait_guide.paste(mannequin, mask=mannequin.getchannel("A"))
    portrait_guide.resize((448, 448), Image.Resampling.LANCZOS).save(ASSETS / "proportion.png", optimize=True)
    transform_guide()
    geometry = {}
    for motion in MOTIONS:
        geometry[motion.key] = []
        if motion.is_idle:
            pose = STAND if motion.key == "idle_stand" else SIT
            pair = Image.new("RGB", (512, 512), "#ff00ff")
            for col, expression in enumerate(("neutral", "blink")):
                frame = figure(pose, expression)
                box = frame.getbbox()
                sprite = frame.crop(box)
                scale = min(210 / sprite.width, 400 / sprite.height)
                sprite = sprite.resize((round(sprite.width * scale), round(sprite.height * scale)), Image.Resampling.LANCZOS)
                pair.paste(sprite, (col * 256 + (256 - sprite.width) // 2, 456 - sprite.height), sprite)
            geometry[motion.key] = [box]
            pair.save(assets / f"{motion.key}-1.jpg", quality=89, subsampling=0, optimize=True)
            continue
        indices = motion.keyframes or tuple(range(motion.count))
        columns = math.isqrt(len(indices))
        atlas = Image.new("RGB", (CELL * columns, CELL * columns), "#ff00ff")
        wave = motion.key in ("wave", "sit_wave")
        right_hand = atlas.copy() if wave else None
        for tile, index in enumerate(indices):
            pose, expression = motion_pose(motion.key, index, motion.count)
            frame = figure(pose, expression)
            origin = (tile % columns * CELL, tile // columns * CELL)
            if wave:
                marker = ImageDraw.Draw(frame)
                marker.line((pose["er"], pose["hr"]), fill="#ab6035", width=9)
                x, y = pose["hr"]
                marker.ellipse((x-6, y-6, x+6, y+6), fill="#ab6035")
                if tile >= 2:
                    tilt = 3 if tile == 3 else -2
                    for offset, length in ((-5, 9), (-2, 12), (1, 13), (4, 10)):
                        marker.line((x+offset, y, x+offset+tilt, y-length), fill="#ab6035", width=2)
                    marker.line((x-3, y, x-9, y-5), fill="#ab6035", width=3)
                mirrored = ImageOps.mirror(frame)
                right_hand.paste(mirrored, origin, mirrored)
            geometry[motion.key].append(frame.getbbox())
            atlas.paste(frame, origin, frame)
        atlas.save(assets / f"{motion.key}-1.jpg", quality=89, subsampling=0, optimize=True)
        if right_hand is not None:
            right_hand.save(assets / f"{motion.key}-1-right.jpg", quality=89, subsampling=0, optimize=True)
    (assets / "geometry.json").write_text(json.dumps(geometry, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
