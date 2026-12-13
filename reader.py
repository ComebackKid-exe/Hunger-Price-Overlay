"""Reads HUNGER item tooltips from a screenshot with OCR.

A tooltip looks like:
    MEDICINE  •  UNCOMMON        <- category / rarity line (the anchor we look for)
    Basic Ampoule  [×2]          <- item name, optional stack count
    A sealed ampoule of ...      <- description
"""
import re
from dataclasses import dataclass

import numpy as np

RARITIES = ["uncommon", "legendary", "artifact", "common", "rare", "epic"]  # longest-match first
QTY_RE = re.compile(r"^[x×X*✕]\s*(\d+)$")


@dataclass
class Box:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    conf: float

    @property
    def h(self):
        return self.y1 - self.y0

    @property
    def yc(self):
        return (self.y0 + self.y1) / 2


@dataclass
class Tooltip:
    name: str
    category: str | None
    rarity: str | None
    quantity: int
    left: float      # screen coords of the tooltip text block
    top: float
    bottom: float
    name_bottom: float = 0.0
    line_h: float = 0.0


class TooltipReader:
    def __init__(self):
        from rapidocr_onnxruntime import RapidOCR
        self.ocr = RapidOCR()

    def boxes(self, image, offset=(0, 0), scale=1.0):
        """OCR an RGB numpy image. Coordinates are mapped back to screen space."""
        result, _ = self.ocr(image)
        out = []
        ox, oy = offset
        for pts, text, conf in result or []:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            out.append(Box(ox + min(xs) / scale, oy + min(ys) / scale,
                           ox + max(xs) / scale, oy + max(ys) / scale,
                           text.strip(), float(conf)))
        return out

    def read(self, image, offset=(0, 0), scale=1.0, cursor=None, batch=6):
        """Find text boxes, then recognise them nearest-to-cursor first and stop as soon
        as a tooltip parses. Usually needs one or two small batches instead of every box."""
        try:
            det, rec = self.ocr.text_detector, self.ocr.text_recognizer
            dt_boxes, _ = det(image)
        except AttributeError:            # different RapidOCR version: full pass
            return parse_tooltip(self.boxes(image, offset, scale), cursor)
        if dt_boxes is None or len(dt_boxes) == 0:
            return None
        dt_boxes = list(self.ocr.sorted_boxes(dt_boxes))
        ox, oy = offset
        geo = []
        for pts in dt_boxes:
            xs, ys = pts[:, 0], pts[:, 1]
            geo.append((ox + xs.min() / scale, oy + ys.min() / scale,
                        ox + xs.max() / scale, oy + ys.max() / scale))
        if cursor is not None:
            cx, cy = cursor
            # tooltip text sits beside the cursor, roughly level with it: weight y more
            order = sorted(range(len(geo)), key=lambda i: abs((geo[i][0] + geo[i][2]) / 2 - cx)
                           + 2.5 * abs((geo[i][1] + geo[i][3]) / 2 - cy))
        else:
            order = list(range(len(geo)))

        done = []
        self._last = dict(image=image, dt_boxes=dt_boxes, geo=geo, offset=offset, scale=scale,
                          read=set())
        for start in range(0, len(order), batch):
            idx = order[start:start + batch]
            crops = self.ocr.get_crop_img_list(image, [dt_boxes[i] for i in idx])
            results, _ = rec(crops)
            for i, (text, conf) in zip(idx, results):
                if float(conf) >= 0.5:
                    done.append(Box(*geo[i], text.strip(), float(conf)))
                    self._last.setdefault("texts", {})[i] = text.strip()
            tip = parse_tooltip(done, cursor)
            if tip:
                read = set(order[:start + batch])
                pending = [g for i, g in enumerate(geo) if i not in read
                           and g[3] > tip.top and g[1] < tip.name_bottom
                           and tip.left - tip.line_h * 2 < g[0] < tip.left + tip.line_h * 40]
                if not pending:
                    self._last["read"] = read
                    self._finish(tip)
                    return tip
        tip = parse_tooltip(done, cursor)
        if tip:
            self._last["read"] = set(order)
            self._finish(tip)
        return tip

    def _finish(self, tip):
        L = self._last
        tip.bottom = panel_bottom(L["image"], tip, L["offset"], L["scale"]) \
            or block_bottom(L["geo"], tip)

    def details(self, tip):
        """Read the rest of the tooltip (description, effects, stats) as text lines.
        Call right after read() returned tip."""
        L = getattr(self, "_last", None)
        if not L:
            return []
        h = tip.line_h
        inside = [i for i, g in enumerate(L["geo"])
                  if g[1] > tip.name_bottom - 2 and g[3] < tip.bottom + 2
                  and tip.left - h * 2 < g[0] < tip.left + h * 40]
        todo = [i for i in inside if i not in L["read"]]
        texts = {}
        if todo:
            crops = self.ocr.get_crop_img_list(L["image"], [L["dt_boxes"][i] for i in todo])
            results, _ = self.ocr.text_recognizer(crops)
            for i, (text, conf) in zip(todo, results):
                if float(conf) >= 0.5:
                    texts[i] = text.strip()
        for i in inside:
            texts.setdefault(i, L.get("texts", {}).get(i, ""))
        boxes = sorted((L["geo"][i], texts[i]) for i in inside if texts.get(i))
        lines = []          # group boxes into lines by vertical centre
        for g, t in sorted(boxes, key=lambda b: ((b[0][1] + b[0][3]) / 2, b[0][0])):
            yc = (g[1] + g[3]) / 2
            if lines and abs(lines[-1][0] - yc) < h * 0.7:
                lines[-1][1].append((g[0], t))
            else:
                lines.append([yc, [(g[0], t)]])
        out = []
        for _, parts in lines:
            text = " ".join(t for _, t in sorted(parts))
            text = re.sub(r"\s+[.·•]\s+", " · ", text).strip()
            text = fix_spacing(text)
            if not text or QTY_RE.match(text.replace(" ", "")):
                continue
            # a wrapped description continues in lower case: join it to the line above
            if out and text[0].islower() and not out[-1].endswith((".", "!", "?")):
                out[-1] += " " + text
            else:
                out.append(text)
        return out


def _rarity_of(text):
    """The rarity word is printed in capitals at the end of the header line."""
    letters = re.sub(r"[^A-Za-z]", "", text)
    for r in RARITIES:
        if letters.endswith(r.upper()):
            prefix = letters[: -len(r)]
            # "MEDICINEUNCOMMON" in one box -> inline category; 1-2 stray chars are OCR noise
            return r, (prefix.title() if len(prefix) > 2 and prefix.isupper() else "")
    return None, None


def parse_tooltip(boxes, cursor=None):
    anchors = []
    for b in boxes:
        rarity, cat_inline = _rarity_of(b.text)
        if rarity:
            anchors.append((b, rarity, cat_inline))
    if not anchors:
        return None
    if cursor is not None:
        cx, cy = cursor
        anchors.sort(key=lambda a: (a[0].x0 - cx) ** 2 + (a[0].yc - cy) ** 2)

    for anchor, rarity, cat_inline in anchors:
        h = max(anchor.h, 8)
        # Category: box on the same line, to the left of the rarity word.
        same_line = [b for b in boxes if b is not anchor and abs(b.yc - anchor.yc) < h * 0.6
                     and b.x1 <= anchor.x0 + h and anchor.x0 - b.x1 < h * 6]
        category, left = cat_inline or None, anchor.x0
        if same_line:
            cat_box = max(same_line, key=lambda b: b.x1)
            category = re.sub(r"[^A-Za-z ]", "", cat_box.text).strip() or category
            left = cat_box.x0

        # Name: the first line below the anchor that starts near the same left edge.
        below = [b for b in boxes if b.y0 > anchor.y1 - h * 0.2 and b.y0 < anchor.y1 + h * 4
                 and b.x0 > left - h * 1.5 and b.x0 < left + h * 25]
        if not below:
            continue
        first = min(below, key=lambda b: b.y0)
        name_line = sorted([b for b in below if abs(b.yc - first.yc) < first.h * 0.6],
                           key=lambda b: b.x0)
        if abs(name_line[0].x0 - left) > h * 2.5:
            continue

        words, quantity = [], 1
        for b in name_line:
            m = QTY_RE.match(b.text.replace(" ", ""))
            if m:
                quantity = int(m.group(1))
            else:
                # A count can also be glued to the name: "Crude Ammunition ×29"
                m2 = re.search(r"\s+[×x*✕]\s*(\d+)$|\s*[×*✕]\s*(\d+)$", b.text)
                if m2:
                    quantity = int(m2.group(1) or m2.group(2))
                    words.append(b.text[:m2.start()])
                else:
                    words.append(b.text)
        name = " ".join(words).strip()
        if not name:
            continue

        block = [b for b in boxes if b.y0 >= anchor.y0 - 2 and b.x0 >= left - h
                 and b.y0 < anchor.y1 + h * 14 and b.x0 < left + h * 40]
        return Tooltip(name=name, category=category, rarity=rarity, quantity=quantity,
                       left=left, top=anchor.y0, bottom=max(b.y1 for b in block),
                       name_bottom=max(b.y1 for b in name_line), line_h=h)
    return None


_WORDS = None


def _word_costs():
    """Word list ranked by frequency (from the MIT-licensed wordninja project),
    turned into Zipf costs for splitting run-together words."""
    global _WORDS
    if _WORDS is None:
        import gzip
        import math
        import os
        import sys
        here = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
                else os.path.dirname(os.path.abspath(__file__)))
        try:
            with gzip.open(os.path.join(here, "data", "words.txt.gz"), "rt", encoding="utf-8") as f:
                words = f.read().split()
            logn = math.log(len(words))
            _WORDS = ({w: math.log((i + 1) * logn) for i, w in enumerate(words)},
                      max(len(w) for w in words))
        except Exception:
            _WORDS = ({}, 0)
    return _WORDS


def _split_word(word):
    costs, maxlen = _word_costs()
    if not costs:
        return [word]
    low = word.lower()
    best = [(0.0, 0)]
    for i in range(1, len(low) + 1):
        cands = [(best[i - k][0] + costs.get(low[i - k:i], 9e9), k)
                 for k in range(1, min(i, maxlen) + 1)]
        best.append(min(cands))
    out, i = [], len(low)
    while i > 0:
        k = best[i][1]
        out.append(word[i - k:i])
        i -= k
    return out[::-1]


def fix_spacing(text):
    """OCR sometimes drops spaces: 'Usefulforbasic locks' -> 'Useful for basic locks'."""
    def split(m):
        word = m.group(0)
        parts = _split_word(word)
        if len(parts) > 1 and all(len(p) > 1 or p.lower() == "a" for p in parts):
            return " ".join(parts)
        return word
    return re.sub(r"[A-Za-z]{10,}", split, text)


def panel_bottom(image, tip, offset, scale):
    """Bottom edge of the tooltip panel, from pixels. The panel is a flat near-black
    rectangle; the first rows below it are clearly brighter. Returns screen y or None."""
    ox, oy = offset
    h = tip.line_h * scale
    x0 = int((tip.left - ox) * scale)
    x1 = min(image.shape[1], int(x0 + h * 22))
    y = int((tip.name_bottom - oy) * scale + h)
    if x0 < 0 or x1 - x0 < 10 or y >= image.shape[0]:
        return None
    gray = image[:, x0:x1].mean(axis=2)
    med = np.percentile(gray, 15, axis=1)   # text never fills 85% of a row
    ref = med[y:y + max(2, int(h))].min()
    limit = ref + 8
    run = 0
    for yy in range(y, gray.shape[0]):
        run = run + 1 if med[yy] > limit else 0
        if run >= 3:
            return oy + (yy - 2) / scale
    return None


def block_bottom(geo, tip):
    """Lowest text line of the tooltip, from detected box positions (read or not).
    Tooltip lines start at or right of the name's left edge; inventory text does not."""
    h = tip.line_h
    rows = sorted((g for g in geo if g[1] >= tip.top - 2 and tip.left - h < g[0] < tip.left + h * 40),
                  key=lambda g: g[1])
    bottom = tip.name_bottom
    for g in rows:
        if g[1] > bottom + h * 5.5:
            break
        bottom = max(bottom, g[3])
    return bottom


def crop_around(width, height, cx, cy, cfg):
    """Screen region to OCR around the cursor, sized relative to screen height."""
    side = int(height * cfg.get("region_side", 0.55))
    up = int(height * cfg.get("region_up", 0.30))
    down = int(height * cfg.get("region_down", 0.22))
    x0, y0 = max(0, cx - side), max(0, cy - up)
    x1, y1 = min(width, cx + side), min(height, cy + down)
    return x0, y0, x1, y1


def downscale(img, scale):
    if scale >= 0.999:
        return img
    from PIL import Image
    pil = Image.fromarray(img)
    pil = pil.resize((max(1, int(pil.width * scale)), max(1, int(pil.height * scale))),
                     Image.BILINEAR)
    return np.asarray(pil)
