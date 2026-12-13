"""Item price lookup: base values from data/items.json plus your own vendor prices."""
import csv
import json
import os
import re
import sys
import unicodedata

from rapidfuzz import fuzz, process

HERE = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))
ITEMS_FILE = os.path.join(HERE, "data", "items.json")
VENDOR_FILE = os.path.join(HERE, "vendor_prices.csv")

RARITY_ORDER = ["common", "uncommon", "rare", "epic", "legendary", "artifact"]


def norm(text):
    """Lower-case letters and digits only, accents stripped: 'Ram’s Horn' -> 'ramshorn'."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]", "", text.lower())


def parse_coins(text):
    """'1g 47s 6c', '1s58c', '158', '158c' -> copper as int. Returns None if empty."""
    text = (text or "").strip().lower().replace(",", "")
    if not text:
        return None
    if re.fullmatch(r"\d+", text):
        return int(text)
    total, found = 0, False
    for amount, unit in re.findall(r"(\d+)\s*([gsc])", text):
        total += int(amount) * {"g": 10000, "s": 100, "c": 1}[unit]
        found = True
    if not found:
        raise ValueError(f"Can't read price '{text}'. Use e.g. 158, 1s 58c or 2g 5s.")
    return total


def format_coins(copper):
    if copper is None:
        return "?"
    copper = int(round(copper))
    g, rest = divmod(copper, 10000)
    s, c = divmod(rest, 100)
    parts = []
    if g:
        parts.append(f"{g}g")
    if s:
        parts.append(f"{s}s")
    if c or not parts:
        parts.append(f"{c}c")
    return " ".join(parts)


class PriceBook:
    def __init__(self, multiplier=1.0):
        self.multiplier = multiplier
        self.items = []          # dicts: name, value, rarity, category, stack
        self.by_key = {}         # norm(name) -> [item, ...]
        self.vendor = {}         # norm(name) -> {vendor: copper}
        self.reload()

    def reload(self):
        if os.path.exists(ITEMS_FILE):
            with open(ITEMS_FILE, encoding="utf-8") as f:
                data = json.load(f)
        else:  # first run: the item list is downloaded in the background
            data = {"fetched": "never", "items": []}
        self.fetched = data.get("fetched", "?")
        self.has_icons = any(len(r) > 5 and r[5] for r in data["items"])
        self.items, self.by_key = [], {}
        for row in data["items"]:
            name, value, rarity, category, stack = row[:5]
            icon = row[5] if len(row) > 5 else None
            slug = row[6] if len(row) > 6 else None
            item = dict(name=name, value=value, rarity=rarity, category=category, stack=stack,
                        icon=icon, slug=slug)
            self.items.append(item)
            self.by_key.setdefault(norm(name), []).append(item)
        self.keys = list(self.by_key)
        self._load_vendor_prices()

    def _load_vendor_prices(self):
        self.vendor = {}
        if not os.path.exists(VENDOR_FILE):
            return
        with open(VENDOR_FILE, encoding="utf-8-sig", newline="") as f:
            rows = [r for r in csv.reader(f) if r and not r[0].lstrip().startswith("#")]
        for row in rows:
            if len(row) < 3 or row[0].strip().lower() == "item":
                continue
            item, vendor, price = (c.strip() for c in row[:3])
            try:
                copper = parse_coins(price)
            except ValueError as e:
                print(f"[vendor_prices.csv] {item}: {e}")
                continue
            if copper is not None:
                self.vendor.setdefault(norm(item), {})[vendor] = copper

    def find(self, ocr_name, category=None, rarity=None):
        """Match an OCR'd item name to an item. Returns (item, score) or (None, 0)."""
        key = norm(ocr_name)
        if len(key) < 2:
            return None, 0
        candidates = self.by_key.get(key)
        score = 100
        if not candidates:
            hit = process.extractOne(key, self.keys, scorer=fuzz.ratio, score_cutoff=82)
            if not hit:
                return None, 0
            candidates, score = self.by_key[hit[0]], hit[1]
        return self._pick(candidates, category, rarity), score

    @staticmethod
    def _pick(candidates, category, rarity):
        if len(candidates) == 1:
            return candidates[0]

        def rank(item):
            r = 0
            if rarity and item["rarity"] == rarity:
                r += 2
            if category and norm(item["category"]).startswith(norm(category)[:4]):
                r += 1
            return r

        return max(candidates, key=rank)

    def quote(self, item):
        """Price info for one unit of item."""
        base = item["value"]
        if base is not None:
            base = base * self.multiplier
        vendors = self.vendor.get(norm(item["name"]), {})
        best_vendor, best_price = None, None
        if vendors:
            best_vendor, best_price = max(vendors.items(), key=lambda kv: kv[1])
        known = list(vendors.values()) or ([base] if base is not None else [])
        average = sum(known) / len(known) if known else None
        return dict(base=base, average=average, vendors=vendors,
                    best_vendor=best_vendor, best_price=best_price)
