"""Where items drop: reads data/hunger_loot_rates.json (extracted from the game's loot
tables) and answers "which containers or enemies give this item, and how likely?"."""
import json
import os
import re
import sys

from prices import norm

HERE = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
        else os.path.dirname(os.path.abspath(__file__)))
LOOT_FILE = os.path.join(HERE, "data", "hunger_loot_rates.json")

# Internal loot-source name -> the container players see, matched against
# hunger-companion.com's container pages (same items, same odds, same items per search).
# Several in-game containers can share one internal loot source.
CONTAINERS = {
    "Chest_Global_Small": "Small Chest / Coffin / Stool Drawer",
    "Chest_Global_Medium": "Chest",
    "Chest_Global_Large": "Large Chest",
    "Chest_Valuable_Small": "Small Strongbox",
    "Chest_Valuable_Medium": "Strongbox",
    "Chest_Valuable_Large": "Large Strongbox",
    "Civilian_Small": "Cupboard / Wardrobe",
    "Civilian_Medium": "Trunk / Cupboard",
    "CivilianDresser_Small": "Cupboard / Sideboard",
    "CivilianDresser_Medium": "Old Cabinet",
    "CivilianCupboard_Small": "Top Drawer / Sideboard",
    "CivilianCupboardDresser_Small": "Cabinet",
    "HighClassCiv_Small": "Cabinet / Cupboard / Sideboard / Wardrobe",
    "ChinawareCupboard_Small": "Wall Cabinet",
    "Corpse_Peasant": "Corpse / Pile of Dirt",
    "Corpse_Gavroche": "Jean Paul Gavroche",
    "OakBarrel": "Oak Barrel",
    "Sack_Flour": "Flour Sack",
    "Basket_Small": "Basket (small)",
    "Basket_Medium": "Basket",
    "Basket_Large": "Basket (large)",
    "Nest": "Nest",
    "KindlingPile": "Kindling Pile",
    "AshPile": "Pile of Ash",
    "Stove": "Old Stove",
    "ChickenCoop": "Chicken Coop",
    "Beehive": "Beehive",
    "Latrine": "Latrine",
    "Grave_Large": "Stone Grave",
    "Old_Cairn": "Old Cairn",
    "OldBucket": "Old Bucket",
    "Generic_Global_Medium": "Horn Case / Rotten Stump",
    "Distillery_Small": "Large Distillery / Beer Barrel / Sealed Brass Jug",
    "Amphora": "Large Amphora / Leather Bag",
    "Ammo_Small": "Old Cartridge Case",
    "Ammo_Medium": "Munitions Crate",
    "Ammo_Large": "Munitions Crate (large)",
    "Armor_Medium": "Armour Chest",
    "Armor_UREL": "Reinforced Armour Chest",
    "Armor_Gold": "Imperial Armoury",
    "Weapon_Melee": "Melee Weapon Chest",
    "Weapon_Melee_REL": "Reinforced Melee Weapon Chest",
    "Weapon_Ranged": "Ranged Weapon Chest",
    "Weapon_Ranged_REL": "Reinforced Ranged Weapon Chest",
    "Weapon_ImperialArsenal": "Imperial Arsenal",
    "BullionBox": "Bullion Box / Jewellery Box",
    "ValuablesBox": "Jewellery Box (opium box)",
    "OpiumBox": "Jacque's Medicinals",
    "Medical_Medium": "Medical Chest / Physician Bag",
    "Medical_UREL_Medium": "Physician's Cabinet",
    "ToolingBin": "Tooling Bin",
    "Blacksmith_Medium": "Smithing Chest",
    "Workbench_Small": "Workbench Drawer",
    "SlopBin": "Slop Bin",
    "TinkerCase": "Tinker's Case",
    "PowderLocker": "Powder Locker",
    "MannequinTrunk": "Tailor's Trunk",
    "Clothes": "Jacket",
    "Ledger": "Ledger Desk",
    "MissivesCabinet": "Missives Cabinet",
    "Saddlebag": "Saddle Bag",
    "Dungeon_M01": "Bishop's Crypt",
    "Dungeon_M02": "Bloodbox",
    "Dungeon_M03": "Ambrose's Tithe",
    "FargothStump": "Fargot's Hiding Place",
}

# Enemies (loot on death).
ENEMIES = {
    "Hunger_Biter": "Biter",
    "Hunger_Biter_Elite": "Biter (Elite)",
    "Hunger_Brute": "Brute",
    "Hunger_Brute_Elite": "Brute (Elite)",
    "Hunger_Shambler": "Shambler",
    "Hunger_Shambler_Elite": "Shambler (Elite)",
    "Hunger_Dreg": "Dreg",
    "Hunger_Dreg_Elite": "Dreg (Elite)",
    "Hunger_Dreg_Military": "Military Dreg",
    "Hunger_Dreg_Voltigeur": "Voltigeur Dreg",
    "Hunger_Waif": "Waif",
    "Hunger_Bloat": "Bloat",
    "Hunger_Howler": "Howler",
    "Hunger_Womb": "Womb",
    "Hunger_Ash": "Ash creature",
    "Hunger_MimeUnique": "Mime (unique Dreg)",
    "Hunger_DregMimeUnique": "Mime (unique Dreg)",
    "Hunger_DregFarmerUnique": "Farmer (unique Dreg)",
    "MedicalPhysicianDreg": "Physician Dreg",
    "M02_Boss": "Jacques Folly boss",
}
FRIENDLY_NAMES = {**CONTAINERS, **ENEMIES}


def pretty(source):
    if source in FRIENDLY_NAMES:
        return FRIENDLY_NAMES[source]
    parts = source.replace("Hunger_", "").replace("HighClassCiv", "Wealthy Home").split("_")
    size = parts.pop() if parts and parts[-1] in ("Small", "Medium", "Large") else None
    words = " ".join(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", p) for p in parts)
    return f"{words} ({size})" if size else words


def chance_per_open(p, lo, hi):
    """At least one hit in n draws, n equally likely to be any whole number lo..hi."""
    ns = range(lo, hi + 1)
    return sum(1 - (1 - p) ** n for n in ns) / len(ns)


class LootIndex:
    def __init__(self, hide=(), confirmed_only=True):
        """confirmed_only: skip loot sources that don't match any container placed on
        the maps (they exist in the game files but nobody has found them in game)."""
        self.hide = set(hide)
        self.confirmed_only = confirmed_only
        self.ok = False
        self.reload()

    def reload(self):
        self.pools_for, self.tables, self.sources, self.ok = {}, {}, {}, False
        self.names = {}          # norm(name) -> display name
        try:
            with open(LOOT_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print("Loot data not loaded:", e)
            return
        chance = {}
        for pool, p in data["pools"].items():
            for it in p["items"]:
                if it["id"]:
                    k = (pool, norm(it["item"]))
                    self.names.setdefault(k[1], it["item"])
                    chance[k] = chance.get(k, 0) + it["chance"]
        for (pool, key), c in chance.items():
            self.pools_for.setdefault(key, []).append((pool, c))
        self.tables, self.sources = data["loot_tables"], data["sources"]
        self.ok = True
        print(f"Loot data: {len(self.pools_for)} items, {len(self.sources)} sources")

    def where(self, item_name, top=5):
        """Best sources for an item, highest chance per opening first."""
        pools = dict(self.pools_for.get(norm(item_name or ""), []))
        if not pools:
            return []
        best = {}
        for src, s in self.sources.items():
            if src in self.hide or (self.confirmed_only and src not in FRIENDLY_NAMES):
                continue
            table = self.tables.get(s["loot_table"])
            if not table:
                continue
            p = sum(e["share"] * pools[e["pool"]] for e in table["pools"] if e["pool"] in pools)
            if p <= 0:
                continue
            row = dict(source=src, label=pretty(src), per_draw=p,
                       per_open=chance_per_open(p, s["min_items"], s["max_items"]),
                       items=(s["min_items"], s["max_items"]))
            # several internal sources can share a player-facing name: keep the best
            if row["label"] not in best or row["per_open"] > best[row["label"]]["per_open"]:
                best[row["label"]] = row
        return sorted(best.values(), key=lambda r: -r["per_open"])[:top]


def format_chance(p):
    pct = p * 100
    if pct >= 10:
        return f"{pct:.0f}%"
    if pct >= 1:
        return f"{pct:.1f}%"
    if pct >= 0.01:
        return f"{pct:.2f}%"
    return "<0.01%"
