# HUNGER Price Overlay

Hover an item in HUNGER and a small panel appears above its tooltip showing what it's worth,
the total for the stack, and (if you've recorded them) which vendor pays the most.

It works only by looking at the screen: it takes a screenshot around your mouse, reads the
tooltip with OCR (text recognition, which runs offline) and looks the name up in a price list. It never reads or
changes the game's memory or files.

> **Unofficial tool. Use at your own risk.**
> This is a fan-made tool. It is not affiliated with or endorsed by GOOD FUN CORP,
> MetaForge or HUNGER Companion, and GOOD FUN CORP has not approved it.
> HUNGER's EULA is broad: it forbids using "any program, script, macro, or client-side hack"
> to cheat (clause 18.1) and combining third-party software or add-ons with the game
> (clause 4.2.5), and breaches can lead to account suspension or termination. This app only
> reads the screen and draws its own window, but GOOD FUN CORP decides how its terms apply,
> not us. HUNGER also uses Easy Anti-Cheat. By using this app you accept any risk to your
> account. Read the EULA yourself: https://store.steampowered.com/eula/1752080_eula_0

## Download (easiest)

1. Go to the [Releases](../../releases) page and download
   **HUNGER-Price-Overlay-Windows.zip** from the newest release.
2. Unzip it anywhere and double-click **HUNGER Price Overlay.exe**.
3. **First run:** the app downloads the item list and item icons from MetaForge
   (a few MB, needs internet). Prices appear once that finishes, usually within a minute.
4. Windows may show "Windows protected your PC" because the .exe isn't code-signed.
   Click **More info**, then **Run anyway**. If you'd rather not, build it yourself
   from the source code (below); it's the same app.
5. In HUNGER, set the display mode to **Borderless / Windowed fullscreen** and hover an item.

## Build it yourself (Windows)

1. Install **Python 3.12** from https://www.python.org/downloads/ and tick
   **"Add python.exe to PATH"** in the installer. (Only needed to build; the finished
   .exe doesn't need it.)
2. Double-click **build_exe.bat**. It takes a few minutes the first time, then opens the
   finished folder `dist\HUNGER Price Overlay`.
3. Double-click **HUNGER Price Overlay.exe**. A "ready" message appears at the top of the
   screen after a few seconds. There's no console window; messages go to `overlay.log`.
   You can move that folder anywhere and make a desktop shortcut to the .exe.
4. In HUNGER, set the display mode to **Borderless / Windowed fullscreen**.
   Overlays can't draw over exclusive fullscreen.
5. Hover an item. The panel appears after about a fifth of a second.

Prefer not to build? **run.bat** runs it straight from Python with a console window.

## Stats window

A small window opens on your **second monitor** (top-right corner) and shows the last item you
scanned:

- **Name**, in its rarity colour, plus rarity, category and how many it stacks to
- **Price**: value each, your stack's total, a full stack's total, and every vendor price
  you've recorded (the best one highlighted)
- **Stats**: the tooltip's text read from the game (description, effects like
  "Quickly restores + 25 · single use")
- **Recent**: your last few items; click one to show it again

- **Inventory**: the total vendor value of everything in your ITEMS grid (see below)

The window has two tabs. **Live** shows what you hover in game (above). **Search** lets you
look up any item without having it: type part of its name (typos are fine), pick it from the
list (click, or Enter for the first match) and see its price, the ten best places to find
it, and its full item info: description, stats (damage, magazine, reload, armour...),
what it's crafted from, which recipes use it, which traders sell it and which quests need or
give it. That info comes from MetaForge (metaforge.app): the first time you look an item up
it's downloaded in the background (needs internet) and kept in `data\details` for a week. Hovering items in game keeps updating the Live tab while you're on Search.

It has buttons to turn the overlay on/off and reload prices. Closing it quits the app. Move or
resize it and it reopens in the same place next time. With only one monitor it opens on that
monitor (put the game in windowed mode to see both, or set `companion_always_on_top`).

## Where to find an item

When you hover an item, the overlay adds a **Best drop** line, and the stats window gets a
**Where to find** section listing the five best containers or enemies for it. Each shows the
chance of getting **at least one** from a single container opened or enemy killed, which
accounts for how many items that source gives (shown in brackets).

**This feature needs a data file that is not included.** The drop chances come from
`data\hunger_loot_rates.json`, which was calculated from HUNGER's own loot tables. Because
that data was taken from the game files, it is not distributed with this app. Without the
file the app runs normally and simply leaves out the Best drop line and the Where to find
section. If you have your own copy, put it in the `data` folder next to the app and press
Ctrl+F8 (or restart). It needs updating after game patches that change loot.
Crafted, quest and vendor-only items show "Not in any loot table".

Container names are the ones players see. Each internal loot source was matched to
hunger-companion.com's container pages (same items, same odds, same items per search).
Where several containers share one loot source they're listed together, e.g.
"Corpse / Pile of Dirt". The game files also define about 20 sources that no container on
the maps uses (sewing boxes, military chests...); they're left out unless you set
`drop_sources_confirmed_only` to `false`.

| Setting | Does |
|---|---|
| `drop_sources` | `false` turns the feature off |
| `overlay_drop_sources` | Best-drop lines on the hover panel (0 = none) |
| `companion_drop_sources` | Lines in the stats window's Where to find section |
| `drop_sources_hide` | Internal source names to leave out |
| `drop_sources_confirmed_only` | `true` = only containers found on the maps, plus enemies |

## Inventory total

Open your inventory and rest the mouse somewhere that **isn't** over an item (so no tooltip
covers the grid). Every couple of seconds the app reads the ITEMS grid and shows the total
in the stats window, with the most valuable stacks listed.

How it works: it finds the "ITEMS 3/21" header, recognises each slot's picture by comparing
it with MetaForge's item icons, reads the stack count in the slot's corner, and adds up the
values. The first time you start the app it downloads the item icons (a few MB, once) into
`data\icons`.

- **"?" next to an item** means it isn't sure. Some items share one picture but have different
  prices (all recipes look alike, for example). **Hover the item once**: the tooltip tells the
  app exactly what's in that slot, and the total updates.
- **"×?"** means the stack count couldn't be read (the game's italic digits sometimes defeat
  the OCR). Hovering the item gives the exact count.
- Whatever you hover is remembered for that slot until the slot's contents change.
- "≈" before the total means at least one slot is unsure.
- It only totals the ITEMS grid, not equipped gear, stowed weapons or your stash.
- The grid position was measured at 2560×1440. If totals never appear at another resolution,
  send a screenshot so the offsets in `config.json` (`inventory_grid_offset`) can be adjusted.

| Key | Does |
|---|---|
| F8 | Turn the overlay on/off |
| Ctrl+F8 | Reload prices (after editing vendor_prices.csv or updating) |
| Ctrl+Shift+F8 | Quit (closing the console window also quits) |

## Where the prices come from

`data/items.json` holds every item and its value from MetaForge's HUNGER database
(https://metaforge.app/hunger/database). It isn't included in this repository: the app
downloads it the first time it starts. Values are in copper (100c = 1s, 100s = 1g).
Run **Update Prices.exe** (in the app folder) or update_prices.bat after a game patch to refresh the list and any new item icons.

**Check this once in game:** sell something at a vendor and compare it to the overlay.
MetaForge publishes one value per item, and no site I found lists what each vendor pays.
If vendors pay a fixed share of that value (say 60%), set `"vendor_multiplier": 0.6`
in `config.json`.

### Per-vendor prices

Vendors specialise, and your reputation with each one changes their prices. When you see a
better offer, add it to **vendor_prices.csv**:

```
item,vendor,price
Basic Ampoule,Doctor Lucien Moreau,1s 70c
Basic Ampoule,Piro,1s 40c
```

When an item has rows there, the overlay shows the average of those prices, plus
**Best: Doctor Lucien Moreau 1s 70c** when one vendor pays clearly more. Press Ctrl+F8 to reload the file.

## Settings (config.json)

| Setting | Meaning |
|---|---|
| `vendor_multiplier` | Scales every MetaForge value (see above) |
| `hover_delay_ms` | How long the mouse must rest before it reads (default 180) |
| `only_when_game_focused` | Only scan while HUNGER is the active window |
| `game_window_title` | Text matched against the game's window title or .exe name |
| `companion_window` | Show the stats window (`true`/`false`) |
| `companion_monitor` | `"auto"` = first non-main monitor, or a number (1 = leftmost) |
| `companion_always_on_top` | Keep the stats window above other windows |
| `companion_font_size` | Text size in the stats window |
| `inventory_total` | Turn the inventory total on/off |
| `inventory_interval_s` | How often (seconds) the grid is re-read while it's open |
| `inventory_min_score` | How closely a slot must match an icon to count as sure (0–1) |
| `show_overlay` | Set `false` to only use the stats window, with no panel over the game |
| `overlay_position` | `above` (default) or `below` the game's tooltip |
| `show_all_vendors` | List every vendor price you've recorded, not just the best |
| `font_size`, `opacity` | Look of the panel |
| `ocr_scale` | Lower = faster, higher = more accurate (0.6 works at 1440p; try 0.8–1.0 at 1080p) |
| `region_side/up/down` | Size of the screen area read around the mouse, as a share of screen height |
| `debug` | Print each scan's timing and what was read |

## Troubleshooting

- **Nothing appears:** check the console says "Ready". Set `"debug": true` to see what it
  reads. If the game isn't recognised as focused, set `"only_when_game_focused": false`.
- **Wrong or missing item:** run update_prices.bat. If it still misreads, save a screenshot
  while hovering and run
  `.venv\Scripts\python.exe test_screenshot.py yourshot.png --cursor X Y`
  (X Y = where the mouse was) to see exactly what OCR reads.
- **1080p or 4K:** raise `ocr_scale` to 0.8–1.0 at 1080p if names misread.
- **Windows SmartScreen warns about the .exe:** it's unsigned because you built it yourself. Click "More info" then "Run anyway".
- **Antivirus flags it:** PyInstaller apps sometimes trigger false positives. Add an exception for the folder, or use run.bat instead.

## Files

- `main.py`: the overlay (mouse watching, screenshot, panel window, hotkeys)
- `reader.py`: finds and reads the tooltip text
- `companion.py`: the stats window
- `inventory.py`, `icons.py`: the inventory total and icon recognition
- `datafetch.py`: downloads the item list and icons from MetaForge
- `prices.py`: price list, name matching and coin formatting
- `update_prices.py`: refreshes `data/items.json` from MetaForge
- `test_screenshot.py`: tests the reader on saved screenshots

## Credits

- Item values, icons and item details: MetaForge's HUNGER database
  (https://metaforge.app/hunger), downloaded by the app at run time.
- Drop chances (optional, data file not included): calculated from HUNGER's own loot tables.
  Container names matched using HUNGER Companion (https://hunger-companion.com).
- `data/words.txt.gz` (used to fix words OCR runs together) comes from the
  wordninja project by Derek Anderson, MIT licence. See THIRD_PARTY_NOTICES.md.

## Making a release (maintainers)

Push a version tag (for example `git tag v1.0.0` then `git push origin v1.0.0`). GitHub
Actions builds the Windows app and attaches **HUNGER-Price-Overlay-Windows.zip** to a new
release. You can also start the build by hand from the Actions tab.

## License

MIT, see LICENSE. HUNGER and its content belong to GOOD FUN CORP.
