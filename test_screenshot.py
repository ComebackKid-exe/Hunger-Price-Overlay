"""Check the tooltip reader on saved screenshots, without the game running.

Usage:  python test_screenshot.py shot1.png [shot2.png ...]
        python test_screenshot.py shot.png --cursor 383 277   (optional cursor position)
"""
import argparse
import json
import os
import time

import numpy as np
from PIL import Image

from prices import PriceBook, format_coins
from reader import TooltipReader, crop_around, downscale

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("images", nargs="+")
    ap.add_argument("--cursor", nargs=2, type=int, help="cursor x y; default: whole image")
    args = ap.parse_args()

    with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    book = PriceBook(cfg.get("vendor_multiplier", 1.0))
    reader = TooltipReader()
    scale = cfg.get("ocr_scale", 1.0)

    for path in args.images:
        img = np.asarray(Image.open(path).convert("RGB"))
        h, w = img.shape[:2]
        if args.cursor:
            cx, cy = args.cursor
            x0, y0, x1, y1 = crop_around(w, h, cx, cy, cfg)
        else:
            cx = cy = None
            x0, y0, x1, y1 = 0, 0, w, h
        crop = downscale(img[y0:y1, x0:x1], scale)
        t = time.perf_counter()
        tip = reader.read(crop, offset=(x0, y0), scale=scale,
                          cursor=(cx, cy) if args.cursor else None)
        ms = (time.perf_counter() - t) * 1000
        print(f"\n{os.path.basename(path)}  ({ms:.0f} ms)")
        if not tip:
            print("  no tooltip found")
            continue
        item, score = book.find(tip.name, tip.category, tip.rarity)
        print(f"  read: '{tip.name}'  x{tip.quantity}  [{tip.category} / {tip.rarity}]")
        if item:
            q = book.quote(item)
            print(f"  match: {item['name']} ({score:.0f}%)  value {format_coins(q['base'])}"
                  f"  stack total {format_coins(q['average'] * tip.quantity if q['average'] else None)}")
        else:
            print("  no match in price list")


if __name__ == "__main__":
    main()
