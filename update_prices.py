"""Refresh data/items.json and the item icons from MetaForge's HUNGER item database.

Run this after a game patch (or double-click Update Prices.exe / update_prices.bat).
The old price list is kept as data/items.backup.json.
"""
import os
import sys

from datafetch import download_icons, fetch_items, save_items

HERE = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, "data")


def main():
    print("Downloading the item list from MetaForge ...")
    try:
        items, base = fetch_items()
    except Exception as e:
        sys.exit(f"Download failed: {e}\nYour current price list was left unchanged.")
    save_items(items, base, DATA)
    print(f"Saved {len(items)} items.")
    print("Checking item icons (used to recognise your inventory) ...")
    failed = download_icons(items, base, os.path.join(DATA, "icons"),
                            progress=lambda d, t: print(f"  {d}/{t} icons"))
    if failed:
        print(f"{failed} icons could not be downloaded; run this again later to retry.")
    print("Done. Press Ctrl+F8 in the overlay (or restart it) to load the new prices.")


if __name__ == "__main__":
    try:
        main()
    finally:
        if getattr(sys, "frozen", False):
            input("\nPress Enter to close.")
