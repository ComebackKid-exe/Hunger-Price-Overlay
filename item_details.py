"""Full item info (description, stats, recipes, traders, quests) from MetaForge's item
pages, fetched on demand in the background and cached in data/details/ for a week."""
import json
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.request

HERE = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(HERE, "data", "details")
PAGE = "https://metaforge.app/hunger/database/{tab}/{slug}"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
MAX_AGE = 7 * 24 * 3600


def slugify(name):
    """MetaForge-style slug: 'Sapper's Helmet' -> 'sappers-helmet'."""
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"['’`]", "", s)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


# ------------------------------------------------------------ JS object literal parser
class _JS:
    """Parses the JavaScript object literal SvelteKit embeds in the page
    (unquoted keys, numbers like .5) into Python values."""
    NUM = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
    IDENT = re.compile(r"[A-Za-z_$][\w$]*")

    def __init__(self, text):
        self.t, self.i = text, 0

    def ws(self):
        while self.i < len(self.t) and self.t[self.i] in " \t\r\n":
            self.i += 1

    def value(self):
        self.ws()
        c = self.t[self.i]
        if c == "{":
            return self.obj()
        if c == "[":
            return self.arr()
        if c in "\"'":
            return self.string()
        m = self.NUM.match(self.t, self.i)
        if m and (c.isdigit() or c in ".-"):
            self.i = m.end()
            s = m.group(0)
            return float(s) if any(ch in s for ch in ".eE") else int(s)
        m = self.IDENT.match(self.t, self.i)
        if not m:
            raise ValueError(f"unexpected {self.t[self.i:self.i + 20]!r}")
        self.i = m.end()
        word = m.group(0)
        if word == "void":                  # 'void 0' = undefined
            self.ws()
            self.value()
            return None
        return {"true": True, "false": False, "null": None, "undefined": None,
                "Infinity": float("inf"), "NaN": None}.get(word, word)

    def string(self):
        q = self.t[self.i]
        self.i += 1
        out = []
        while True:
            c = self.t[self.i]
            if c == "\\":
                n = self.t[self.i + 1]
                if n == "u":
                    out.append(chr(int(self.t[self.i + 2:self.i + 6], 16)))
                    self.i += 6
                    continue
                if n == "x":
                    out.append(chr(int(self.t[self.i + 2:self.i + 4], 16)))
                    self.i += 4
                    continue
                out.append({"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f",
                            "v": "\v", "0": "\0"}.get(n, n))
                self.i += 2
                continue
            self.i += 1
            if c == q:
                return "".join(out)
            out.append(c)

    def key(self):
        self.ws()
        if self.t[self.i] in "\"'":
            return self.string()
        m = self.IDENT.match(self.t, self.i) or self.NUM.match(self.t, self.i)
        self.i = m.end()
        return m.group(0)

    def obj(self):
        self.i += 1
        out = {}
        while True:
            self.ws()
            if self.t[self.i] == "}":
                self.i += 1
                return out
            k = self.key()
            self.ws()
            assert self.t[self.i] == ":", self.t[self.i:self.i + 20]
            self.i += 1
            out[k] = self.value()
            self.ws()
            if self.t[self.i] == ",":
                self.i += 1

    def arr(self):
        self.i += 1
        out = []
        while True:
            self.ws()
            if self.t[self.i] == "]":
                self.i += 1
                return out
            out.append(self.value())
            self.ws()
            if self.t[self.i] == ",":
                self.i += 1


def parse_page(html):
    """Pulls the 'page:{item:...}' data out of an item page."""
    i = html.find("page:{item:")
    if i < 0:
        raise ValueError("item data not found on the page")
    p = _JS(html)
    p.i = i + len("page:")
    return p.value()


def fetch(tab, slug, timeout=20):
    req = urllib.request.Request(PAGE.format(tab=tab, slug=slug), headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        page = parse_page(r.read().decode("utf-8", "replace"))
    keep = ("item", "weapon", "craftedBy", "usedIn", "rewardOf", "neededBy", "recipeItems")
    return {k: page.get(k) for k in keep}


class ItemDetails:
    """get(name, tab, slug, done) calls done(details or None, error) on the Tk thread."""

    def __init__(self, tk_root):
        self.root = tk_root
        self.mem = {}
        self.busy = set()

    def _path(self, slug):
        return os.path.join(CACHE_DIR, slug + ".json")

    def cached(self, slug):
        if slug in self.mem:
            return self.mem[slug]
        try:
            path = self._path(slug)
            if time.time() - os.path.getmtime(path) < MAX_AGE:
                with open(path, encoding="utf-8") as f:
                    self.mem[slug] = json.load(f)
                    return self.mem[slug]
        except Exception:
            pass
        return None

    def get(self, tab, slug, done):
        hit = self.cached(slug)
        if hit is not None:
            done(hit, None)
            return
        if not tab:
            done(None, "unknown item category")
            return

        def work():
            try:
                d = fetch(tab, slug)
                os.makedirs(CACHE_DIR, exist_ok=True)
                with open(self._path(slug), "w", encoding="utf-8") as f:
                    json.dump(d, f, ensure_ascii=False)
                self.mem[slug] = d
                self.root.after(0, lambda: done(d, None))
            except Exception as e:
                stale = None
                try:
                    with open(self._path(slug), encoding="utf-8") as f:
                        stale = json.load(f)          # old copy beats nothing when offline
                except Exception:
                    pass
                self.root.after(0, lambda: done(stale, None if stale else str(e)))

        threading.Thread(target=work, daemon=True).start()
