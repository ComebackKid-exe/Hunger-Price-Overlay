"""Small stats window that shows the last item scanned. Opens on your second monitor."""
import ctypes
import ctypes.wintypes as wt
import json
import time
import tkinter as tk

from rapidfuzz import fuzz, process

from item_details import ItemDetails, slugify
from loot_index import format_chance
from prices import format_coins, norm

BG, PANEL, EDGE = "#121010", "#1b1815", "#3a3226"
TEXT, DIM, GOLD, GOOD = "#efe4c8", "#9d9483", "#e2b857", "#8fd18a"
RARITY_COLOURS = {"common": "#d8d2c4", "uncommon": "#7cff90", "rare": "#4dc7ff",
                  "epic": "#de74ff", "legendary": "#ffba6c", "artifact": "#ff4d67"}
CATEGORY_NAMES = {"maps-and-notes": "Maps & notes", "food-and-drink": "Food & drink",
                  "quest-items": "Quest item"}


def monitors():
    """Work areas of all monitors as dicts: left, top, right, bottom, primary."""
    user32 = ctypes.windll.user32
    found = []

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT),
                    ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]

    PROC = ctypes.WINFUNCTYPE(ctypes.c_int, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)

    def cb(hmon, hdc, rect, data):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        user32.GetMonitorInfoW(hmon, ctypes.byref(info))
        w = info.rcWork
        found.append(dict(left=w.left, top=w.top, right=w.right, bottom=w.bottom,
                          primary=bool(info.dwFlags & 1)))
        return 1

    user32.EnumDisplayMonitors(None, None, PROC(cb), 0)
    # left-to-right order, the way Windows display settings number them visually
    return sorted(found, key=lambda m: (m["left"], m["top"]))


class Companion:
    WIDTH, HEIGHT = 380, 660

    def __init__(self, root, cfg, state_file, on_toggle, on_reload, on_quit, book=None, loot=None):
        self.cfg, self.state_file = cfg, state_file
        self.book, self.loot = book, loot
        self.details = ItemDetails(root)
        self.win = tk.Toplevel(root)
        self.win.title("HUNGER Prices")
        self.win.configure(bg=BG)
        self.win.minsize(300, 260)
        self.win.protocol("WM_DELETE_WINDOW", on_quit)
        if cfg.get("companion_always_on_top"):
            self.win.attributes("-topmost", True)
        fs = cfg.get("companion_font_size", 11)
        self.f = {"name": ("Georgia", fs + 6, "bold"), "big": ("Georgia", fs + 4, "bold"),
                  "body": ("Georgia", fs), "small": ("Segoe UI", fs - 2),
                  "italic": ("Georgia", fs, "italic"), "head": ("Segoe UI", fs - 2, "bold")}
        self.history = []
        self._save_job = None
        self.current = None

        top = tk.Frame(self.win, bg=BG)
        top.pack(fill="x", padx=10, pady=(8, 0))
        self.status = tk.Label(top, text="Loading OCR...", font=self.f["small"], fg=DIM, bg=BG)
        self.status.pack(side="left")
        btn = dict(font=self.f["small"], bg=PANEL, fg=TEXT, activebackground=EDGE,
                   activeforeground=TEXT, relief="flat", bd=0, padx=8, pady=2, cursor="hand2")
        tk.Button(top, text="Reload prices", command=on_reload, **btn).pack(side="right")
        self.toggle_btn = tk.Button(top, text="Overlay: ON", command=on_toggle, **btn)
        self.toggle_btn.pack(side="right", padx=6)

        # tabs: Live (what you hover in game) and Search
        tabs = tk.Frame(self.win, bg=BG)
        tabs.pack(fill="x", padx=10, pady=(8, 0))
        self.tab_btns = {}
        for key, label in (("live", "Live"), ("search", "Search")):
            b = tk.Label(tabs, text=label, font=self.f["head"], bg=BG, padx=12, pady=4, cursor="hand2")
            b.pack(side="left")
            b.bind("<Button-1>", lambda e, k=key: self.select_tab(k))
            self.tab_btns[key] = b
        tk.Frame(self.win, bg=EDGE, height=1).pack(fill="x", padx=10)
        self.live = tk.Frame(self.win, bg=BG)
        self.search = tk.Frame(self.win, bg=BG)

        self.recent = tk.Frame(self.live, bg=BG)
        self.recent.pack(side="bottom", fill="x", padx=10, pady=(0, 10))
        self.inv = tk.Frame(self.live, bg=BG)
        self.inv.pack(side="bottom", fill="x", padx=10, pady=(0, 8))
        self.inv_status = None
        self.body = tk.Frame(self.live, bg=BG)
        self.body.pack(fill="both", expand=True, padx=10, pady=8)
        self._build_search()
        self.select_tab("live")
        if cfg.get("inventory_total", True):
            self.set_inventory_status("Loading...")
        self._placeholder()
        self._place()
        self.win.bind("<Configure>", lambda e: self._remember_later() if e.widget is self.win else None)

    # ------------------------------------------------------------ tabs
    def select_tab(self, key):
        self.tab = key
        for k, b in self.tab_btns.items():
            b.config(fg=GOLD if k == key else DIM, bg=PANEL if k == key else BG)
        if key == "live":
            self.search.pack_forget()
            self.live.pack(fill="both", expand=True)
        else:
            self.live.pack_forget()
            self.search.pack(fill="both", expand=True)
            self.entry.focus_set()
            self.entry.select_range(0, "end")

    # ------------------------------------------------------------ search tab
    def _build_search(self):
        box = tk.Frame(self.search, bg=BG)
        box.pack(fill="x", padx=10, pady=(10, 4))
        self.query = tk.StringVar()
        self.entry = tk.Entry(box, textvariable=self.query, font=self.f["body"], bg=PANEL, fg=TEXT,
                              insertbackground=TEXT, relief="flat", highlightthickness=1,
                              highlightbackground=EDGE, highlightcolor=GOLD)
        self.entry.pack(fill="x", ipady=4)
        self._hint = tk.Label(box, text="Type an item name, then pick it below",
                              font=self.f["small"], fg=DIM, bg=BG, anchor="w")
        self._hint.pack(fill="x", pady=(2, 0))
        self.matches = tk.Listbox(self.search, font=self.f["small"], bg=PANEL, fg=TEXT, height=7,
                                  selectbackground=EDGE, selectforeground=GOLD, relief="flat",
                                  highlightthickness=0, activestyle="none", exportselection=False)
        self.matches.pack(fill="x", padx=10)
        area = tk.Frame(self.search, bg=BG)
        area.pack(fill="both", expand=True, padx=(10, 2), pady=8)
        self._canvas = tk.Canvas(area, bg=BG, highlightthickness=0, bd=0)
        bar = tk.Scrollbar(area, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self.result = tk.Frame(self._canvas, bg=BG)
        win_id = self._canvas.create_window((0, 0), window=self.result, anchor="nw")
        self.result.bind("<Configure>", lambda e: self._canvas.configure(
            scrollregion=self._canvas.bbox("all")))
        self._canvas.bind("<Configure>", lambda e: self._canvas.itemconfigure(win_id, width=e.width))
        wheel = lambda e: self._canvas.yview_scroll(int(-e.delta / 120) or (1 if e.num == 5 else -1), "units")
        area.bind("<Enter>", lambda e: (self.win.bind_all("<MouseWheel>", wheel),
                                        self.win.bind_all("<Button-4>", wheel),
                                        self.win.bind_all("<Button-5>", wheel)))
        area.bind("<Leave>", lambda e: (self.win.unbind_all("<MouseWheel>"),
                                        self.win.unbind_all("<Button-4>"),
                                        self.win.unbind_all("<Button-5>")))
        self._match_names = []
        self._search_job = None
        self.query.trace_add("write", lambda *a: self._search_later())
        self.entry.bind("<Return>", lambda e: self._pick(0))
        self.entry.bind("<Down>", lambda e: (self.matches.focus_set(), self.matches.selection_set(0)))
        self.matches.bind("<<ListboxSelect>>", lambda e: self._pick())
        self.matches.bind("<Return>", lambda e: self._pick())

    def _all_names(self):
        names = {}
        if self.book:
            for it in self.book.items:
                names.setdefault(norm(it["name"]), it["name"])
        if self.loot and self.loot.ok:
            for k, n in self.loot.names.items():
                names.setdefault(k, n)
        return names

    def _search_later(self):
        if self._search_job:
            self.win.after_cancel(self._search_job)
        self._search_job = self.win.after(150, self._run_search)

    def _run_search(self):
        self._search_job = None
        q = self.query.get().strip()
        self.matches.delete(0, "end")
        self._match_names = []
        key = norm(q)
        if len(key) < 2:
            self._hint.config(text="Type an item name, then pick it below")
            return
        names = self._all_names()
        words = [norm(w) for w in q.split() if norm(w)]
        # exact words first (every word appears in the name), best ones starting with the query
        hits = [(0 if k.startswith(key) else 1, len(k), n) for k, n in names.items()
                if all(w in k for w in words)]
        found = [n for _, _, n in sorted(hits)]
        if len(found) < 12:     # then fuzzy matches, for typos
            extra = process.extract(key, list(names), scorer=fuzz.WRatio, limit=12, score_cutoff=70)
            found += [names[k] for k, _, _ in extra if names[k] not in found]
        self._match_names = found[:30]
        for n in self._match_names:
            self.matches.insert("end", n)
        self._hint.config(text=f"{len(self._match_names)} match(es)" if self._match_names
                          else "No item found")

    def _pick(self, index=None):
        if index is None:
            sel = self.matches.curselection()
            if not sel:
                return
            index = sel[0]
        if index >= len(self._match_names):
            return
        self.show_search_result(self._match_names[index])

    def show_search_result(self, name):
        for w in self.result.winfo_children():
            w.destroy()
        self._canvas.yview_moveto(0)
        self._shown = name
        item, _ = self.book.find(name) if self.book else (None, 0)
        if item and norm(item["name"]) != norm(name):
            item = None                 # fuzzy hit on a different item: don't show its price
        rarity = (item or {}).get("rarity") or "common"
        self._label(self.result, item["name"] if item else name, "name", RARITY_COLOURS.get(rarity, TEXT))
        if item:
            bits = [rarity.title(), CATEGORY_NAMES.get(item["category"],
                                                       item["category"].replace("-", " ").title())]
            if item["stack"] and item["stack"] > 1:
                bits.append(f"stacks to {item['stack']}")
            self._label(self.result, "  ·  ".join(bits), "small", DIM)

        box = self._section_in(self.result, "Price")
        q = self.book.quote(item) if item else None
        if not item:
            self._label(box, "Not in price list", "body", DIM)
        elif q["average"] is None:
            self._label(box, "No vendor value listed", "body", DIM)
        else:
            each = q["average"]
            self._label(box, format_coins(each), "big", GOLD)
            self._label(box, "Avg of your vendor prices" if q["vendors"] else "Vendor value", "small", DIM)
            if item["stack"] and item["stack"] > 1:
                self._label(box, f"Full stack ({item['stack']}):  {format_coins(each * item['stack'])}",
                            "small", DIM)
            for v, p in sorted(q["vendors"].items(), key=lambda kv: -kv[1]):
                colour = GOOD if v == q["best_vendor"] and p > each * 1.02 else TEXT
                self._label(box, f"{v}:  {format_coins(p)}", "body", colour)

        box = self._section_in(self.result, "Where to find")
        drops = self.loot.where(name, top=self.cfg.get("search_drop_sources", 10)) \
            if self.loot and self.loot.ok else []
        if not drops:
            self._label(box, "Not in any loot table (crafted, quest or vendor item)", "small", DIM)
        for d in drops:
            row = tk.Frame(box, bg=PANEL)
            row.pack(fill="x")
            lo, hi = d["items"]
            count = (f"{lo}" if lo == hi else f"{lo}-{hi}") + (" item" if hi == 1 else " items")
            tk.Label(row, text=f"{d['label']}  ({count})", font=self.f["small"], fg=TEXT,
                     bg=PANEL, anchor="w", justify="left", wraplength=self._wrap() - 70
                     ).pack(side="left")
            tk.Label(row, text=format_chance(d["per_open"]), font=self.f["small"], fg=GOOD,
                     bg=PANEL).pack(side="right", anchor="n")
        if drops:
            self._label(box, "Chance of at least one per container opened / enemy killed",
                        "small", DIM)

        # full item info from MetaForge, fetched in the background
        holder = tk.Frame(self.result, bg=BG)
        holder.pack(fill="x")
        wait = self._label(holder, "Loading item info...", "small", DIM)
        wait.pack(pady=(10, 0))
        tab = (item or {}).get("category")
        slug = (item or {}).get("slug") or slugify(item["name"] if item else name)
        if not tab:
            wait.config(text="No extra item info (not in MetaForge's item list)")
            return

        def done(d, err, shown=name):
            if getattr(self, "_shown", None) != shown or not holder.winfo_exists():
                return                      # user picked something else meanwhile
            for w in holder.winfo_children():
                w.destroy()
            if not d:
                self._label(holder, f"Couldn't load item info ({err}). Check your connection.",
                            "small", DIM).pack(pady=(10, 0))
                return
            self._render_details(holder, d)

        self.details.get(tab, slug, done)

    def _render_details(self, parent, d):
        it = d.get("item") or {}
        names = {k: v.get("name") for k, v in (d.get("recipeItems") or {}).items() if isinstance(v, dict)}
        if self.book:
            for b in self.book.items:
                names.setdefault(b.get("slug") or slugify(b["name"]), b["name"])
        nm = lambda slug: names.get(slug) or slug.replace("-", " ").title()

        text = " ".join(x for x in (it.get("description"), it.get("note")) if x)
        if text or it.get("flavour"):
            box = self._section_in(parent, "Info")
            if text:
                self._label(box, text, "body", TEXT)
            if it.get("flavour"):
                self._label(box, it["flavour"], "italic", DIM)

        stats = []
        w = d.get("weapon") or {}
        fa, me = w.get("firearm"), w.get("melee")
        if fa:
            fo = fa.get("falloff") or {}
            dmg = f"{fa.get('damage')}"
            if fo.get("fullTo"):
                dmg += f"  (full to {fo['fullTo']} m, {fo.get('floorDamage')} at {fo.get('floorAt')} m)"
            stats += [("Damage", dmg), ("Ammo", (w.get("ammo") or "").title() or None),
                      ("Magazine", fa.get("magazine")), ("Rounds per minute", fa.get("roundsPerMinute")),
                      ("Reload", f"{fa['reload']} s" + (" (one by one)" if fa.get("reloadsOneByOne") else "")
                       if fa.get("reload") is not None else None),
                      ("Penetration", fa.get("penetration")),
                      ("Muzzle velocity", f"{fa['muzzleVelocity']} m/s" if fa.get("muzzleVelocity") else None)]
        if me:
            en, sp = me.get("energy") or {}, me.get("speed") or {}
            stats += [("Light / heavy damage", f"{me.get('light')} / {me.get('heavy')}"),
                      ("Thrust / overhead / sides", f"{me.get('thrust')} / {me.get('overhead')} / {me.get('sides')}"),
                      ("Damage when out of energy", me.get("outOfEnergy")),
                      ("Energy: light / heavy / guard", f"{en.get('light')} / {en.get('heavy')} / {en.get('guard')}"
                       if en else None),
                      ("Speed: light / heavy", f"{sp.get('light')} / {sp.get('heavy')}" if sp else None)]
        ar = it.get("armour") or {}
        if ar:
            stats += [("Armour slot", (ar.get("slot") or "").title() or None), ("Armour", ar.get("value"))]
        if it.get("slots"):
            stats.append(("Capacity", f"{it['slots']} items"))
        if it.get("stack") and it["stack"] > 1:
            stats.append(("Stacks to", it["stack"]))
        stats = [(k, v) for k, v in stats if v not in (None, "", "None / None")]
        if stats:
            box = self._section_in(parent, "Stats")
            for k, v in stats:
                row = tk.Frame(box, bg=PANEL)
                row.pack(fill="x")
                tk.Label(row, text=k, font=self.f["small"], fg=DIM, bg=PANEL).pack(side="left")
                tk.Label(row, text=str(v), font=self.f["small"], fg=TEXT, bg=PANEL).pack(side="right")

        crafted = d.get("craftedBy") or []
        if crafted:
            box = self._section_in(parent, "Crafted with")
            for r in crafted:
                prof = r.get("profession") or ", ".join(r.get("professions") or [])
                lvl = f" level {r['level']}" if r.get("level") else ""
                self._label(box, f"{r.get('name')}  ({prof}{lvl})", "small", GOLD)
                mats = ", ".join(f"{m.get('qty')}× {nm(m.get('item'))}" for m in r.get("materials") or [])
                if mats:
                    self._label(box, mats, "small", TEXT)

        used = d.get("usedIn") or []
        profs = it.get("professions") or []
        if used or profs:
            box = self._section_in(parent, "Used in")
            if profs:
                self._label(box, "Professions: " + ", ".join(profs), "small", DIM)
            for r in used[:12]:
                qty = next((m.get("qty") for m in r.get("materials") or []
                            if m.get("item") == it.get("slug")), None)
                out = nm(r["output"]) if r.get("output") else r.get("name")
                self._label(box, f"{out}" + (f"  (needs {qty})" if qty else "")
                            + (f"  ·  {r['profession']}" if r.get("profession") else ""), "small", TEXT)
            if len(used) > 12:
                self._label(box, f"+ {len(used) - 12} more recipes", "small", DIM)

        if it.get("traders"):
            box = self._section_in(parent, "Sold by")
            self._label(box, ", ".join(it["traders"]), "small", TEXT)

        rew, need = d.get("rewardOf") or [], d.get("neededBy") or []
        if rew or need:
            box = self._section_in(parent, "Quests")
            if need:
                self._label(box, "Needed for:", "small", DIM)
                for q in need:
                    self._label(box, f"  {q['quest']['name']}  ×{q.get('qty', 1)}", "small", TEXT)
            if rew:
                self._label(box, "Reward from:", "small", DIM)
                for q in rew:
                    self._label(box, f"  {q['quest']['name']}  ×{q.get('qty', 1)}", "small", TEXT)
        self._label(parent, "Item info: metaforge.app", "small", DIM).pack(pady=(10, 0))

    def _section_in(self, parent, title):
        tk.Label(parent, text=title.upper(), font=self.f["head"], fg=DIM, bg=BG,
                 anchor="w").pack(anchor="w", pady=(10, 2))
        box = tk.Frame(parent, bg=PANEL, padx=10, pady=6)
        box.pack(fill="x")
        return box

    # ------------------------------------------------------------ placement
    def _place(self):
        w, h = self.WIDTH, self.HEIGHT
        try:
            with open(self.state_file, encoding="utf-8") as f:
                saved = json.load(f)
            x, y, w, h = saved["x"], saved["y"], saved["w"], saved["h"]
            if any(m["left"] - 50 <= x < m["right"] - 50 and m["top"] - 20 <= y < m["bottom"] - 50
                   for m in monitors()):
                self.win.geometry(f"{w}x{h}+{x}+{y}")
                return
        except Exception:
            pass
        mons = monitors()
        choice = self.cfg.get("companion_monitor", "auto")
        if isinstance(choice, int) and 1 <= choice <= len(mons):
            mon = mons[choice - 1]
        else:
            secondary = [m for m in mons if not m["primary"]]
            mon = secondary[0] if secondary else next((m for m in mons if m["primary"]), mons[0])
        x = mon["right"] - w - 24
        y = mon["top"] + 24
        self.win.geometry(f"{w}x{h}+{x}+{y}")

    def _remember_later(self):
        if self._save_job:
            self.win.after_cancel(self._save_job)
        self._save_job = self.win.after(800, self._remember)

    def _remember(self):
        self._save_job = None
        try:
            geo = dict(x=self.win.winfo_x(), y=self.win.winfo_y(),
                       w=self.win.winfo_width(), h=self.win.winfo_height())
            with open(self.state_file, "w", encoding="utf-8") as f:
                json.dump(geo, f)
        except Exception:
            pass

    # ------------------------------------------------------------ content
    def _clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def _label(self, parent, text, font, fg, **kw):
        lbl = tk.Label(parent, text=text, font=self.f[font], fg=fg, bg=parent["bg"],
                       anchor="w", justify="left", wraplength=self._wrap(), **kw)
        lbl.pack(anchor="w", fill="x")
        return lbl

    def _wrap(self):
        w = self.win.winfo_width()
        return (w if w > 150 else self.WIDTH) - 50

    def _section(self, title):
        tk.Label(self.body, text=title.upper(), font=self.f["head"], fg=DIM, bg=BG,
                 anchor="w").pack(anchor="w", pady=(10, 2))
        box = tk.Frame(self.body, bg=PANEL, padx=10, pady=6)
        box.pack(fill="x")
        return box

    def _placeholder(self):
        self._clear()
        self._label(self.body, "Hover an item in HUNGER", "big", DIM)
        self._label(self.body, "Its price and stats will show here.", "body", DIM)

    def set_status(self, text, enabled=None):
        self.status.config(text=text)
        if enabled is not None:
            self.toggle_btn.config(text="Overlay: ON" if enabled else "Overlay: OFF",
                                   fg=TEXT if enabled else DIM)

    def show_item(self, r, remember=True):
        self.current = r
        self._clear()
        tip, item, q = r["tip"], r["item"], r["quote"]
        rarity = (item or {}).get("rarity") or tip.rarity or "common"
        name = item["name"] if item else tip.name
        qty = tip.quantity
        self._label(self.body, name + (f"  ×{qty}" if qty > 1 else ""), "name",
                    RARITY_COLOURS.get(rarity, TEXT))
        bits = [rarity.title()]
        if item:
            bits.append(CATEGORY_NAMES.get(item["category"], item["category"].replace("-", " ").title()))
            if item["stack"] and item["stack"] > 1:
                bits.append(f"stacks to {item['stack']}")
        elif tip.category:
            bits.append(tip.category.title())
        self._label(self.body, "  ·  ".join(bits), "small", DIM)

        box = self._section("Price")
        if not item:
            self._label(box, "Not in price list", "body", DIM)
            self._label(box, f"Read as “{tip.name}”. Try Update Prices if it's a new item.", "small", DIM)
        elif q["average"] is None:
            self._label(box, "No vendor value listed", "body", DIM)
        else:
            each = q["average"]
            label = "Avg of your vendor prices" if q["vendors"] else "Vendor value"
            self._label(box, f"{format_coins(each)}" + ("  each" if qty > 1 else ""), "big", GOLD)
            self._label(box, label, "small", DIM)
            if qty > 1:
                self._label(box, f"Stack of {qty}:  {format_coins(each * qty)}", "body", GOLD)
            if item["stack"] and item["stack"] > 1 and qty < item["stack"]:
                self._label(box, f"Full stack ({item['stack']}):  {format_coins(each * item['stack'])}",
                            "small", DIM)
            if q["vendors"]:
                if q["base"] is not None:
                    self._label(box, f"Listed value:  {format_coins(q['base'])}", "small", DIM)
                for v, p in sorted(q["vendors"].items(), key=lambda kv: -kv[1]):
                    colour = GOOD if v == q["best_vendor"] and p > each * 1.02 else TEXT
                    self._label(box, f"{v}:  {format_coins(p)}", "body", colour)

        n = self.cfg.get("companion_drop_sources", 5)
        if n > 0 and self.cfg.get("drop_sources", True):
            box = self._section("Where to find")
            drops = r.get("drops") or []
            if not drops:
                self._label(box, "Not in any loot table (crafted, quest or vendor item)", "small", DIM)
            for d in drops[:n]:
                row = tk.Frame(box, bg=PANEL)
                row.pack(fill="x")
                lo, hi = d["items"]
                count = (f"{lo}" if lo == hi else f"{lo}-{hi}") + (" item" if hi == 1 else " items")
                tk.Label(row, text=f"{d['label']}  ({count})", font=self.f["small"], fg=TEXT,
                         bg=PANEL, anchor="w").pack(side="left")
                tk.Label(row, text=format_chance(d["per_open"]), font=self.f["small"], fg=GOOD,
                         bg=PANEL).pack(side="right")
            if drops:
                self._label(box, "Chance of at least one per container opened / enemy killed",
                            "small", DIM)

        self.stats_box = self._section("Stats")
        self.stats_wait = self._label(self.stats_box, "Reading tooltip...", "small", DIM)

        stamp = time.strftime("%H:%M:%S")
        conf = f"  ·  match {r['score']:.0f}%" if item and r["score"] < 100 else ""
        self._label(self.body, f"Scanned {stamp}{conf}", "small", DIM).pack(pady=(8, 0))

        if remember:
            key = name
            self.history = [h for h in self.history if (h["item"] or {}).get("name", h["tip"].name) != key]
            self.history.insert(0, r)
            del self.history[6:]
            self._draw_recent()

    def show_details(self, r, lines):
        if self.current is not r:
            return
        r["lines"] = lines
        for w in self.stats_box.winfo_children():
            w.destroy()
        if not lines:
            self._label(self.stats_box, "No extra text on the tooltip", "small", DIM)
            return
        for i, line in enumerate(lines):
            # first line(s) ending in a full stop are usually the flavour description
            italic = i == 0 and len(lines) > 1
            self._label(self.stats_box, line, "italic" if italic else "body", DIM if italic else TEXT)

    # ------------------------------------------------------------ inventory
    def _inv_header(self, right_text=""):
        for w in self.inv.winfo_children():
            w.destroy()
        head = tk.Frame(self.inv, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="INVENTORY", font=self.f["head"], fg=DIM, bg=BG).pack(side="left")
        if right_text:
            tk.Label(head, text=right_text, font=self.f["small"], fg=DIM, bg=BG).pack(side="right")
        box = tk.Frame(self.inv, bg=PANEL, padx=10, pady=6)
        box.pack(fill="x", pady=(2, 0))
        return box

    def set_inventory_status(self, text):
        """Shown until the first inventory total arrives."""
        if getattr(self, "inv_result", None):
            return
        box = self._inv_header()
        self._label(box, text, "small", DIM)

    def show_inventory(self, r):
        self.inv_result = r
        stamp = time.strftime("%H:%M", time.localtime(r["time"]))
        box = self._inv_header(f"Items {r['filled']}/{r['capacity']}  ·  {stamp}")
        approx = "≈ " if r["unsure"] else ""
        self._label(box, f"{approx}{format_coins(r['total'])}", "big", GOLD)
        note = "Total vendor value of your ITEMS grid"
        if r["seen"] < r["filled"]:
            note += f"  ·  {r['filled'] - r['seen']} slot(s) not read"
        self._label(box, note, "small", DIM)
        rows = sorted(r["slots"], key=lambda s: -(s["total"] or 0))
        limit = self.cfg.get("inventory_rows", 8)
        for sl in rows[:limit]:
            row = tk.Frame(box, bg=PANEL)
            row.pack(fill="x")
            colour = RARITY_COLOURS.get(sl.get("rarity") or "", TEXT)
            name = sl["name"] or "Unknown item"
            mark = "" if sl["status"] in ("ok", "count?") else "  ?"
            qty = "  ×?" if sl["status"] == "count?" else (f"  ×{sl['qty']}" if sl["qty"] > 1 else "")
            tk.Label(row, text=f"{name}{qty}{mark}", font=self.f["small"], fg=colour, bg=PANEL,
                     anchor="w").pack(side="left")
            price = format_coins(sl["total"]) if sl["total"] is not None else "?"
            tk.Label(row, text=price, font=self.f["small"], fg=GOLD if sl["total"] else DIM,
                     bg=PANEL).pack(side="right")
        if len(rows) > limit:
            rest = sum(s["total"] or 0 for s in rows[limit:])
            self._label(box, f"+ {len(rows) - limit} more  ({format_coins(rest)})", "small", DIM)
        unsure = [s for s in r["slots"] if s["status"] != "ok"]
        if unsure:
            self._label(box, f"? = not sure ({len(unsure)}). Hover those items once to confirm them "
                             "(item, or count for ×?).", "small", DIM)

    def _draw_recent(self):
        for w in self.recent.winfo_children():
            w.destroy()
        if len(self.history) < 2:
            return
        tk.Label(self.recent, text="RECENT", font=self.f["head"], fg=DIM, bg=BG).pack(anchor="w")
        for h in self.history[1:]:
            item, q, tip = h["item"], h["quote"], h["tip"]
            name = item["name"] if item else tip.name
            price = format_coins(q["average"]) if q and q["average"] is not None else "-"
            row = tk.Frame(self.recent, bg=BG, cursor="hand2")
            row.pack(fill="x")
            colour = RARITY_COLOURS.get((item or {}).get("rarity", ""), TEXT)
            a = tk.Label(row, text=name, font=self.f["small"], fg=colour, bg=BG, anchor="w")
            a.pack(side="left")
            b = tk.Label(row, text=price, font=self.f["small"], fg=GOLD, bg=BG)
            b.pack(side="right")
            for wdg in (row, a, b):
                wdg.bind("<Button-1>", lambda e, h=h: self._recall(h))

    def _recall(self, h):
        self.show_item(h, remember=False)
        if "lines" in h:
            self.show_details(h, h["lines"])
