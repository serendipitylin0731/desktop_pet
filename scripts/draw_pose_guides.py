"""Draw the neutral motion references shipped with the Seedream workflow."""
import json
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from portrait_pet.catalog import ASSETS, MOTIONS

CELL = 256
STAND = {
    "head": (128, 67), "neck": (128, 100), "hip": (128, 161),
    "el": (95, 135), "er": (161, 135), "hl": (93, 162), "hr": (163, 162),
    "kl": (110, 192), "kr": (146, 192), "fl": (108, 222), "fr": (148, 222),
}
SIT = {
    "head": (129, 111), "neck": (130, 144), "hip": (148, 213),
    "el": (100, 177), "er": (146, 175), "hl": (101, 180), "hr": (115, 181),
    "kl": (97, 178), "kr": (113, 182), "fl": (76, 221), "fr": (94, 225),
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


def rock_pose(tile):
    # Rotate the spine and head about the hips. The hands rest on the knees
    # throughout, so neither the leg silhouette nor the contact points move.
    angle = math.radians((0, -3, 0, 3)[tile])
    cx, cy = SIT["hip"]
    pose = SIT.copy()
    for joint in ("head", "neck", "el", "er"):
        x, y = SIT[joint]
        pose[joint] = (round(cx + (x-cx)*math.cos(angle) - (y-cy)*math.sin(angle)),
                       round(cy + (x-cx)*math.sin(angle) + (y-cy)*math.cos(angle)))
    return pose


def wave_pose(base, tile, right_hand):
    if tile == 0:
        return base
    # Move a single arm instead of mirroring the seated body or cutting
    # across its bent elbow. The elbow stays put during the wrist motion.
    arm, sign = ("l", -1) if right_hand else ("r", 1)
    cx, cy = base["head"]
    lift = ((19, 50, 30, 65), (48, 37, 39, 60), (56, 18, 43, 48)) if base is SIT else (
        (50, 82, 39, 67), (62, 56, 44, 62), (58, 26, 44, 52))
    sweep = ((46, 1, 43, 39), (54, 2, 43, 39), (62, 5, 43, 39),
             (54, 2, 43, 39), (46, 1, 43, 39))
    dx, dy, ex, ey = (lift + sweep)[tile-1]
    return {**base, "e"+arm: (cx + sign*ex, cy + ey), "h"+arm: (cx + sign*dx, cy + dy)}


def motion_pose(key, tile):
    # Tile order defines the drawings. Motion.keyframes separately sets
    # their timestamps, including holds, reversals and the return stroke.
    base = SIT if key.startswith("sit_") else STAND
    if key in ("stand2sit", "sit2stand"):
        t = tile / 3
        t = 1 - t if key == "sit2stand" else t
        braced = {**SIT, "hr": (181, 218), "er": (166, 183), "hl": (98, 200)}
        fold = {**SQUAT, "head": (128, 82), "fl": (97, 222), "fr": (130, 223),
                "kl": (104, 184), "kr": (133, 184), "hl": (98, 177), "hr": (152, 179)}
        braced.update(head=(129, 97), fl=(86, 221), fr=(112, 224))
        return pose_at([(0, STAND), (1/3, fold), (2/3, braced), (1, SIT)], t), "neutral"
    if key == "sit_rock":
        return rock_pose(tile), "neutral"
    if key in ("wave", "sit_wave"):
        return wave_pose(base, tile, False), "neutral"
    if key == "jump":
        squat = {**SQUAT, "head": (128, 81), "neck": (128, 114), "hip": (128, 181),
                 "hl": (78, 174), "hr": (178, 174), "fl": STAND["fl"], "fr": STAND["fr"]}
        takeoff = {**STAND, "el": (91, 129), "er": (165, 129), "hl": (70, 115), "hr": (186, 115)}
        apex = {"head": (128, 44), "neck": (128, 77), "hip": (128, 137),
                "el": (80, 79), "er": (176, 79), "hl": (65, 43), "hr": (191, 43),
                "kl": (103, 161), "kr": (153, 161), "fl": (113, 189), "fr": (143, 189)}
        # Airborne motion starts after toe-off and decelerates at the apex.
        t = (0, 1, 2, 3, 4, 5.4, 6.4, 7, 7)[tile]
        return pose_at([(0, STAND), (2, squat), (4, takeoff), (7, apex)], t), "open" if tile > 4 else "neutral"
    if key == "stretch":
        midway = {**base, "el": (77, 122), "er": (179, 122), "hl": (61, 92), "hr": (195, 92)}
        high = {**base, "el": (83, 81), "er": (173, 81), "hl": (80, 57), "hr": (176, 57)}
        peak = {**base, "el": (88, 74), "er": (168, 74), "hl": (94, 25), "hr": (162, 25)}
        return pose_at([(0, base), (3, midway), (5, high), (7, peak)], tile), "blink" if tile >= 4 else "neutral"
    if key == "kiss":
        touch = {**base, "er": (164, 119), "hr": (130, 86)}
        release = {**touch, "hr": (145, 91)}
        extend = {**base, "er": (162, 118), "hr": (183, 97)}
        lower = {**base, "er": (166, 135), "hr": (179, 149)}
        return pose_at([(0, base), (3, touch), (4, release), (6, extend),
                        (7, extend), (8, lower)], tile), "pout" if 2 <= tile <= 5 else "neutral"
    if key == "cheer":
        waist = {**base, "hl": (99, 147), "hr": (157, 147)}
        ears = {**base, "el": (79, 111), "er": (177, 111), "hl": (85, 78), "hr": (171, 78)}
        raised = {**base, "el": (83, 89), "er": (173, 89), "hl": (80, 50), "hr": (176, 50)}
        chest = {**base, "el": (87, 133), "er": (169, 133), "hl": (91, 110), "hr": (165, 110)}
        return pose_at([(0, base), (1, waist), (3, chest), (5, ears), (7, raised)], tile), "open" if tile >= 4 else "neutral"
    if key == "sit_clap":
        apart = {**base, "el": (99, 169), "er": (159, 169), "hl": (105, 154), "hr": (151, 154)}
        touch = {**apart, "hl": (120, 154), "hr": (136, 154)}
        return pose_at([(0, base), (2, apart), (3, touch)], tile), "neutral"
    if key.endswith("glasses"):
        x, y = base["head"]
        raised = {**base, "er": (x+36, y+57), "hr": (x+29, y+39)}
        approach = {**base, "er": (x+36, y+44), "hr": (x+17, y+24)}
        touch = {**base, "er": (x+34, y+42), "hr": (x+4, y+11)}
        return (base, raised, approach, touch)[tile], "neutral"

    expression = "neutral"
    if key == "surprised":
        changed = {**base, "el": (99, 118), "er": (157, 118), "hl": (104, 81), "hr": (152, 81)}
        expression = "open" if tile >= 2 else "neutral"
    elif key == "sit_chin":
        changed = {**base, "head": (134, 115), "neck": (133, 146),
                   "er": (135, 184), "hr": (151, 142)}
    elif key.endswith("nod") or key == "sit_doze":
        delta = 8 if key == "sit_doze" else 6
        x, y = base["head"]
        changed = {**base, "head": (x, y+delta)}
        if key == "sit_doze" and tile >= 2:
            expression = "blink"
    elif key.endswith("heart"):
        changed = {**base, "el": (102, base["neck"][1] + 39), "er": (154, base["neck"][1] + 39),
                   "hl": (120, base["neck"][1] + 25), "hr": (136, base["neck"][1] + 25)}
    elif key == "sit_pout":
        changed = base
        expression = "pout" if tile >= 2 else "neutral"
    else:
        raise ValueError(f"Missing motion guide for {key}")
    return pose_at([(0, base), (3, changed)], tile), expression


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
    # Keep the forearm connected to any hand in front of the face.
    for side in ("l", "r"):
        px, py = pose["h"+side]
        if abs(px - x) < 34 and py < y + 36:
            segment([pose["e"+side], (px, py)], 12, limb)
            oval((px, py), 8, 8, face, edge)
    return out


def mark_wave(frame, pose, tile, right_hand):
    marker = ImageDraw.Draw(frame)
    arm, sign = ("l", -1) if right_hand else ("r", 1)
    x, y = pose["h"+arm]
    ink = "#ab6035"
    marker.line((pose["e"+arm], (x, y)), fill=ink, width=9)
    marker.ellipse((x-6, y-6, x+6, y+6), fill=ink)
    if tile >= 3:
        tilt = sign * (3 - 3*abs(tile - 6)) if tile >= 4 else 3*sign
        for offset, length in ((-5, 9), (-2, 12), (1, 13), (4, 10)):
            dx = sign * offset
            marker.line((x+dx, y, x+dx+tilt, y-length), fill=ink, width=2)
        marker.line((x-sign*3, y, x-sign*9, y-5), fill=ink, width=3)


def main():
    assets = ASSETS / "poses"
    assets.mkdir(exist_ok=True)
    mannequin = figure(STAND, "neutral", head_radius=31)
    portrait_guide = Image.new("RGB", mannequin.size, "#f5f0e9")
    portrait_guide.paste(mannequin, mask=mannequin.getchannel("A"))
    portrait_guide.resize((448, 448), Image.Resampling.LANCZOS).save(ASSETS / "proportion.png", optimize=True)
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
        columns = math.isqrt(len(motion.keyframes))
        assert columns**2 == len(motion.keyframes)
        atlas = Image.new("RGB", (CELL * columns, CELL * columns), "#ff00ff")
        wave = motion.key in ("wave", "sit_wave")
        right_hand = atlas.copy() if wave else None
        for tile in range(len(motion.keyframes)):
            pose, expression = motion_pose(motion.key, tile)
            frame = figure(pose, expression)
            origin = (tile % columns * CELL, tile // columns * CELL)
            if wave:
                mark_wave(frame, pose, tile, False)
                alternate = wave_pose(SIT if motion.key == "sit_wave" else STAND, tile, True)
                right_frame = figure(alternate, expression)
                mark_wave(right_frame, alternate, tile, True)
                right_hand.paste(right_frame, origin, right_frame)
            geometry[motion.key].append(frame.getbbox())
            atlas.paste(frame, origin, frame)
        atlas.save(assets / f"{motion.key}-1.jpg", quality=89, subsampling=0, optimize=True)
        if right_hand is not None:
            right_hand.save(assets / f"{motion.key}-1-right.jpg", quality=89, subsampling=0, optimize=True)
    (assets / "geometry.json").write_text(json.dumps(geometry, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
