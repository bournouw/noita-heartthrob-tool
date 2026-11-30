"""Perk, spell and enemy progress, read the same way the game tracks it.

- Spells: data/scripts/gun/gun_actions.lua; seen when the persistent flag
  action_<id> exists. Some spells only spawn after a card_unlocked_* flag.
- Perks: data/scripts/perks/perk_list.lua; picked when perk_picked_<id> exists.
- Enemies: data/ui_gfx/animal_icons/_list.txt (the game's progress list); counted
  as killed when the save's stats show at least one death of that creature.
"""
import csv
import os
import re
from collections import Counter
from urllib.parse import quote, unquote

from PIL import Image, ImageEnhance

from noita_assets import Wak
from save_cache import SaveSnapshot

SPELL_TYPES = [
    ("ACTION_TYPE_PROJECTILE", "Projectile", "projectile"),
    ("ACTION_TYPE_STATIC_PROJECTILE", "Static projectile", "static_projectile"),
    ("ACTION_TYPE_MODIFIER", "Projectile modifier", "modifier"),
    ("ACTION_TYPE_DRAW_MANY", "Multicast", "draw_many"),
    ("ACTION_TYPE_MATERIAL", "Material", "material"),
    ("ACTION_TYPE_OTHER", "Other", "other"),
    ("ACTION_TYPE_UTILITY", "Utility", "utility"),
    ("ACTION_TYPE_PASSIVE", "Passive", "passive"),
]

# How each card_unlocked_* flag is earned, taken from the game scripts that set it.
UNLOCK_HINTS = {
    "card_unlocked_duplicate": "Defeat Ylialkemisti, the Abandoned Laboratory miniboss.",
    "card_unlocked_pyramid": "Defeat Kolmisilmän Koipi, the Pyramid miniboss.",
    "card_unlocked_rain": "Defeat Sauvojen tuntija, the miniboss in the chasm next to the lava lake.",
    "card_unlocked_polymorph": "Defeat Tapion vasalli, the deer boss.",
    "card_unlocked_mestari": "Defeat Mestarien mestari in the Wizards' Den.",
    "card_unlocked_homing_wand": "Kill Mestarien mestari by drowning it in swamp.",
    "card_unlocked_maggot": "Defeat Limatoukka, the Buried Skull miniboss.",
    "card_unlocked_dragon": "Defeat Suomuhauki, the dragon.",
    "card_unlocked_alchemy": "Open the Dark Chest (charge a Crystal Key with the secret Huilu and Kantele songs).",
    "card_unlocked_musicbox": "Open the Coral Chest (charge a Crystal Key at all 4 Music Machines).",
    "card_unlocked_everything": "Open the Steel Chest beyond the Summon Portal (The End Of Everything).",
    "card_unlocked_fish": "Convert an item at the forge in the Hiisi Base.",
    "card_unlocked_piss": "Use the outhouse (huussi).",
    "card_unlocked_destruction": "Bring all 5 Essences to the Moon (Drunk Moon secret).",
    "card_unlocked_divide": "Step into the Avarice Diamond while cursed with Greed.",
    "card_unlocked_nukegiga": "Bring Kauhuhirviö to the Avarice Diamond near The Tower.",
    "card_unlocked_bomb_holy_giga": "Bring Toveri to the Avarice Diamond near The Tower.",
    "card_unlocked_cessation": "Complete the material puzzle in the barren temple.",
    "card_unlocked_touch_grass": "Open the chest of darkness.",
    "card_unlocked_sea_mimic": "Solve the potion-mimic puzzle.",
    "card_unlocked_black_hole": "Part of the New Sun / Dark Sun secrets (see the wiki).",
}

# Creatures whose kills the game credits through another entity. Breaking a ghost crystal logs a kill
# of its Houre (data/scripts/buildings/ghost_crystal_death.lua), but the readable per-run kill lists
# record the crystal, not the Houre.
KILL_PROXIES = {"ghost": "ghost_crystal"}

# Bosses whose deaths are not always logged in stats; their pillar flag proves the kill.
BOSS_FLAGS = {
    "boss_centipede": "boss_centipede", "boss_limbs": "miniboss_limbs", "boss_dragon": "miniboss_dragon",
    "boss_ghost": "miniboss_ghost", "boss_pit": "miniboss_pit", "boss_alchemist": "miniboss_alchemist",
    "boss_robot": "miniboss_robot", "boss_wizard": "miniboss_wizard", "boss_meat": "miniboss_meat",
    "maggot_tiny": "miniboss_maggot", "fish_giga": "miniboss_fish", "islandspirit": "miniboss_islandspirit",
    "gate_monster_a": "miniboss_gate_monsters", "gate_monster_b": "miniboss_gate_monsters",
    "gate_monster_c": "miniboss_gate_monsters", "gate_monster_d": "miniboss_gate_monsters",
}


try:   # how to obtain special spells, paraphrased from noita.wiki.gg: id -> (text, page, confidence)
    from spell_wiki import SPELL_OBTAIN
except ImportError:
    SPELL_OBTAIN = {}

DAMAGE_TABLE_MARK = "[[damage]]"

# Game icons for each damage type (the 7x7 spell-tooltip icons, status icons where there is none)
DAMAGE_ICONS = {k: f"data/ui_gfx/inventory/icon_damage_{k}.png" for k in
                ("melee", "projectile", "explosion", "electricity", "fire", "drill", "slice", "ice",
                 "healing", "holy", "curse")}
DAMAGE_ICONS.update({"radioactive": "data/ui_gfx/status_indicators/radioactive.png",
                     "poison": "data/ui_gfx/status_indicators/poisoned.png"})


def heat_color(t):
    """0..1 -> green, yellow, red (heatmap colours)."""
    t = max(0.0, min(1.0, t))
    stops = [(0.0, (60, 190, 80)), (0.5, (235, 210, 60)), (1.0, (225, 55, 45))]
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t <= t1:
            k = (t - t0) / (t1 - t0)
            return tuple(int(c0[i] + (c1[i] - c0[i]) * k) for i in range(3))
    return stops[-1][1]


def _strip_lua_comments(t):
    t = re.sub(r"--\[(=*)\[.*?\]\1\]", "", t, flags=re.S)
    return re.sub(r"--[^\n]*", "", t)


def _lua_entries(text):
    t = _strip_lua_comments(text)
    starts = list(re.finditer(r'^\t\tid\s*=\s*"([A-Za-z0-9_]+)"', t, re.M))
    out = []
    for i, m in enumerate(starts):
        seg = t[m.start(): starts[i + 1].start() if i + 1 < len(starts) else len(t)]
        fields = dict(re.findall(r'^\t\t(\w+)\s*=\s*"([^"\n]*)"', seg, re.M))
        fields.update({k: v for k, v in re.findall(r'^\t\t(\w+)\s*=\s*([A-Za-z_][\w.]*|-?[\d.]+)\s*,', seg, re.M)
                       if k not in fields})
        fields["id"] = m.group(1)
        out.append(fields)
    return out


def _parse_tiers(levels_s, probs_s):
    if not levels_s or not probs_s:
        return []
    try:
        levels = [int(v) for v in levels_s.split(",") if v.strip()]
        probs = [float(v) for v in probs_s.split(",") if v.strip()]
    except ValueError:
        return []
    return [(lv, p) for lv, p in zip(levels, probs) if p > 0]


def _spawns(prob):
    """True if the spell can appear in normal wands / shops (any non-zero probability)."""
    if not prob:
        return False
    try:
        return any(float(v) > 0 for v in prob.split(",") if v.strip())
    except ValueError:
        return True


def _make_ghost(img):
    g = ImageEnhance.Brightness(img.convert("LA").convert("RGBA")).enhance(0.45)
    g.putalpha(img.getchannel("A").point(lambda v: v * 55 // 100))
    return g


class Item:
    __slots__ = ("kind", "key", "name", "desc", "icon", "bg", "group", "flag", "req_flag", "extra")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


class Catalog:
    def __init__(self, install, wak=None, translations=None):
        self.wak = wak if wak is not None else Wak(os.path.join(install, "data", "data.wak"))
        self._owns_wak = wak is None
        self.tr = translations if translations is not None else self._translations(install)
        self._icons = {}
        self._dim_bgs = {}
        self._ghost_icons = {}
        self._script_texts = {}
        self._animal_paths = self._index_animal_paths()
        self.spells = self._spells()
        self.perks = self._perks()
        self.enemies = self._enemies()
        self._spell_by_id = {s.key: s for s in self.spells}
        self._perk_by_id = {p.key: p for p in self.perks}
        self.slot = self._img("data/ui_gfx/inventory/full_inventory_box.png")
        self.wand_biomes, self.enemy_biomes = self._biome_index()
        self._enemy_stats = {}
        self._orb_sprites = None

    def close(self):
        if self._owns_wak:
            self.wak.close()

    # -------------------------------------------------- loading
    @staticmethod
    def _translations(install):
        tr = {}
        path = os.path.join(install, "data", "translations", "common.csv")
        try:
            with open(path, encoding="utf-8", newline="") as f:
                for row in csv.reader(f):
                    if len(row) > 1 and row[0]:
                        tr[row[0]] = row[1].replace("\\n", " ")
        except OSError:
            pass
        return tr

    def _index_animal_paths(self):
        paths = {}
        prefix = "data/entities/animals/"
        for p in self.wak.index:
            if p.startswith(prefix) and p.endswith(".xml"):
                stem = p.rsplit("/", 1)[-1][:-4]
                # prefer direct data/entities/animals/<key>.xml over nested subdirectories
                if stem not in paths or p == f"{prefix}{stem}.xml":
                    paths[stem] = p
        return paths

    def t(self, key, fallback=""):
        if not key:
            return fallback
        return self.tr.get(key.lstrip("$"), fallback or key.lstrip("$"))

    def material_name(self, mat_id):
        """Readable material name from common.csv (falling back to prettified ID)."""
        name = self.tr.get("mat_" + mat_id, "")
        if name:
            return name
        return mat_id.replace("_", " ").capitalize()

    def _img(self, path):
        if path not in self._icons:
            try:
                self._icons[path] = self.wak.image(path)
            except (KeyError, OSError):
                self._icons[path] = None
        return self._icons[path]

    def _spells(self):
        entries = _lua_entries(self.wak.read("data/scripts/gun/gun_actions.lua").decode("utf-8", "replace"))
        order = {t[0]: i for i, t in enumerate(SPELL_TYPES)}
        label = {t[0]: t[1] for t in SPELL_TYPES}
        bgs = {t[0]: f"data/ui_gfx/inventory/item_bg_{t[2]}.png" for t in SPELL_TYPES}
        items = []
        for e in entries:
            typ = e.get("type", "ACTION_TYPE_OTHER")
            levels = e.get("spawn_level", "")
            probs = e.get("spawn_probability", "")
            items.append(Item(kind="spell", key=e["id"], name=self.t(e.get("name"), e["id"]),
                              desc=self.t(e.get("description")), icon=e.get("sprite"), bg=bgs.get(typ),
                              group=label.get(typ, "Other"), flag="action_" + e["id"].lower(),
                              req_flag=e.get("spawn_requires_flag"),
                              extra={"order": order.get(typ, 99), "natural": _spawns(probs),
                                     "type": typ, "levels": levels, "probs": probs,
                                     "tiers": _parse_tiers(levels, probs),
                                     "mana": e.get("mana"),
                                     "uses": e.get("max_uses"), "price": e.get("price")}))
        # keep the game's own list order (gun_actions.lua), as the in-game progress menu lists spells;
        # the type is still shown per spell, but the grid isn't split by type
        for it in items:
            it.extra["grid_group"] = "Spells"
        return items

    def _perks(self):
        entries = _lua_entries(self.wak.read("data/scripts/perks/perk_list.lua").decode("utf-8", "replace"))
        return [Item(kind="perk", key=e["id"], name=self.t(e.get("ui_name"), e["id"]),
                     desc=self.t(e.get("ui_description")), icon=e.get("ui_icon"),
                     group="Perks", flag="perk_picked_" + e["id"].lower(),
                     extra={"pool": e.get("not_in_default_perk_pool") != "true",
                            "stackable": e.get("stackable") == "STACKABLE_YES",
                            "stack_rare": e.get("stackable_is_rare") == "true",
                            "max": e.get("max_in_perk_pool")})
                for e in entries]

    def _enemies(self):
        raw = self.wak.read("data/ui_gfx/animal_icons/_list.txt").decode("utf-8", "replace")
        names = [n.strip() for n in re.split(r"[,\r\n]+", raw) if n.strip()]
        seen, items = set(), []
        for n in names:
            if n in seen:
                continue
            seen.add(n)
            items.append(Item(kind="enemy", key=n, name=self.t("animal_" + n, n), desc="",
                              icon=f"data/ui_gfx/animal_icons/{n}.png", group="Creatures"))
        return items

    # -------------------------------------------------- where things spawn
    def biome_name(self, script):
        """Player-facing biome name from the game's translations, or '' for internal sub-areas."""
        name = self.tr.get("biome_" + script, "")
        return name[:1].upper() + name[1:]

    def _biome_index(self):
        """From the biome scripts: wand levels each biome spawns, and which creatures it spawns."""
        wand_biomes, enemy_biomes = {}, {}
        for path in self.wak.index:
            if not (path.startswith("data/scripts/biomes/") and path.endswith(".lua")) or path.count("/") != 3:
                continue
            script = path.rsplit("/", 1)[1][:-4]
            try:
                text = _strip_lua_comments(self.wak.read(path).decode("utf-8", "replace"))
            except KeyError:
                continue
            self._script_texts[path] = text
            name = self.biome_name(script)
            if not name:
                continue
            for lvl in sorted({int(x) for x in re.findall(r"wand_(?:level|unshuffle)_0(\d)", text)}):
                lst = wand_biomes.setdefault(lvl, [])
                if name not in lst:
                    lst.append(name)
            for animal in set(re.findall(r"data/entities/animals/(?:[\w/]*/)?(\w+)\.xml", text)):
                lst = enemy_biomes.setdefault(animal, [])
                if name not in lst:
                    lst.append(name)
        return wand_biomes, enemy_biomes

    # -------------------------------------------------- world map heatmaps
    def _world(self):
        """The main world's chunk map (70x48, one pixel per 512x512 area) and the spawn script of each chunk."""
        if getattr(self, "_world_cache", None) is None:
            xml = self.wak.read("data/biome/_biomes_all.xml").decode("utf-8", "replace")
            xml = re.sub(r"<!--.*?-->", "", xml, flags=re.S)
            m = re.search(r'biome_image_map="([^"]+)"', xml)
            img = self.wak.image(m.group(1) if m else "data/biome_impl/biome_map.png").convert("RGB")
            color_script = {}
            for tag in re.findall(r"<Biome\b([^>]*)>", xml):
                a = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', tag))
                fn, col = a.get("biome_filename"), a.get("color", "")
                if not fn or len(col) != 8:
                    continue
                try:
                    bx = self.wak.read(fn).decode("utf-8", "replace")
                except KeyError:
                    continue
                s = re.search(r'lua_script="([^"]+)"', bx)
                rgb = tuple(int(col[i:i + 2], 16) for i in (2, 4, 6))
                color_script[rgb] = s.group(1) if s else None
            px = img.load()
            # the most common colour is the solid-rock filler around the biomes: never tint it
            filler = Counter(px[x, y] for y in range(img.height) for x in range(img.width)).most_common(1)[0][0]
            grid = [[None if px[x, y] == filler else color_script.get(px[x, y]) for x in range(img.width)]
                    for y in range(img.height)]
            # muted base map: the biome colours, desaturated and dark
            base = img.convert("L").point(lambda v: 28 + v * 50 // 255).convert("RGB")
            self._world_cache = (base, grid)
        return self._world_cache

    def _script_text(self, path):
        if path not in self._script_texts:
            try:
                self._script_texts[path] = _strip_lua_comments(self.wak.read(path).decode("utf-8", "replace"))
            except KeyError:
                self._script_texts[path] = ""
        return self._script_texts[path]

    def _script_levels(self, path):
        cache = self.__dict__.setdefault("_script_levels_cache", {})
        if path not in cache:
            cache[path] = {int(x) for x in re.findall(r"wand_(?:level|unshuffle)_0(\d)", self._script_text(path))}
        return cache[path]

    def _spawn_shares(self, path):
        """{creature: share of its biome's spawn-table weight} (highest across that biome's tables)."""
        cache = self.__dict__.setdefault("_share_cache", {})
        if path in cache:
            return cache[path]
        shares = {}
        text = self._script_text(path)
        for body in re.findall(r"^g_\w+\s*=\s*\{(.*?)^\}", text, flags=re.M | re.S):
            parts = re.split(r"^\t\tprob\s*=\s*", body, flags=re.M)[1:]
            entries, total = [], 0.0
            for part in parts:
                num = re.match(r"[\d.]+", part)
                if not num:
                    continue
                p = float(num.group(0))
                total += p
                entries.append((p, set(re.findall(r"data/entities/animals/(?:[\w/]*/)?(\w+)\.xml", part))))
            if total <= 0:
                continue
            table = {}
            for p, animals in entries:
                for a in animals:
                    table[a] = table.get(a, 0) + p / total
            for a, v in table.items():
                shares[a] = max(shares.get(a, 0), v)
        cache[path] = shares
        return shares

    def _spell_tier_totals(self):
        if getattr(self, "_tier_totals", None) is None:
            totals = {}
            for it in self.spells:
                for lv, p in self._spell_tiers(it):
                    totals[(it.extra["type"], lv)] = totals.get((it.extra["type"], lv), 0) + p
            self._tier_totals = totals
        return self._tier_totals

    @staticmethod
    def _spell_tiers(item):
        tiers = item.extra.get("tiers")
        if tiers is not None:
            return tiers
        return _parse_tiers(item.extra.get("levels", ""), item.extra.get("probs", ""))

    def heat_values(self, item):
        """{spawn script: likelihood} for a spell or creature across the main world's biomes."""
        cache = self.__dict__.setdefault("_heat_values_cache", {})
        key = (item.kind, item.key)
        if key not in cache:
            cache[key] = self._heat_values(item)
        return cache[key]

    def _heat_values(self, item):
        _base, grid = self._world()
        scripts = {s for row in grid for s in row if s}
        values = {}
        if item.kind == "enemy":
            for s in scripts:
                v = self._spawn_shares(s).get(item.key, 0)
                if v > 0:
                    values[s] = v
        elif item.kind == "spell":
            tiers = dict(self._spell_tiers(item))
            totals = self._spell_tier_totals()
            off = 0 if item.extra["type"] == "ACTION_TYPE_PROJECTILE" else 1
            for s in scripts:
                best = 0
                for lv in self._script_levels(s):
                    t = lv + off
                    if t in tiers and totals.get((item.extra["type"], t)):
                        best = max(best, tiers[t] / totals[(item.extra["type"], t)])
                if best > 0:
                    values[s] = best
        return values

    def heat_map(self, item):
        """70x48 map image: biomes tinted green (less likely) to red (most likely); None if nowhere."""
        cache = self.__dict__.setdefault("_heat_cache", {})
        key = (item.kind, item.key)
        if key in cache:
            return cache[key]
        values = self.heat_values(item) if item.kind in ("enemy", "spell") else {}
        img = None
        if values:
            base, grid = self._world()
            img = base.copy()
            px = img.load()
            vmax = max(values.values())
            for y, row in enumerate(grid):
                for x, s in enumerate(row):
                    if s in values:
                        px[x, y] = heat_color(values[s] / vmax)
        cache[key] = img
        return img

    # -------------------------------------------------- enemy stats from entity files
    def _entity_path(self, key):
        return self._animal_paths.get(key)

    def _parse_damage(self, path, depth=0):
        """Merged DamageModelComponent attributes and damage multipliers, following <Base> files."""
        # The game's XML is not always well-formed, so this reads it leniently with patterns.
        attrs, mult = {}, {}
        if depth > 6 or not path or path not in self.wak.index:
            return attrs, mult
        text = self.wak.read(path).decode("utf-8", "replace")
        text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
        attr_re = re.compile(r'([\w.]+)\s*=\s*"([^"]*)"')

        def apply(block):
            m = re.search(r"<DamageModelComponent\b([^>]*)>", block)
            if not m:
                return
            attrs.update(attr_re.findall(m.group(1)))
            end = block.find("</DamageModelComponent>", m.end())
            inner = block[m.end(): end if end > 0 else len(block)]
            dm = re.search(r"<damage_multipliers\b([^>]*)>", inner)
            if dm:
                mult.update(attr_re.findall(dm.group(1)))

        # body of the root entity, without nested child entities
        start = text.find(">", text.find("<Entity")) + 1
        body = text[start:]
        body = re.sub(r"<Entity\b.*?</Entity>", "", body, flags=re.S)
        for b in re.finditer(r'<Base\s+file="([^"]+)"[^>]*?(/>|>(.*?)</Base>)', body, flags=re.S):
            a, m = self._parse_damage(b.group(1), depth + 1)
            attrs.update(a)
            mult.update(m)
            if b.group(3):
                apply(b.group(3))
        apply(re.sub(r"<Base\b.*?(/>|</Base>)", "", body, flags=re.S))
        return attrs, mult

    def enemy_info(self, key):
        if key not in self._enemy_stats:
            self._enemy_stats[key] = self._parse_damage(self._entity_path(key))
        return self._enemy_stats[key]

    def damage_icon(self, dtype):
        path = DAMAGE_ICONS.get(dtype)
        return self._img(path) if path else None

    def area_name(self, script_path):
        """Readable name for a biome spawn script (for map tooltips)."""
        if not script_path:
            return "Solid rock"
        base = script_path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        name = self.biome_name(base)
        if not name:
            name = base.replace("_", " ")
            name = name[:1].upper() + name[1:]
        return name

    def icon(self, item):
        return self._img(item.icon) if item.icon else None

    def ghost_icon(self, item):
        if not item.icon:
            return None
        g = self._ghost_icons.get(item.icon)
        if g is None:
            ic = self.icon(item)
            if ic is None:
                return None
            g = self._ghost_icons[item.icon] = _make_ghost(ic)
        return g

    def bg(self, item):
        return self._img(item.bg) if item.bg else self.slot

    def bg_dim(self, item):
        key = item.bg or "__slot__"
        d = self._dim_bgs.get(key)
        if d is None:
            base = self.bg(item)
            if base is None:
                return None
            d = self._dim_bgs[key] = ImageEnhance.Brightness(base).enhance(0.35)
        return d

    def spell_by_id(self, sid):
        return self._spell_by_id.get(sid)

    def perk_by_id(self, pid):
        return self._perk_by_id.get(pid)

    def orb_sprites(self):
        """Cached (lit_orb, ghost_orb) images."""
        if self._orb_sprites is None:
            orb = self._img("data/items_gfx/orb.png")
            if orb is not None:
                ghost = orb.convert("LA").convert("RGBA")
                ghost.putalpha(ghost.getchannel("A").point(lambda v: v * 35 // 100))
                self._orb_sprites = (orb, ghost)
            else:
                self._orb_sprites = (None, None)
        return self._orb_sprites

    @staticmethod
    def wiki_url(item):
        """Noita Wiki URL for a spell, perk, or creature."""
        if item.kind == "spell":
            wiki = SPELL_OBTAIN.get(item.key)
            if wiki and wiki[1]:
                return wiki[1]
        name = (item.name or item.key).strip()
        if not name:
            return None
        slug = quote(name.replace(" ", "_"), safe="_()'-")
        return f"https://noita.wiki.gg/wiki/{slug}"


class Progress:
    """Unlock state for one save."""

    def __init__(self, catalog, flags, save_dir, snapshot=None):
        self.c = catalog
        self.flags = flags
        self.kills, self.deaths_by = self._enemy_stats(save_dir, snapshot)

    @staticmethod
    def _enemy_stats(save_dir, snapshot=None):
        kills, killed_player = Counter(), Counter()
        if not save_dir and snapshot is None:
            return kills, killed_player
        snap = snapshot if snapshot is not None else SaveSnapshot(save_dir)
        for name, info in snap.creature_stats.items():
            kills[name] = max(kills[name], info["deaths"])
            killed_player[name] += info["player_kills"]
        for k, v in snap.session_kills.items():
            kills[k] = max(kills[k], v)
        return kills, killed_player

    def unlocked(self, item):
        if item.kind in ("spell", "perk"):
            return item.flag in self.flags
        if self.kills.get(item.key, 0) > 0:
            return True
        proxy = KILL_PROXIES.get(item.key)
        if proxy and self.kills.get(proxy, 0) > 0:
            return True
        bf = BOSS_FLAGS.get(item.key)
        return bool(bf and bf in self.flags)

    def counts(self, items):
        return sum(1 for it in items if self.unlocked(it)), len(items)

    @staticmethod
    def _names(lst, limit=8):
        lst = list(dict.fromkeys(lst))
        if len(lst) > limit:
            return ", ".join(lst[:limit]) + f" and {len(lst) - limit} more"
        return ", ".join(lst)

    def _spell_where(self, item):
        """Where a spell spawns, from its spawn tiers and the biome wand levels."""
        ex = item.extra
        tiers = self.c._spell_tiers(item)
        if not tiers:
            return ("Never appears in normal wands or shops; it comes from a specific place or event "
                    "(see the spell's wiki page).")
        normal = [(lv, p) for lv, p in tiers if lv <= 6]
        parts = []
        if normal:
            tier_txt = ", ".join(f"{lv}{' (rare)' if p < 0.3 else ''}" for lv, p in normal)
            parts.append(f"Spell tier {tier_txt}.")
            # projectiles are drawn at the wand's level; other types at wand level + 1
            off = 0 if ex["type"] == "ACTION_TYPE_PROJECTILE" else 1
            biomes = []
            for lv, _p in normal:
                biomes += self.c.wand_biomes.get(lv - off, [])
            if biomes:
                parts.append("In wands found in: " + self._names(biomes, 5) + ".")
            parts.append("Also sold in Holy Mountain shops at the matching depth.")
        if any(lv > 6 for lv, _p in tiers):
            parts.append("Also has a special tier (10) used by rare spawns beyond the normal depths.")
        return " ".join(parts)

    PERK_SOURCES = {
        "MAP": "Dropped by Kolmisilmän silmä, the Power Plant miniboss, when it dies.",
        "MOON_RADAR": "Lies in a special room on the Moon.",
        "LEGGY_FEET": "Dropped by the leggy chest creature ({leggy}) when it dies.",
    }

    def damage_table(self, item):
        """[(damage type, multiplier)] for every type that differs from normal (x1), strongest first."""
        _attrs, mult = self.c.enemy_info(item.key)
        out = []
        for k, v in mult.items():
            try:
                f = float(v)
            except ValueError:
                continue
            if abs(f - 1) > 1e-6:
                out.append((k.replace("physics_hit", "physics"), f))
        out.sort(key=lambda kv: -kv[1])
        return out

    def _enemy_text(self, item):
        attrs, _mult = self.c.enemy_info(item.key)
        lines = []
        try:
            hp = float(attrs.get("hp", ""))
            lines.append(f"HP: {int(round(hp * 25)):,}" + (" (base; bosses can scale)" if item.key.startswith("boss") else ""))
        except ValueError:
            pass
        where = self.c.enemy_biomes.get(item.key)
        lines.append("Found in: " + self._names(where) + "." if where else
                     "Found in: not in regular biome spawn lists (special spawn, boss or event).")
        vals = dict(self.damage_table(item))
        lines.append(DAMAGE_TABLE_MARK)   # the panel draws the damage list (with icons) here
        main = ["melee", "projectile", "explosion", "electricity", "fire", "slice", "ice", "drill"]
        if all(vals.get(k, 1) <= 0 for k in main):
            others = [k for k in ("radioactive", "poison", "curse", "holy", "physics")
                      if vals.get(k, 1) > 0]
            lines.append("Only hurt by: " + (", ".join(others) if others else "special means") + ".")
        if attrs.get("fire_probability_of_ignition") in ("0", "0.0"):
            lines.append("Can't be set on fire.")
        if attrs.get("air_needed") in ("0", "0.0"):
            lines.append("Doesn't need air, so it can't drown.")
        elif attrs.get("air_needed"):
            lines.append("Needs air: it can drown.")
        mats = attrs.get("materials_that_damage", "").split(",")
        amts = attrs.get("materials_how_much_damage", "").split(",")
        harsh = []
        for m, a in zip(mats, amts):
            try:
                if float(a) >= 0.01:
                    harsh.append(self.c.t("mat_" + m.strip(), m.strip()))
            except ValueError:
                pass
        if harsh:
            lines.append("Badly hurt by touching: " + ", ".join(harsh) + ".")
        return lines

    def describe(self, item):
        """(status line, how-to text, footnote) for the info panel."""
        ok = self.unlocked(item)
        if item.kind == "spell":
            how = item.desc or ""
            wiki = SPELL_OBTAIN.get(item.key)
            ex = item.extra
            stats = [f"Mana {ex['mana']}" if ex.get("mana") else "",
                     f"Uses {ex['uses']}" if ex.get("uses") and ex["uses"] != "-1" else ""]
            stats = "  |  ".join(s for s in stats if s)
            if stats:
                how += "\n" + stats
            if item.req_flag:
                have = item.req_flag in self.flags
                if wiki:
                    how += "\n\n" + ("Secret prerequisite completed (can now spawn)." if have
                                     else "Secret prerequisite not completed yet.")
                else:
                    hint = UNLOCK_HINTS.get(item.req_flag,
                                            "Unlocked by a secret in the world; see the spell's wiki page.")
                    how += "\n\n" + ("Secret prerequisite completed. " if have else
                                     "Secret prerequisite not completed yet. It never appears until you: ") + hint
            if wiki:
                how += "\n\nWhere to find: " + wiki[0]
                if ex["natural"]:
                    how += "\n\nAlso in normal spawns: " + self._spell_where(item)
                page = unquote(wiki[1].rsplit("/", 1)[-1]).replace("_", " ") if wiki[1] else ""
                foot = f"save flag: {item.flag}" + (f"  |  wiki: {page}" if page else "")
                return ("Unlocked" if ok else "Locked"), how, foot
            how += "\n\nWhere to find: " + self._spell_where(item)
            return ("Unlocked" if ok else "Locked"), how, f"save flag: {item.flag}"
        if item.kind == "perk":
            how = item.desc or ""
            src = self.PERK_SOURCES.get(item.key)
            if src:
                src = src.format(leggy=self.c.t("animal_chest_leggy", "leggy chest"))
                how += "\n\nWhere to find: " + src + " It isn't in the normal perk pool."
            else:
                how += ("\n\nWhere to find: offered at the perk altars in every Holy Mountain "
                        "(a random choice of perks each visit), and at the perk altar in the final boss arena.")
            if item.extra["stackable"]:
                how += "\n\nCan be taken more than once" + (" (repeat offers are rare)." if item.extra["stack_rare"] else ".")
            else:
                how += "\n\nCan only be taken once per run."
            return ("Unlocked" if ok else "Locked"), how, f"save flag: {item.flag}"
        k = self.kills.get(item.key, 0)
        bf = BOSS_FLAGS.get(item.key)
        lines = []
        proxy = KILL_PROXIES.get(item.key)
        pk = self.kills.get(proxy, 0) if proxy else 0
        if k:
            lines.append(f"Killed {k:,} times (all runs).")
        elif pk:
            lines.append(f"Killed by breaking its crystal: {pk:,} crystals destroyed. The game credits a kill "
                         f"only while the Houre is loaded, so its own count (in the encrypted lifetime stats) "
                         f"can be lower.")
        elif bf and bf in self.flags:
            lines.append("Defeated (confirmed by its pillar flag).")
        else:
            lines.append("Never killed. Kill one once to record it.")
        if self.deaths_by.get(item.key):
            lines.append(f"It has killed you {self.deaths_by[item.key]:,} times.")
        lines = [" ".join(lines)] + self._enemy_text(item)
        return ("Unlocked" if ok else "Locked"), "\n".join(lines), f"id: {item.key}"
