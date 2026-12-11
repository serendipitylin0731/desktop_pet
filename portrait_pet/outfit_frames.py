from itertools import pairwise

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter1d

from .catalog import TRANSFORM_COUNT, TRANSFORM_KEYS
from .seedream import GenerationError


def ribbon_guide():
    # The generator paints the traveling effect on its own layer. Each cell has
    # enough space for a continuous front fold and two tapered ends.
    side = 300
    sheet = Image.new("RGB", (3 * side, 3 * side), "#ff00ff")
    for cell, frame in enumerate(TRANSFORM_KEYS):
        phase = frame * np.pi / (TRANSFORM_COUNT - 1)
        x = np.linspace(-1, 1, 90)
        y = 10 * np.cos(x * np.pi + phase) + 7 * x * np.cos(phase)
        width = 1 + 4 * (1 - x*x) * (1.2 + .45 * np.sin(4*x + phase))
        cx, cy = (cell % 3 + .5) * side, (cell // 3 + .5) * side
        above = list(zip(cx + 120*x, cy + y - width))
        below = list(zip(cx + 120*x, cy + y + width))
        ImageDraw.Draw(sheet).polygon(above + below[::-1], fill="#edce9b")
    return sheet


def ribbon_tile(tile):
    canvas = Image.new("RGBA", (300, 128))
    tile = tile.copy()
    tile.thumbnail((296, 124), Image.Resampling.LANCZOS)
    canvas.paste(tile, ((canvas.width - tile.width) // 2, (canvas.height - tile.height) // 2))
    return canvas


class OutfitSweep:
    def __init__(self, before, after):
        self.before = before
        self.after = after
        figures = [np.asarray(image.getchannel("A")) > 96 for image in (before, after)]
        if before.size != after.size or not all(shape.any() for shape in figures):
            raise GenerationError("两套形象需要使用画布大小一致、包含完整人物的立绘。")
        occupied = figures[0] | figures[1]
        ys, xs = occupied.nonzero()
        top, bottom = int(ys.min()), int(ys.max())
        self.height = bottom - top + 1
        self.bottom = bottom
        y, x = np.ogrid[:before.height, :before.width]
        width = int(xs.max() - xs.min() + 1)
        center = (int(xs.min()) + int(xs.max())) / 2
        self.rows = y - .018 * self.height * np.cos((x - center) * np.pi / width)
        # Treat the head as one moving portrait, even when the two pictures place
        # the eyes at different heights, or only one of them has glasses.
        # The narrow point below each head approximates the neckline in these
        # front-facing portraits. A large head should not pull the other portrait's jacket with it.
        necks = []
        for silhouette in figures:
            first, last = top + round(.25 * self.height), top + round(.46 * self.height)
            spans = silhouette[first:last]
            widths = spans.shape[1] - spans.argmax(axis=1) - spans[:, ::-1].argmax(axis=1)
            necks.append(first + int(gaussian_filter1d(widths.astype(float), sigma=3).argmin()))
        neck = max(necks)
        self.head = Image.fromarray(np.uint8(np.clip((neck + .03*self.height - y)
                                                    / (.06*self.height), 0, 1) * 255))
        self.head = self.head.resize(before.size)
        self.behind_head = np.clip((neck - y) / (.065 * self.height), 0, 1)
        rows = np.flatnonzero(occupied.any(axis=1))
        left = occupied[rows].argmax(axis=1)
        right = occupied.shape[1] - occupied[rows, ::-1].argmax(axis=1)
        # Smooth the traced silhouette so the ribbon width does not jump at a cuff or shoe.
        self.left, self.right = (gaussian_filter1d(np.interp(np.arange(before.height), rows, edge),
                                                   sigma=max(1, self.height * .035)) for edge in (left, right))

    def level(self, frame):
        t = frame / (TRANSFORM_COUNT - 1)
        t = t * t * (3 - 2 * t)
        return self.bottom + self.height * (.025 - 1.05 * t)

    def frames(self, tiles):
        from .motion_frames import displacement, tween

        keys = [0, *TRANSFORM_KEYS, TRANSFORM_COUNT - 1]
        ribbons = [ribbon_tile(tile) for tile in tiles]
        ribbons = [ribbons[0], *ribbons, ribbons[-1]]
        def grid(size):
            return np.stack(np.meshgrid(*(np.arange(n, dtype=np.float32) for n in size)), axis=2)

        face_grid = grid(self.before.size)
        front = displacement(self.before, self.after)
        back = displacement(self.after, self.before)
        ribbon_grid = grid(ribbons[0].size)
        for (start, stop), (a, b) in zip(pairwise(keys), pairwise(ribbons)):
            if a is not b:
                forward, backward = displacement(a, b), displacement(b, a)
            for frame in range(start, stop):
                if frame == 0:
                    yield self.before
                    continue
                level = self.level(frame)
                reveal = np.clip(.5 + (self.rows - level) / (.034 * self.height), 0, 1)
                body = Image.composite(self.after, self.before, Image.fromarray(np.uint8(reveal * 255)))
                # Give even radically different heads several frames to change together.
                t = min(1., max(0., (frame / (TRANSFORM_COUNT - 1) - .46) / .47))
                if 0 < t < 1:
                    head = tween(self.before, self.after, front, back, face_grid, t,
                                 changing_appearance=True)
                else:
                    head = self.after if t >= 1 else self.before
                figure = Image.composite(head, body, self.head)
                ribbon = a
                if frame != start and a is not b:
                    ribbon = tween(a, b, forward, backward, ribbon_grid, (frame - start) / (stop - start))
                self.wrap(figure, ribbon, level, frame)
                yield figure
        yield self.after

    def wrap(self, figure, ribbon, level, frame):
        row = int(np.clip(round(level), 0, figure.height - 1))
        left, right = self.left[row], self.right[row]
        width = max(8, round((right - left) * 1.21))
        ribbon = ribbon.resize((width, max(1, round(width * ribbon.height / ribbon.width))),
                               Image.Resampling.LANCZOS)
        layer = Image.new("RGBA", figure.size)
        layer.paste(ribbon, (round((left + right - width) / 2), round(level - ribbon.height / 2)))
        # Let the front fold pass behind the face. The two ends remain visible at the sides.
        face = self.behind_head * (np.asarray(figure.getchannel("A")) / 255)
        fade = min(frame, TRANSFORM_COUNT - 1 - frame, 3) / 3
        alpha = np.asarray(layer.getchannel("A")) * (1 - face) * fade
        layer.putalpha(Image.fromarray(np.uint8(alpha)))
        figure.alpha_composite(layer)
