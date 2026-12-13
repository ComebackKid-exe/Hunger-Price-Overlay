"""Totals up the ITEMS grid of the HUNGER inventory screen.

1. OCR finds the "ITEMS  3/21" header; the grid sits at a fixed offset below it.
2. Each filled slot's icon is matched against MetaForge's item icons (icons.py).
3. The stack count in the slot's corner is read with OCR.
4. Values come from the same price list as the overlay.

What you hover is remembered per slot, which settles items whose icons are identical
(recipes, for example) and gives an exact stack count.
"""
import hashlib
import re
import time
import unicodedata

import numpy as np
from PIL import Image, ImageOps

from icons import is_highlighted, rarity_from_dot, rarity_from_frame, slot_is_empty

REF_H = 1440.0   # layout below was measured on a 2560x1440 screen


class Inventory:
    def __init__(self, reader, book, cfg):
        self.reader, self.book, self.cfg = reader, book, cfg
        self.lib = None
        self.hover = {}          # slot index -> dict(name, qty, item_sig, count_sig)
        self.slot_sig = {}       # slot index -> (item_sig, count_sig) at the last scan
        self._base = None        # per-slot results of the last scan, before hovers apply
        self.cache = {}          # (slot index, image signature) -> slot result
        self.rects = []          # last grid: screen rects of each slot
        self.last = None         # last scan result

    # ------------------------------------------------------------ layout
    def find_header(self, img):
        """Finds 'ITEMS' and its 'n/cap' count near the top-left. Returns
        (items_box, filled, capacity) in image coordinates, or None."""
        # A small area first: in a big busy area the OCR shrinks the image and can miss
        # the header. Then a wider one in case the layout differs.
        H, W = img.shape[:2]
        for ya, yb, xb in ((0.08, 0.17, 0.20), (0.04, 0.32, 0.35)):
            found = self._header_in(img, int(H * ya), int(H * yb), int(W * xb))
            if found:
                return found
        return None

    def _header_in(self, img, y0, y1, x1):
        region = np.ascontiguousarray(img[y0:y1, :x1])
        result, _ = self.reader.ocr(region)
        boxes = []
        for pts, text, conf in result or []:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            boxes.append((min(xs), min(ys) + y0, max(xs), max(ys) + y0, text.strip()))
        for b in sorted(boxes, key=lambda b: (b[1], b[0])):
            if re.sub(r"[^A-Z]", "", b[4].upper()) != "ITEMS":
                continue
            h = b[3] - b[1]
            for c in boxes:
                m = re.search(r"(\d+)\s*/\s*(\d+)", c[4])
                if m and c[0] > b[2] and abs((c[1] + c[3]) / 2 - (b[1] + b[3]) / 2) < h and c[0] - b[2] < h * 8:
                    return b, int(m.group(1)), int(m.group(2))
            if re.search(r"(\d+)\s*/\s*(\d+)", b[4]):
                m = re.search(r"(\d+)\s*/\s*(\d+)", b[4])
                return b, int(m.group(1)), int(m.group(2))
        return None

    def grid(self, header_box, capacity, H):
        s = H / REF_H
        cfg = self.cfg
        dx, dy = cfg.get("inventory_grid_offset", [-38, 34])
        step = cfg.get("inventory_slot_step", 112) * s
        size = cfg.get("inventory_slot_size", 105) * s
        cols = cfg.get("inventory_columns", 12)
        x0 = header_box[0] + dx * s
        y0 = header_box[3] + dy * s
        rects = []
        for i in range(min(capacity, 120)):
            r, c = divmod(i, cols)
            x, y = x0 + c * step, y0 + r * step
            rects.append((int(round(x)), int(round(y)), int(round(x + size)), int(round(y + size))))
        return rects

    # ------------------------------------------------------------ hover memory
    def note_hover(self, cursor, item_name, quantity):
        """Remember what the tooltip said about the slot under the cursor, and return an
        updated inventory result right away (or None if the cursor isn't on the grid)."""
        for i, (x0, y0, x1, y1) in enumerate(self.rects):
            if x0 <= cursor[0] < x1 and y0 <= cursor[1] < y1:
                # tie it to how the slot looked at the last scan, so it's dropped when
                # the slot holds something else (or just the count, when that changes)
                item_sig, count_sig = self.slot_sig.get(i, (None, None))
                prev = self.hover.get(i)
                if prev and prev["name"] == item_name and prev["qty"] == max(1, int(quantity or 1)):
                    return None                      # nothing new: no need to redraw
                self.hover[i] = dict(name=item_name, qty=max(1, int(quantity or 1)),
                                     item_sig=item_sig, count_sig=count_sig)
                if self._base is not None:
                    return self._finish()
                return None
        return None

    # ------------------------------------------------------------ scanning
    def scan(self, img, offset=(0, 0)):
        """img: full-monitor RGB screenshot; offset: its top-left on the virtual desktop."""
        if not self.lib:
            return None
        found = self.find_header(img)
        if not found:
            return None
        header, filled, capacity = found
        H = img.shape[0]
        rects = self.grid(header, capacity, H)
        rects = snap_grid(img, rects, H)
        ox, oy = offset
        self.rects = [(x0 + ox, y0 + oy, x1 + ox, y1 + oy) for x0, y0, x1, y1 in rects]
        inset = max(2, int(3 * H / REF_H))

        slots, need_count = [], []
        for i, (x0, y0, x1, y1) in enumerate(rects):
            if y1 > img.shape[0] or x1 > img.shape[1] or x0 < 0 or y0 < 0:
                continue
            full = img[y0:y1, x0:x1]
            inner = full[inset:-inset, inset:-inset]
            if slot_is_empty(inner):
                self.hover.pop(i, None)
                self.slot_sig.pop(i, None)
                continue
            sig = hashlib.md5(np.asarray(Image.fromarray(full).resize((16, 16)).convert("L"))
                              .__floordiv__(12).tobytes()).hexdigest()
            lit = is_highlighted(full)
            item_sig = _item_sig(full)
            count_sig = None if lit else _count_sig(full)   # the highlight brightens the corner
            hov = self.hover.get(i)
            if hov:
                if hov["item_sig"] is None:
                    hov["item_sig"] = item_sig
                elif not _same_item(hov["item_sig"], item_sig) and \
                        hov["name"] not in self._candidates(inner):
                    self.hover.pop(i)                 # a different item is in this slot now
                    hov = None
                if hov is not None:
                    if hov["count_sig"] is None:
                        hov["count_sig"] = count_sig
                    elif count_sig is not None and hov["count_sig"] != count_sig:
                        hov["qty"] = None             # same item, but the count changed
                        hov["count_sig"] = count_sig
            self.slot_sig[i] = (item_sig, count_sig)
            cached = self.cache.get((i, sig))
            if cached is None:
                cached = self._identify(i, inner, full)
                cached["count_imgs"] = (_count_crop(full, 0.50, 0.70), _count_crop(full, 0.40, 0.64))
                cached["ink"] = _count_ink(full)
                need_count.append(cached)
                self.cache[(i, sig)] = cached
            slots.append((i, cached))
        if len(self.cache) > 600:
            self.cache.clear()

        # read stack counts for slots we haven't seen in this state before
        if need_count:
            imgs = [im for c in need_count for im in c["count_imgs"]]
            results, _ = self.reader.ocr.text_recognizer(imgs)
            for k, c in enumerate(need_count):
                tight, wide = results[2 * k][0], results[2 * k + 1][0]
                q = parse_count(tight, None)
                if q is None:
                    q = parse_count(wide, None)
                # nothing readable, but more ink than a lone "1" leaves: don't guess
                c["qty_unsure"] = q is None and c["ink"] > 38
                c["qty"] = q or 1
        # More filled slots than the header's count means something (like a tooltip)
        # covered part of the grid: keep only the most convincing ones.
        if len(slots) > filled:
            slots.sort(key=lambda ic: -ic[1]["score"])
            slots = sorted(slots[:filled], key=lambda ic: ic[0])
        self._base = dict(slots=slots, filled=filled, capacity=capacity)
        return self._finish()

    def _finish(self):
        """Applies what hovering told us to the last scan's slots and totals them."""
        base = self._base
        slots = [dict(c, index=i) for i, c in base["slots"]]
        total, unsure = 0, 0
        for sl in slots:
            hov = self.hover.get(sl["index"])
            if hov:
                # the tooltip is the ground truth for what's in this slot
                item = next((it for it in sl["items"] if it["name"] == hov["name"]), None) \
                    or self.book.find(hov["name"])[0]
                if item:
                    sl["name"] = item["name"]
                    sl["items"], sl["names"], sl["rarity"] = [item], [item["name"]], item["rarity"]
                    sl["status"] = "ok"
                    sl["each"] = self.book.quote(item)["average"]
                    if hov["qty"]:
                        sl["qty"], sl["qty_unsure"] = hov["qty"], False
                    sl["hovered"] = True
            sl.setdefault("qty", 1)
            stack = max((it.get("stack") or 1) for it in sl["items"]) if sl["items"] else 1
            if sl["items"] and stack <= 1:
                # Doesn't stack (bags, armour, weapons...): the number in the corner is the
                # bag's capacity, ammo or durability, never a count.
                sl["qty"], sl["qty_unsure"] = 1, False
            if sl.get("qty_unsure") and sl["status"] == "ok":
                sl["status"] = "count?"
            if sl["qty"] > max(stack * 5, 999):
                sl["status"] = "unsure"      # an unlikely count: probably misread
                sl["qty"] = 1
            if sl["each"] is not None:
                sl["total"] = sl["each"] * sl["qty"]
                total += sl["total"]
            else:
                sl["total"] = None
            if sl["status"] != "ok":
                unsure += 1
        self.last = dict(filled=base["filled"], capacity=base["capacity"], slots=slots, total=total,
                         unsure=unsure, seen=len(slots), time=time.time())
        return self.last

    def _candidates(self, inner):
        """Names of the items whose pictures best match a slot (no rarity filter, so a
        highlighted slot still matches)."""
        names = set()
        for g, sc in self.lib.match(inner, top=4):
            if sc > 0.6:
                names.update(it["name"] for it in self.lib.groups[g])
        return names

    def _identify(self, index, inner, full):
        # the slot's coloured frame is the most reliable rarity sign; the corner dot is
        # a fallback (the item picture can hide it)
        rarity = rarity_from_frame(full) or rarity_from_dot(full)
        matches = self.lib.match(inner, top=4, rarity=rarity)
        if not matches:
            return dict(status="unknown", name=None, names=[], items=[], each=None, score=0, rarity=rarity)
        best_g, best_s = matches[0]
        group = self.lib.groups[best_g]
        same_rarity = [it for it in group if it["rarity"] == rarity] or group
        values = {self.book.quote(it)["average"] for it in same_rarity}
        status = "ok"
        if best_s < self.cfg.get("inventory_min_score", 0.70):
            status = "unsure"
        # a different-priced item of the same rarity scoring almost as well: not sure
        for g, sc in matches:
            if g != best_g and best_s - sc < 0.03 and any(
                    it["rarity"] == rarity for it in self.lib.groups[g]):
                status = "unsure"
        if len(values) > 1:
            status = "ambiguous"     # identical pictures, different prices (e.g. recipes)
        item = same_rarity[0]
        each = self.book.quote(item)["average"] if len(values) == 1 else None
        return dict(status=status, name=item["name"] if len(same_rarity) == 1 or len(values) == 1
                    else f"{_common_prefix([it['name'] for it in same_rarity])}…",
                    names=[it["name"] for it in same_rarity], items=same_rarity,
                    each=each, score=round(best_s, 3), rarity=rarity)


def snap_grid(img, rects, H, search=None):
    """Nudges the whole grid so slot borders line up with the strongest edges in the
    screenshot. Fixes small differences in where OCR puts the header's box."""
    search = search or max(4, int(12 * H / REF_H))
    g = img.astype(np.float32).mean(axis=2)
    gx = np.abs(np.diff(g, axis=1))
    gy = np.abs(np.diff(g, axis=0))
    use = rects[:min(len(rects), 12)]
    best, best_off = -1.0, (0, 0)
    for dy in range(-search, search + 1):
        for dx in range(-search, search + 1):
            score = 0.0
            for x0, y0, x1, y1 in use:
                X0, Y0, X1, Y1 = x0 + dx, y0 + dy, x1 + dx, y1 + dy
                if X0 < 1 or Y0 < 1 or X1 >= gx.shape[1] or Y1 >= gy.shape[0]:
                    continue
                score += gx[Y0:Y1, X0 - 1].sum() + gx[Y0:Y1, X1 - 1].sum()
                score += gy[Y0 - 1, X0:X1].sum() + gy[Y1 - 1, X0:X1].sum()
            if score > best:
                best, best_off = score, (dx, dy)
    dx, dy = best_off
    return [(x0 + dx, y0 + dy, x1 + dx, y1 + dy) for x0, y0, x1, y1 in rects]


def _item_sig(full):
    """Small greyscale thumbnail of the slot's middle: the item picture without the
    corner badges (quest "!", favourite star) and
    without the stack count. The hover highlight tints the slot, so this is compared
    loosely and backed up by the picture match."""
    h, w = full.shape[:2]
    mid = full[int(h * 0.24):int(h * 0.68), int(w * 0.12):int(w * 0.88)]
    return np.asarray(Image.fromarray(mid).convert("L").resize((12, 8)), dtype=np.int16)


def _same_item(a, b):
    return np.abs(a - b).mean() < 14


def _count_sig(full):
    h, w = full.shape[:2]
    c = full[int(h * 0.70):h - 3, int(w * 0.5):w - 3].max(axis=2) > 150
    return hashlib.md5(np.asarray(Image.fromarray(c.astype(np.uint8) * 255).resize((12, 8)))
                       .__floordiv__(128).tobytes()).hexdigest()


def _count_ink(full):
    h, w = full.shape[:2]
    return int((full[int(h * 0.70):h - 3, int(w * 0.5):w - 3].max(axis=2) > 150).sum()
               * (105.0 / h) ** 2)


def _count_crop(full, left=0.50, top=0.70):
    """Bottom-right corner of a slot, as dark text on white, enlarged for OCR."""
    h, w = full.shape[:2]
    c = full[int(h * top):h - 3, int(w * left):w - 3].astype(np.int16)
    ink = c.max(axis=2) > 150
    im = Image.fromarray(np.where(ink, 0, 255).astype(np.uint8))
    im = im.resize((im.width * 3, im.height * 3), Image.LANCZOS)
    return np.asarray(ImageOps.expand(im, border=20, fill=255).convert("RGB"))


def parse_count(text, default=1):
    """'70 29' -> 29 and '030' -> 30 (the ammo symbol before a number reads as 0/70),
    '′2.' -> 2, '９' -> 9. Returns default when there's no number.
    The game's stylised '1' often reads as nothing or as I / l / |."""
    t = unicodedata.normalize("NFKC", text or "")
    t = t.translate(str.maketrans({"I": "1", "l": "1", "|": "1", "i": "1", "!": "1"}))
    nums = re.findall(r"\d+", t)
    if not nums:
        return default
    digits = nums[-1]
    n = int(digits)
    # a symbol misread as leading digits: keep the shortest tail that is a sane count
    while n > 999 and len(digits) > 1:
        digits = digits[1:]
        n = int(digits)
    return n if n > 0 else default


def _common_prefix(names):
    if not names:
        return ""
    p = names[0]
    for n in names[1:]:
        while not n.startswith(p):
            p = p[:-1]
    return p.rstrip(" -") or names[0].split()[0]
