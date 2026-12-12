"""Local wardrobe transitions between two complete, independently drawn portraits."""
import re

import cv2
import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter
from scipy.ndimage import gaussian_filter1d, label

from .catalog import TRANSFORM_COUNT
from .seedream import GenerationError


def effect_style(note):
    colors = (("银|白", "#bdcde7"), ("玫瑰|粉", "#ed90a9"), ("薄荷|青|绿", "#6fcebb"),
              ("紫", "#b19fea"), ("蓝", "#77baf1"))
    custom = re.search(r"#[0-9a-fA-F]{6}(?![0-9a-fA-F])", note)
    color = custom[0] if custom else next((c for pattern, c in colors if re.search(pattern, note)), "#e7ac61")
    intensity = .55 if re.search("轻柔|清淡|淡些|柔和|减弱", note) else 1.0 if "明亮" in note else .84
    if re.search("(?:无|不要|关闭|取消|不加)(?:特效|光效|星光)|纯换装", note):
        intensity = 0
    return ImageColor.getrgb(color), intensity


def check_figure(mask, name):
    labels, count = label(mask, structure=np.ones((3, 3)))
    if not count:
        raise GenerationError(f"{name}缺少完整人物。")
    areas = np.bincount(labels.ravel())[1:]
    if (areas > .025 * areas.max()).sum() > 1:
        raise GenerationError(f"{name}的人物轮廓分离，请使用头身和四肢完整相连的立绘。")
    ys, xs = np.where(labels == 1 + areas.argmax())
    height, width = mask.shape
    top, bottom = int(ys.min()), int(ys.max())
    if bottom - top < .28 * height or min(top, height - 1 - bottom, xs.min(), width - 1 - xs.max()) < 2:
        raise GenerationError(f"{name}人物过小或贴边，请保留从头到鞋底的完整立绘及透明留白。")
    return top, bottom


def smoothstep(t):
    t = np.clip(t, 0, 1)
    return t*t*(3 - 2*t)


def reveal_schedule(rows, top, bottom):
    """Move a soft edge upwards. Keep eyes and glasses on one shared clock."""
    y = (np.arange(rows) - top) / (bottom - top)
    knots = [.415, .56, .76, .90]
    center = np.interp(y, knots, [.70, .565, .337, .185])
    radius = np.interp(y, knots, [.26, .235, .205, .185])
    phase = np.linspace(0, 1, TRANSFORM_COUNT)[:, None]
    mix = smoothstep(.5 + (phase - center) / (2 * radius))
    return np.rint(255 * mix).astype(np.uint8)


def iris_pair(image, top, bottom):
    """Find two dark, round irises with lighter sclera and cheeks in the chibi face."""
    height = bottom - top
    rgba = np.asarray(image)
    band = rgba[top+round(.10*height):top+round(.40*height), :, 3]
    xs = np.nonzero(band > 128)[1]
    if not xs.size or height < 80:
        return None
    cx = np.percentile(xs, (1, 99)).mean()
    x0, x1 = max(0, round(cx-.16*height)), min(image.width, round(cx+.16*height))
    y0 = top+round(.12*height)
    crop = rgba[y0:top+round(.40*height), x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_RGBA2GRAY).astype(np.float32)
    gray[crop[:, :, 3] < 245] = 0
    r = max(2, round(.021*height))
    y, x = np.ogrid[-r:r+1, -r:r+1]
    disk = np.float32(x*x+y*y <= r*r)
    core = cv2.filter2D(gray, -1, disk / disk.sum())
    surround = cv2.GaussianBlur(gray, (0, 0), r*.55)
    d = round(1.63*r)
    left, right = np.roll(surround, d, axis=1), np.roll(surround, -d, axis=1)
    cheek = np.roll(surround, -2*r, axis=0)
    # Reject eyebrows, hair, and bright skin enclosed by an empty frame.
    score = .42*np.minimum(left, right) + .25*np.maximum(left, right) + .33*cheek - core
    y, x = np.ogrid[:score.shape[0], :score.shape[1]]
    u, v = (x+x0-cx)/height, (y+y0-top)/height
    score -= (abs(u)-.073)**2 * 17500 + (v-.27)**2 * 4300
    valid = ((abs(u) > .035) & (abs(u) < .114) & (v > .18) & (v < .344)
             & (x >= d) & (x+d < score.shape[1]) & (y+2*r < score.shape[0])
             & (crop[:, :, 3] > 245) & (core < 145))
    score[~valid] = 0
    maxima = np.nonzero((score == cv2.dilate(score, np.ones((r, r), np.uint8))) & (score > 31))
    points = sorted(zip(score[maxima], maxima[1]+x0, maxima[0]+y0), reverse=True)[:16]
    pairs = [(min(a, b) + .35*max(a, b) - .18*abs(x+z-2*cx) - .35*abs(y-w), x, y, z, w)
             for a, x, y in points for b, z, w in points
             if x < cx < z and .088*height <= z-x <= .2*height and abs(y-w) < .032*height]
    if not pairs:
        return None
    _, x, y, z, w = max(pairs)
    return np.array([[x, y], [z, w]], dtype=np.float32)


class FaceAlignment:
    """Move both drawings to a shared intermediate eye line, leaving outlines intact."""

    def __init__(self, images, bounds):
        self.region = None
        a, b = (iris_pair(image, *bound) for image, bound in zip(images, bounds))
        if a is None or b is None:
            return
        h = min(bottom - top for top, bottom in bounds)
        delta = b-a
        distance = np.linalg.norm(delta, axis=1).max()
        if distance < 1 or distance > .075*h or np.linalg.norm(delta[1]-delta[0]) > .04*h:
            return
        mid = (a+b)/2
        cx, cy = mid.mean(axis=0)
        top = min(bound[0] for bound in bounds)
        x0, x1 = max(0, round(cx-.26*h)), min(images[0].width, round(cx+.26*h))
        y1 = min(images[0].height, round(top+.61*h))
        self.region = (x0, top, x1, y1)
        y, x = np.mgrid[top:y1, x0:x1].astype(np.float32)
        self.grid = np.stack((x, y), axis=-1)
        # Interpolate the span only between the irises. Do not scale the skull.
        u = np.clip((x-mid[0, 0])/(mid[1, 0]-mid[0, 0]), 0, 1)
        shift = delta[0] + u[:, :, None]*(delta[1]-delta[0])
        falloff = smoothstep((y-top)/max(1, cy-top-.07*h)) * smoothstep((y1-y)/(.22*h))
        falloff *= smoothstep((.26*h-abs(x-cx))/(.10*h))
        self.fields = []
        for image in images:
            alpha = np.asarray(image.getchannel("A"))
            margin = cv2.distanceTransform(np.uint8(alpha > 248), cv2.DIST_L2, 5)[top:y1, x0:x1]
            # Never sample across the transparent edge of a cheek or lock of hair.
            safe = smoothstep((margin-2) / (2*distance+1))
            self.fields.append(shift * (falloff*safe)[:, :, None])

    def layers(self, images, weight):
        if self.region is None or weight == 0 or weight == 1:
            return images
        result = []
        for image, field, amount in zip(images, self.fields, (-weight, 1-weight)):
            patch = cv2.remap(np.asarray(image), self.grid + field * amount, None, cv2.INTER_LINEAR)
            layer = image.copy()
            layer.paste(Image.fromarray(patch), self.region)
            result.append(layer)
        return result


class OutfitSweep:
    def __init__(self, before, after, note=""):
        if before.size != after.size or before.mode != "RGBA" or after.mode != "RGBA":
            raise GenerationError("两套形象需要使用画布大小一致、带透明背景的立绘。")
        self.before, self.after = before, after
        self.color, self.intensity = effect_style(note)
        alphas = [np.asarray(image.getchannel("A")) for image in (before, after)]
        start = check_figure(alphas[0] > 96, "起始立绘")
        end = check_figure(alphas[1] > 96, "目标立绘")
        self.top, self.bottom = min(start[0], end[0]), max(start[1], end[1])
        self.height = self.bottom - self.top
        if abs(start[1] - end[1]) > .035 * self.height:
            raise GenerationError("两套立绘鞋底高度相差过大，请先对齐地面。")
        self.weights = reveal_schedule(before.height, self.top, self.bottom)
        self.originals = (before, after)
        self.alignment = FaceAlignment((before, after), (start, end))
        self.coverage = (alphas[0] > 0) | (alphas[1] > 0)
        # Both silhouettes reserve their full width, including interior gaps.
        # Even where a face is fading, the light can never cross its features.
        occupied = (alphas[0] > 96) | (alphas[1] > 96)
        rows = np.flatnonzero(occupied.any(axis=1))
        left = occupied[rows].argmax(axis=1)
        right = before.width - 1 - occupied[rows, ::-1].argmax(axis=1)
        y, x = np.ogrid[:before.height, :before.width]
        edges = [np.interp(y[:, 0], rows, edge) for edge in (left, right)]
        self.edges = [gaussian_filter1d(edge, max(1, .016 * self.height)) for edge in edges]
        outside = (x < edges[0][:, None]) | (x > edges[1][:, None])
        outside &= (x >= self.edges[0][:, None] - .1*self.height) & (x <= self.edges[1][:, None] + .1*self.height)
        outside &= (y >= self.top - .04*self.height) & (y <= self.bottom)
        outside &= (x >= 2) & (x < before.width - 2) & (y >= 2)
        self.exterior = Image.fromarray(np.uint8(255 * (outside & ~self.coverage)))

    def layers(self, index):
        return self.alignment.layers(self.originals, int(self.weights[index, 0]) / 255)

    def frames(self):
        yield self.before
        for index in range(1, TRANSFORM_COUNT - 1):
            first, last = self.layers(index)
            weights = self.weights[index]
            mask = Image.fromarray(weights[:, None]).resize(first.size, Image.Resampling.NEAREST)
            figure = Image.composite(last.convert("RGBa"), first.convert("RGBa"), mask).convert("RGBA")
            # Preserve untouched colors along the antialiased outlines.
            for value, layer in ((0, first), (255, last)):
                rows = np.flatnonzero(weights == value)
                if rows.size:
                    box = (0, int(rows[0]), figure.width, int(rows[-1])+1)
                    figure.paste(layer.crop(box), box)
            if self.intensity:
                self.draw_lights(figure, index)
            yield figure
        yield self.after

    def draw_lights(self, figure, index):
        # Two fine tapered trails with a glint at their tips. Supersample only
        # the moving strip, not the whole canvas.
        t = index / (TRANSFORM_COUNT - 1)
        h = self.height
        level = self.bottom - h * t
        y0 = max(0, round(level - .09*h))
        y1 = min(figure.height, round(level + .25*h))
        size = figure.width, y1 - y0
        scale = 3
        layer = Image.new("RGBA", (scale * size[0], scale * size[1]))
        draw = ImageDraw.Draw(layer)
        opacity = self.intensity * min(1, (1 - t)*7, t*7)
        for sign, edge in zip((-1, 1), self.edges):
            def point(u):
                y = level + h * (.17*u + sign*.021*np.sin(np.pi*t))
                edge_x = edge[int(np.clip(round(y), 0, len(edge)-1))]
                x = edge_x + sign * h * (.029 + .009*np.sin(5*u + 4*t + sign))
                return x*scale, (y-y0)*scale

            for step in range(20, 0, -1):
                u = step / 20
                draw.line((point(u), point(u-.05)), fill=(*self.color, round(218*opacity*(1-u))),
                          width=max(1, round(.006*h*scale*(1-u))))
            cx, cy = point(0)
            r = h * scale * (.021 + .004*np.sin(10*t + sign))
            for factor, color in ((1, self.color), (.57, (255, 255, 248))):
                star = [(cx + x*r*factor, cy + y*r*factor) for x, y in
                        ((0, -1), (.18, -.19), (.69, 0), (.18, .19), (0, 1), (-.18, .19), (-.69, 0), (-.18, -.19))]
                draw.polygon(star, fill=(*color, round(255*opacity)))
            for u, radius in ((.42, .24), (.75, .15)):
                x, y = point(u)
                x += sign * .84*r
                d = radius*r
                draw.ellipse((x-d, y-d, x+d, y+d), fill=(*self.color, round(225*opacity)))
        layer = layer.resize(size, Image.Resampling.LANCZOS)
        layer = Image.alpha_composite(layer.filter(ImageFilter.GaussianBlur(max(1, .006*h))), layer)
        box = (0, y0, size[0], y1)
        layer.putalpha(Image.composite(layer.getchannel("A"), Image.new("L", size), self.exterior.crop(box)))
        figure.alpha_composite(layer, dest=(0, y0))


class OutfitReview:
    """Check the decoded PNGs before activating a version, never an AI contact sheet."""
    def __init__(self, sweep):
        self.sweep = sweep
        self.rows = np.nonzero(sweep.coverage)[0]
        self.samples = [np.asarray(im.convert("RGBa"))[sweep.coverage].astype(np.int32)
                        for im in (sweep.before, sweep.after)]
        self.exterior = np.asarray(sweep.exterior) > 0
        self.count = 0
        self.previous = None
        self.changes = []
        # coverage indexes are sorted by row. Measure actual decoded pixels,
        # excluding exterior light, so a faulty easing curve cannot self-certify.
        self.cuts = np.searchsorted(self.rows, sweep.top + sweep.height*np.array([.415, .84]))

    def check(self, frame):
        sweep, i = self.sweep, self.count
        if i >= TRANSFORM_COUNT or frame.size != sweep.before.size or frame.mode != "RGBA":
            raise GenerationError("变装帧数量、尺寸或透明通道异常。")
        if i in (0, TRANSFORM_COUNT-1):
            original = sweep.before if i == 0 else sweep.after
            if frame.tobytes() != original.tobytes():
                raise GenerationError("变装首末帧与对应站姿不一致。")
        # Rebuild the expected premultiplied channels numerically from
        # the two registered source layers, independently of PIL compositing.
        weight = sweep.weights[i, self.rows, None].astype(np.int32)
        layers = sweep.layers(i)
        a, b = (self.samples if layers is sweep.originals else
                [np.asarray(im.convert("RGBa"))[sweep.coverage].astype(np.int32) for im in layers])
        expected = ((255-weight)*a + weight*b + 127) // 255
        actual = np.asarray(frame.convert("RGBa"))[sweep.coverage]
        if np.any(abs(actual-expected) > 2):
            raise GenerationError(f"变装第{i+1}帧出现人物错位、衣着缺失或五官遮挡。")
        if self.previous is not None:
            delta = np.abs(actual.astype(np.int16)-self.previous)
            self.changes.append([part.mean() for part in np.split(delta, self.cuts)])
        self.previous = actual
        alpha = np.asarray(frame.getchannel("A"))
        check_figure((alpha > 96) & sweep.coverage, f"变装第{i+1}帧")
        lights = (alpha > 5) & ~sweep.coverage
        level = sweep.bottom - sweep.height * i / (TRANSFORM_COUNT - 1)
        low, high = round(level - .09*sweep.height), round(level + .25*sweep.height)
        # The two lights are sized to the figure's height, even on narrow
        # portraits. Allow for the minimum one-pixel blur on small canvases.
        if (np.any(lights & ~self.exterior) or lights.sum() > .014*sweep.height**2 + 80
                or lights[:max(0, low)].any() or lights[high:].any()
                or (not sweep.intensity and lights.any())):
            raise GenerationError(f"变装第{i+1}帧出现多余图层或光效越界。")
        self.count += 1

    def result(self):
        if self.count != TRANSFORM_COUNT:
            raise GenerationError("变装帧不完整，已保留原版本。")
        for name, steps in zip(("头部", "衣着", "鞋子"), np.asarray(self.changes).T):
            # Ignore subpixel rounding when the two regions are nearly identical.
            peak = steps.argmax()
            if steps[peak] > max(1.0, .20*steps.sum()):
                raise GenerationError(f"变装第{peak+1}至{peak+2}帧{name}变化过快，已保留原版本。")
        return {"model": "local-pixel-check", "passed": True, "frames_checked": self.count,
                "aligned_eyes": self.sweep.alignment.region is not None}
