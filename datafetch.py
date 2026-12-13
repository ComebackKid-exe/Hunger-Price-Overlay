"""Downloads the HUNGER item list and item icons from MetaForge (metaforge.app)."""
import html
import json
import os
import re
import shutil
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date

URL = "https://metaforge.app/hunger/database/all"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_items():
    """Returns (items, icon_base_url). items: [name, value, rarity, category, stack, icon]."""
    page = _get(URL).decode("utf-8", "replace")
    items = []
    for raw in re.findall(r'data-hg-card="([^"]+)"', page):
        d = json.loads(html.unescape(raw))
        items.append([d["name"], d.get("value"), d.get("rarity"), d.get("tab"),
                      d.get("stack", 1), d.get("icon"), d.get("slug")])
    if len(items) < 100:
        raise RuntimeError(f"only found {len(items)} items - the page layout may have changed")
    m = re.search(r"https://static\.metaforge\.app/hunger/data/\d+/", page)
    base = m.group(0) if m else "https://static.metaforge.app/hunger/data/20261128/"
    return items, base


def save_items(items, base, data_dir):
    out = os.path.join(data_dir, "items.json")
    if os.path.exists(out):
        shutil.copyfile(out, os.path.join(data_dir, "items.backup.json"))
    data = {"source": URL, "fetched": date.today().isoformat(), "icon_base": base,
            "fields": ["name", "value_copper", "rarity", "category", "stack", "icon", "slug"],
            "items": items}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))


def download_icons(items, base, icon_dir, progress=None, workers=8):
    """Downloads missing icons. progress(done, total) is called as they arrive.
    Returns the number of icons that failed."""
    os.makedirs(icon_dir, exist_ok=True)
    todo = sorted({it[5] for it in items if len(it) > 5 and it[5]})
    todo = [p for p in todo if not os.path.exists(os.path.join(icon_dir, os.path.basename(p)))]
    total, done, failed = len(todo), 0, 0

    def one(path):
        data = _get(base + path, timeout=20)
        tmp = os.path.join(icon_dir, os.path.basename(path) + ".part")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(icon_dir, os.path.basename(path)))

    with ThreadPoolExecutor(workers) as pool:
        for fut in [pool.submit(one, p) for p in todo]:
            try:
                fut.result()
            except Exception:
                failed += 1
            done += 1
            if progress and (done % 25 == 0 or done == total):
                progress(done, total)
    return failed
