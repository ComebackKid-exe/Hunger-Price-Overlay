"""HUNGER Price Overlay - shows an item's vendor value when you hover it in game.

Screen-reading only: it takes a screenshot around the mouse, reads the tooltip text
with OCR and looks the name up in data/items.json. Drop sources come from
data/hunger_loot_rates.json if present (not distributed; see README). It never reads or changes
the game's memory or files.

Hotkeys:  F8 = overlay on/off     Ctrl+F8 = reload prices     Ctrl+Shift+F8 = quit
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk

import mss
import numpy as np

from companion import Companion
from datafetch import download_icons, fetch_items, save_items
from icons import IconLibrary
from inventory import Inventory
from loot_index import LootIndex, format_chance
from prices import PriceBook, format_coins
from reader import TooltipReader, crop_around, downscale

HERE = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))

# The .exe has no console window: send messages to overlay.log instead.
if sys.stdout is None or sys.stderr is None:
    _log = open(os.path.join(HERE, "overlay.log"), "w", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = _log
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# Use real pixel coordinates on scaled (125%/150%) displays.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def load_config():
    with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- Windows helpers

def cursor_pos():
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def foreground_is_game(title_part):
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    needle = title_part.lower()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    if needle in buf.value.lower():
        return True
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        size = wt.DWORD(512)
        path = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(size)):
            return needle in os.path.basename(path.value).lower()
    finally:
        kernel32.CloseHandle(h)
    return False


VK = {f"F{i}": 0x6F + i for i in range(1, 13)}
MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x2, 0x4, 0x4000


def hotkey_thread(key_name, events):
    """RegisterHotKey needs its own message loop."""
    vk = VK.get(key_name.upper(), 0x77)
    combos = {1: (MOD_NOREPEAT, "toggle"),
              2: (MOD_CONTROL | MOD_NOREPEAT, "reload"),
              3: (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, "quit")}
    for hid, (mods, name) in combos.items():
        if not user32.RegisterHotKey(None, hid, mods, vk):
            print(f"Could not register hotkey for '{name}' ({key_name}); another app may use it.")
    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
        if msg.message == 0x0312:  # WM_HOTKEY
            events.put(("hotkey", combos[msg.wParam][1]))


# ---------------------------------------------------------------- worker

class Scanner(threading.Thread):
    """Watches the mouse; when it rests, reads the tooltip and posts results."""

    def __init__(self, cfg, book, out, loot=None):
        super().__init__(daemon=True)
        self.cfg, self.book, self.out = cfg, book, out
        self.loot = loot
        self.enabled = True
        self.reader = None
        self.inventory = None
        self.icon_library = None      # set by the asset loader thread when icons are ready

    def run(self):
        try:
            self._run()
        except Exception:
            import traceback
            traceback.print_exc()
            self.out.put(("toast", ("Price overlay crashed - see overlay.log", 8000)))

    def _run(self):
        print("Loading OCR model...")
        self.reader = TooltipReader()
        self.inventory = Inventory(self.reader, self.book, self.cfg)
        print("Ready. Hover an item in HUNGER.  F8 = on/off, Ctrl+F8 = reload prices, "
              "Ctrl+Shift+F8 = quit")
        self.out.put(("ready", None))
        cfg = self.cfg
        poll = cfg["poll_ms"] / 1000
        delay = cfg["hover_delay_ms"] / 1000
        tol = cfg["move_tolerance_px"]
        last = cursor_pos()
        still_since = time.monotonic()
        done_at = None        # position we already scanned
        showing = False
        shown_key = None
        last_inv = 0.0
        last_check = 0.0
        with mss.mss() as sct:
            while True:
                time.sleep(poll)
                pos = cursor_pos()
                now = time.monotonic()
                if abs(pos[0] - last[0]) > tol or abs(pos[1] - last[1]) > tol:
                    last, still_since, done_at = pos, now, None
                    if showing:
                        self.out.put(("hide", None))
                        showing = False
                    continue
                if not self.enabled:
                    continue
                recheck = showing and now - last_check > 1.5
                if (done_at is None and now - still_since >= delay) or recheck:
                    done_at, last_check = pos, now
                    if cfg["only_when_game_focused"] and not foreground_is_game(cfg["game_window_title"]):
                        continue
                    result = self.scan(sct, pos)
                    if result and result["item"] and self.inventory:
                        updated = self.inventory.note_hover(pos, result["item"]["name"],
                                                            result["tip"].quantity)
                        if updated:
                            self.out.put(("inventory", updated))
                    if (not result and cfg.get("inventory_total", True) and self.icon_library
                            and now - last_inv >= cfg.get("inventory_interval_s", 2.5)):
                        last_inv = now
                        self.scan_inventory(sct, pos)
                    if result:
                        key = (result["tip"].name, result["tip"].quantity)
                        if recheck and key == shown_key:
                            continue          # same tooltip still open: nothing to update
                        self.out.put(("show", result))
                        showing, shown_key = True, key
                        try:
                            lines = self.reader.details(result["tip"])
                        except Exception as e:
                            print("details failed:", e)
                            lines = []
                        self.out.put(("details", (result, lines)))
                    elif showing:
                        self.out.put(("hide", None))
                        showing, shown_key = False, None

    def scan_inventory(self, sct, pos):
        """Only called while no tooltip is open, so nothing covers the grid."""
        inv = self.inventory
        if inv.lib is not self.icon_library:
            inv.lib = self.icon_library
            inv.cache.clear()
        mon = next((m for m in sct.monitors[1:]
                    if m["left"] <= pos[0] < m["left"] + m["width"]
                    and m["top"] <= pos[1] < m["top"] + m["height"]), sct.monitors[1])
        t = time.perf_counter()
        img = np.ascontiguousarray(np.asarray(sct.grab(mon))[:, :, 2::-1])
        try:
            result = inv.scan(img, offset=(mon["left"], mon["top"]))
        except Exception as e:
            print("inventory scan failed:", e)
            return
        if self.cfg.get("debug"):
            print(f"inventory {(time.perf_counter() - t) * 1000:.0f} ms ->",
                  None if not result else (result["seen"], result["total"]))
        if result:
            self.out.put(("inventory", result))

    def scan(self, sct, pos):
        cfg = self.cfg
        mon = next((m for m in sct.monitors[1:]
                    if m["left"] <= pos[0] < m["left"] + m["width"]
                    and m["top"] <= pos[1] < m["top"] + m["height"]), sct.monitors[1])
        cx, cy = pos[0] - mon["left"], pos[1] - mon["top"]
        x0, y0, x1, y1 = crop_around(mon["width"], mon["height"], cx, cy, cfg)
        t = time.perf_counter()
        shot = sct.grab({"left": mon["left"] + x0, "top": mon["top"] + y0,
                         "width": x1 - x0, "height": y1 - y0})
        img = np.asarray(shot)[:, :, 2::-1]          # BGRA -> RGB
        scale = cfg["ocr_scale"]
        tip = self.reader.read(np.ascontiguousarray(downscale(img, scale)),
                               offset=(mon["left"] + x0, mon["top"] + y0),
                               scale=scale, cursor=pos)
        if cfg.get("debug"):
            print(f"scan {(time.perf_counter() - t) * 1000:.0f} ms -> {tip}")
        if not tip:
            return None
        item, score = self.book.find(tip.name, tip.category, tip.rarity)
        if item and (item.get("stack") or 1) <= 1:
            tip.quantity = 1          # non-stacking item: any number read was capacity/ammo
        drops = []
        if self.loot and self.loot.ok and cfg.get("drop_sources", True):
            try:
                drops = self.loot.where(item["name"] if item else tip.name,
                                        top=max(cfg.get("companion_drop_sources", 5),
                                                cfg.get("overlay_drop_sources", 1)))
            except Exception as e:
                print("drop lookup failed:", e)
        return dict(tip=tip, item=item, score=score, drops=drops,
                    quote=self.book.quote(item) if item else None,
                    screen=(mon["left"], mon["top"], mon["width"], mon["height"]))


def load_assets(book, scanner, events):
    """Makes sure item icons are on disk (downloading them once), then builds the
    icon library used to recognise inventory slots. Runs in the background."""
    data = os.path.join(HERE, "data")
    icon_dir = os.path.join(data, "icons")
    try:
        have = os.path.isdir(icon_dir) and len(os.listdir(icon_dir)) > 100
        if not book.has_icons or not have:
            events.put(("inv_status", "Downloading item list for inventory totals..."))
            items, base = fetch_items()
            save_items(items, base, data)
            book.reload()
            failed = download_icons(items, base, icon_dir, progress=lambda d, t: events.put(
                ("inv_status", f"Downloading item icons {d}/{t}...")))
            if failed:
                print(f"{failed} icons failed to download")
        events.put(("inv_status", "Preparing icons..."))
        lib = IconLibrary(icon_dir, book.items)
        scanner.icon_library = lib
        print(f"Icon library: {lib.items} items, {lib.count} distinct icons")
        events.put(("inv_status", "Open your inventory (no tooltip showing) to total it."))
    except Exception as e:
        print("Could not prepare inventory icons:", e)
        events.put(("inv_status", "Inventory totals unavailable: couldn't download item icons. "
                                  "Run Update Prices to retry."))


# ---------------------------------------------------------------- overlay window

BG, EDGE, TITLE, GOLD, DIM, GOOD = "#15120e", "#7d6b45", "#efe4c8", "#e2b857", "#a39a86", "#8fd18a"


class Overlay:
    def __init__(self, cfg):
        self.cfg = cfg
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", cfg["opacity"])
        self.root.configure(bg=EDGE)
        self.frame = tk.Frame(self.root, bg=BG, padx=12, pady=8)
        self.frame.pack(padx=1, pady=1)
        fs = cfg["font_size"]
        self._toast_token = None
        self.fonts = {"title": ("Georgia", fs + 1, "bold"), "big": ("Georgia", fs + 2, "bold"),
                      "body": ("Georgia", fs), "small": ("Georgia", fs - 2)}
        # Map it once off-screen so the real window exists, set its styles, then hide it.
        # After this it's shown/hidden with ShowWindow(SW_SHOWNOACTIVATE) so it never
        # takes keyboard focus away from the game.
        self.root.geometry("+-10000+-10000")
        self.root.deiconify()
        self.root.update()
        self.hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        self._make_click_through()
        user32.ShowWindow(self.hwnd, 0)

    def _make_click_through(self):
        hwnd = self.hwnd
        style = user32.GetWindowLongW(hwnd, -20)
        style |= 0x80000 | 0x20 | 0x80 | 0x08000000 | 0x8   # layered, transparent, toolwindow, noactivate, topmost
        user32.SetWindowLongW(hwnd, -20, style)
        try:
            user32.SetWindowDisplayAffinity(hwnd, 0x11)       # keep overlay out of our own screenshots
        except Exception:
            pass

    def _line(self, text, font, color):
        tk.Label(self.frame, text=text, font=self.fonts[font], fg=color, bg=BG,
                 anchor="w", justify="left").pack(anchor="w")

    def show(self, r):
        for w in self.frame.winfo_children():
            w.destroy()
        tip, item, q = r["tip"], r["item"], r["quote"]
        qty = tip.quantity
        name = item["name"] if item else tip.name
        self._line(name + (f"  ×{qty}" if qty > 1 else ""), "title", TITLE)
        if not item:
            self._line("Not in price list", "body", DIM)
            self._line("Run update_prices.bat if this is a new item", "small", DIM)
        elif q["average"] is None:
            self._line("No vendor value listed", "body", DIM)
        else:
            each = q["average"]
            label = "Avg vendor price" if q["vendors"] else "Vendor value"
            self._line(f"{label}:  {format_coins(each)}" + (" each" if qty > 1 else ""), "big", GOLD)
            if qty > 1 and self.cfg["show_stack_total"]:
                self._line(f"Stack of {qty}:  {format_coins(each * qty)}", "body", GOLD)
            if q["best_vendor"] and q["best_price"] > each * 1.02:
                self._line(f"Best: {q['best_vendor']}  {format_coins(q['best_price'])}", "body", GOOD)
            if self.cfg["show_all_vendors"]:
                for v, p in sorted(q["vendors"].items(), key=lambda kv: -kv[1]):
                    self._line(f"  {v}: {format_coins(p)}", "small", DIM)
        n = self.cfg.get("overlay_drop_sources", 1)
        if n > 0 and r.get("drops"):
            for d in r["drops"][:n]:
                self._line(f"Best drop: {d['label']}  {format_chance(d['per_open'])} per open",
                           "small", DIM)
        self.root.update_idletasks()
        w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
        sx, sy, sw, sh = r["screen"]
        x = int(tip.left - 14)
        above = int(tip.top - tip.line_h * 2.8 - h)     # just over the game's tooltip panel
        below = int(tip.bottom + tip.line_h * 4.5)      # under it (bottom edge is estimated)
        if self.cfg.get("overlay_position", "above") == "below":
            y = below if below + h < sy + sh - 10 else above
        else:
            y = above if above > sy + 4 else below
        x = max(sx + 4, min(x, sx + sw - w - 4))
        self.root.geometry(f"+{x}+{y}")
        self.root.update_idletasks()
        user32.ShowWindow(self.hwnd, 4)                    # SW_SHOWNOACTIVATE
        user32.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x0013)  # HWND_TOPMOST, no move/size/activate

    def hide(self):
        user32.ShowWindow(self.hwnd, 0)

    def toast(self, text, ms=2500):
        """Short status message, top-centre of the main screen."""
        for w in self.frame.winfo_children():
            w.destroy()
        self._line(text, "body", TITLE)
        self.root.update_idletasks()
        w = self.root.winfo_reqwidth()
        sw = user32.GetSystemMetrics(0)
        self.root.geometry(f"+{(sw - w) // 2}+{int(user32.GetSystemMetrics(1) * 0.08)}")
        self.root.update_idletasks()
        user32.ShowWindow(self.hwnd, 4)
        user32.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x0013)
        token = object()
        self._toast_token = token
        self.root.after(ms, lambda: self._toast_token is token and self.hide())


def main():
    cfg = load_config()
    book = PriceBook(cfg.get("vendor_multiplier", 1.0))
    print(f"Loaded {len(book.items)} items (prices from {book.fetched}), "
          f"{len(book.vendor)} items with your own vendor prices.")
    events = queue.Queue()
    overlay = Overlay(cfg)
    companion = None
    loot = LootIndex(cfg.get("drop_sources_hide", ["TEST", "Shop_Med_A01"]),
                     cfg.get("drop_sources_confirmed_only", True))
    if cfg.get("companion_window", True):
        companion = Companion(overlay.root, cfg, os.path.join(HERE, "window_state.json"),
                              on_toggle=lambda: events.put(("hotkey", "toggle")),
                              on_reload=lambda: events.put(("hotkey", "reload")),
                              on_quit=lambda: events.put(("hotkey", "quit")),
                              book=book, loot=loot)
    scanner = Scanner(cfg, book, events, loot)
    scanner.start()
    if cfg.get("inventory_total", True) or not book.items:
        threading.Thread(target=load_assets, args=(book, scanner, events), daemon=True).start()
    threading.Thread(target=hotkey_thread, args=(cfg["toggle_hotkey"], events), daemon=True).start()

    def pump():
        try:
            while True:
                kind, data = events.get_nowait()
                if kind == "show":
                    overlay._toast_token = None
                    if cfg.get("show_overlay", True):
                        overlay.show(data)
                    if companion:
                        companion.show_item(data)
                elif kind == "inventory":
                    if companion:
                        companion.show_inventory(data)
                elif kind == "inv_status":
                    if companion:
                        companion.set_inventory_status(data)
                elif kind == "details":
                    if companion:
                        companion.show_details(*data)
                elif kind == "ready":
                    overlay.toast("HUNGER Price Overlay ready  -  F8 on/off  ·  Ctrl+Shift+F8 quit", 5000)
                    if companion:
                        companion.set_status(f"Ready  ·  {len(book.items)} items", scanner.enabled)
                elif kind == "toast":
                    overlay.toast(*data)
                elif kind == "hide":
                    overlay.hide()
                elif kind == "hotkey":
                    if data == "toggle":
                        scanner.enabled = not scanner.enabled
                        overlay.hide()
                        print("Overlay", "ON" if scanner.enabled else "OFF")
                        overlay.toast("Price overlay " + ("ON" if scanner.enabled else "OFF"), 1500)
                        if companion:
                            companion.set_status("Scanning" if scanner.enabled else "Paused (F8)",
                                                 scanner.enabled)
                    elif data == "reload":
                        book.reload()
                        loot.reload()
                        if scanner.inventory:
                            scanner.inventory.cache.clear()
                        print(f"Reloaded prices ({len(book.vendor)} items with vendor prices).")
                        overlay.toast(f"Prices reloaded ({len(book.items)} items)", 2000)
                        if companion:
                            companion.set_status(f"Prices reloaded  ·  {len(book.items)} items")
                    elif data == "quit":
                        overlay.root.destroy()
                        return
        except queue.Empty:
            pass
        overlay.root.after(30, pump)

    overlay.root.after(30, pump)
    try:
        overlay.root.mainloop()
    except KeyboardInterrupt:
        pass
    os._exit(0)


if __name__ == "__main__":
    if sys.platform != "win32":
        sys.exit("This overlay runs on Windows. Use test_screenshot.py to test OCR elsewhere.")
    main()
