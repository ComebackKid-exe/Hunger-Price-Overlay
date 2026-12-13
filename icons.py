"""Recognises item icons in inventory slots by comparing them with MetaForge's item icons.

Only an icon's visible (non-transparent) pixels are compared, so the slot's rarity
background doesn't matter, and the slot's corner badges (rarity dot, category badge,
stack count) are left out. Items that share an identical picture (all recipes, for
example) are grouped: the icon alone can't tell them apart.
"""
import hashlib
import os

import numpy as np
from PIL import Image, ImageFilter

N = 40                       # comparison size in pixels
SHIFTS = (-2, -1, 0, 1, 2)   # position tolerance, in comparison pixels
SCALES = (0.8, 0.87, 0.94, 1.0, 1.06)   # size tolerance (some items are drawn smaller in game)
COARSE_SCALES = (0.8, 0.9, 1.0)
SHORTLIST = 20               # icons that get the fine (shifted/scaled) comparison
BLUR = 0.7                   # slight blur so thin details don't hinge on 1-pixel offsets


def _corner_mask(n=N):
    m = np.ones((n, n), bool)
    c = int(n * 0.24)
    m[:c, :c] = False                                    # rarity dot (top-left)
    m[:c, n - c:] = False                                # category badge (top-right)
    m[n - int(n * 0.30):, n - int(n * 0.42):] = False    # stack count (bottom-right)
    return m


CORNERS = _corner_mask()


def _blur(im):
    return im.filter(ImageFilter.GaussianBlur(BLUR)) if BLUR else im


def _variant(rgba, scale=1.0, dx=0, dy=0):
    size = max(8, int(round(N * scale)))
    im = rgba.resize((size, size), Image.BILINEAR)
    canvas = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    canvas.paste(im, ((N - size) // 2 + dx, (N - size) // 2 + dy))
    rgb = np.asarray(_blur(canvas.convert("RGB")), dtype=np.float32)
    return rgb.reshape(-1, 3), (_foreground(canvas) & CORNERS).reshape(-1)


def _render(rgba, scale):
    """Icon at the given scale, centred: (blurred rgb N x N x 3, foreground mask N x N)."""
    size = max(8, int(round(N * scale)))
    canvas = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    canvas.paste(rgba.resize((size, size), Image.BILINEAR), ((N - size) // 2, (N - size) // 2))
    return np.asarray(_blur(canvas.convert("RGB")), dtype=np.float32), _foreground(canvas)


def _shift(a, dx, dy):
    out = np.zeros_like(a)
    h, w = a.shape[:2]
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = a[ys, xs]
    return out


def _foreground(canvas):
    """Pixels that belong to the item. Most icons are transparent around the item, but
    some come with a dark textured background baked in; comparing that background with
    the game's slot is just noise, so those pixels are left out."""
    a = np.asarray(canvas, dtype=np.float32)
    m = a[:, :, 3] > 160
    if m.mean() > 0.6:      # (almost) opaque square: the background is part of the image
        g = a[:, :, :3]
        border = np.concatenate([g[:3].reshape(-1, 3), g[-3:].reshape(-1, 3),
                                 g[:, :3].reshape(-1, 3), g[:, -3:].reshape(-1, 3)])
        d = np.sqrt(((g - np.median(border, 0)) ** 2).sum(2))
        m = m & (d > max(18, np.percentile(d, 40)))
        m = np.asarray(Image.fromarray((m * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(3))) > 0
    return m


class _Feats:
    """Mask-centred features for a stack of variants, for fast correlation."""

    def __init__(self, rgbs, masks):
        self.M = np.stack(masks).astype(np.float32)          # V x P
        self.Mn = np.maximum(self.M.sum(1), 1)
        F = np.stack(rgbs)                                   # V x P x 3
        mean = (F * self.M[:, :, None]).sum(1) / self.Mn[:, None]
        self.Fc = (F - mean[:, None, :]) * self.M[:, :, None]
        self.Fnorm = np.sqrt((self.Fc ** 2).sum((1, 2))) + 1e-6

    def score(self, s):
        """s: P x 3 float slot pixels -> correlation per variant (-1..1)."""
        smean = (self.M @ s) / self.Mn[:, None]
        dot = np.einsum("vpc,pc->v", self.Fc, s)
        svar = (self.M @ (s ** 2) - self.Mn[:, None] * smean ** 2).sum(1)
        return dot / (self.Fnorm * np.sqrt(np.maximum(svar, 1e-6)))


class IconLibrary:
    def __init__(self, icon_dir, items):
        """items: list of item dicts with an 'icon' key ('items/basic-ampoule.webp')."""
        self.groups = []          # group -> list of item dicts sharing one picture
        self._rgba = []           # group -> representative RGBA image
        self._fine = {}           # group -> _Feats with all variants (built on demand)
        by_hash = {}
        base_rgb, base_mask = [], []
        for item in items:
            icon = item.get("icon")
            if not icon:
                continue
            path = os.path.join(icon_dir, os.path.basename(icon))
            if not os.path.exists(path):
                continue
            try:
                rgba = Image.open(path).convert("RGBA")
            except Exception:
                continue
            rgb, mask = _variant(rgba)
            if mask.sum() < 30:
                continue
            coarse = [_variant(rgba, sc) for sc in COARSE_SCALES]
            key = hashlib.md5((np.round(rgb[mask] / 8)).astype(np.uint8).tobytes()
                              + mask.tobytes()).hexdigest()
            if key in by_hash:
                self.groups[by_hash[key]].append(item)
                continue
            by_hash[key] = len(self.groups)
            self.groups.append([item])
            self._rgba.append(rgba)
            for crgb, cmask in coarse:
                base_rgb.append(crgb)
                base_mask.append(cmask)
        self.count = len(self.groups)
        self.items = sum(len(g) for g in self.groups)
        self._base = _Feats(base_rgb, base_mask) if base_rgb else None

    def _fine_feats(self, g):
        if g not in self._fine:
            rgbs, masks = [], []
            for sc in SCALES:
                base_rgb, base_fg = _render(self._rgba[g], sc)
                for dx in SHIFTS:
                    for dy in SHIFTS:
                        rgb = _shift(base_rgb, dx, dy)
                        m = _shift(base_fg, dx, dy) & CORNERS
                        if m.sum() >= 30:
                            rgbs.append(rgb.reshape(-1, 3))
                            masks.append(m.reshape(-1))
            self._fine[g] = _Feats(rgbs, masks)
        return self._fine[g]

    def match(self, slot_rgb, top=3, rarity=None):
        """slot_rgb: HxWx3 uint8 crop of one slot (inside its border). rarity, if known,
        limits the candidates to items of that rarity.
        Returns [(group_index, score)] best first; score is a correlation, -1..1."""
        if not self._base:
            return []
        s = np.asarray(_blur(Image.fromarray(slot_rgb).resize((N, N), Image.BILINEAR)),
                       dtype=np.float32).reshape(-1, 3)
        k = len(COARSE_SCALES)
        coarse = self._base.score(s).reshape(-1, k).max(axis=1)     # best scale per group
        if rarity:
            allowed = np.array([any(it["rarity"] == rarity for it in grp) for grp in self.groups])
            if allowed.any():
                coarse = np.where(allowed, coarse, -9)
        short = [g for g in np.argsort(-coarse)[:SHORTLIST] if coarse[g] > -9]
        scored = [(int(g), float(self._fine_feats(int(g)).score(s).max())) for g in short]
        scored.sort(key=lambda gs: -gs[1])
        return scored[:top]


def slot_is_empty(slot_rgb):
    """Empty slots are a flat dark square; filled ones have an icon with detail."""
    g = slot_rgb.mean(axis=2)
    h, w = g.shape
    inner = g[int(h * 0.18):int(h * 0.82), int(w * 0.18):int(w * 0.82)]
    return inner.std() < 9 and inner.mean() < 40


# The game's rarity colours (as used on MetaForge's item cards).
def is_highlighted(slot_rgb):
    """The hovered (or last hovered) slot gets a bright frame."""
    f = slot_rgb.astype(np.float32)
    n = f.shape[0]
    a, b = int(n * 0.3), int(n * 0.7)
    band = np.concatenate([f[0:3, a:b].reshape(-1, 3), f[-3:, a:b].reshape(-1, 3),
                           f[a:b, 0:3].reshape(-1, 3), f[a:b, -3:].reshape(-1, 3)])
    return (band.max(1) + band.min(1)).mean() / 2 / 255 > 0.42


def rarity_from_frame(slot_rgb):
    """Coloured slot frame: green uncommon, blue rare, purple epic, orange legendary,
    red artifact; common slots have a grey frame. Returns None if unclear."""
    import colorsys
    f = slot_rgb.astype(np.float32)
    n = f.shape[0]
    a, b = int(n * 0.3), int(n * 0.7)
    band = np.concatenate([f[0:3, a:b].reshape(-1, 3), f[-3:, a:b].reshape(-1, 3),
                           f[a:b, 0:3].reshape(-1, 3), f[a:b, -3:].reshape(-1, 3)])
    r, g, b2 = band.mean(0) / 255
    hue, light, sat = colorsys.rgb_to_hls(r, g, b2)
    if light > 0.42:
        return None              # hover/selection highlight: the frame colour isn't rarity
    if sat < 0.18:
        return "common"
    if light < 0.1:
        return None

    def hue_dist(rgb):
        h2 = colorsys.rgb_to_hls(*(c / 255 for c in rgb))[0]
        d = abs(hue - h2)
        return min(d, 1 - d)
    best = min(RARITY_RGB, key=lambda k: hue_dist(RARITY_RGB[k]))
    return best if hue_dist(RARITY_RGB[best]) < 0.08 else None


RARITY_RGB = {"uncommon": (124, 255, 144), "rare": (77, 199, 255), "epic": (222, 116, 255),
              "legendary": (255, 186, 108), "artifact": (255, 77, 103)}


def rarity_from_dot(slot_rgb):
    """The coloured dot in a slot's top-left corner shows rarity; common items have none."""
    import colorsys
    h, w = slot_rgb.shape[:2]
    patch = slot_rgb[int(h * 0.06):int(h * 0.22), int(w * 0.06):int(w * 0.22)].reshape(-1, 3).astype(float)
    bright = patch[patch.sum(1) >= patch.sum(1).max() * 0.8]
    r, g, b = bright.mean(0) / 255
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    if max(r, g, b) < 0.35 or sat < 0.25:
        return "common"

    def hue_dist(rgb):
        h2 = colorsys.rgb_to_hls(*(c / 255 for c in rgb))[0]
        d = abs(hue - h2)
        return min(d, 1 - d)
    return min(RARITY_RGB, key=lambda k: hue_dist(RARITY_RGB[k]))
