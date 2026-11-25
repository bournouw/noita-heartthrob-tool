"""Extra statistics from a Noita save, beyond the totals in save_stats.py.

All read-only, from plain files in the save folder:
  stats/sessions/*_stats.xml      one per run (date in the file name)
  stats/stats_<creature>.xml      lifetime per-creature tallies
  persistent/orbs_new/<id>        orbs ever picked up (id // 128 = world, id % 128 = orb)
  persistent/bones_new/*.xml      wands carried by ghosts of past characters
  player.xml, world_state.xml     the run in progress
"""
import glob
import os
import re
from collections import Counter, OrderedDict
from datetime import datetime

VICTORY_BIOME = "$biome_boss_victoryroom"   # The Work (End): only reached by winning
WORLD_W_CHUNKS = 70                          # biome_map.png is 70x48 chunks of 512 px
MAP_OFFSET_Y = 14                            # biome_offset_y in _biomes_all.xml


def _attrs(tag_text):
    return dict(re.findall(r'([\w.]+)="([^"]*)"', tag_text))


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def runs(save_dir):
    """One dict per recorded run, oldest first."""
    out = []
    for f in sorted(glob.glob(os.path.join(save_dir, "stats", "sessions", "*_stats.xml"))):
        try:
            text = open(f, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        m = re.search(r"<stats\b([^>]*)>", text)
        if not m:
            continue
        a = _attrs(m.group(1))
        bm = re.search(r"<biomes_visited>(.*?)</biomes_visited>", text, re.S)
        biomes = re.findall(r'key="([^"]+)"', bm.group(1)) if bm else []
        stamp = os.path.basename(f).split("_")[0]
        try:
            when = datetime.strptime(stamp, "%Y%m%d-%H%M%S")
        except ValueError:
            when = None
        out.append({
            "when": when, "dead": a.get("dead") == "1", "win": VICTORY_BIOME in biomes,
            "killed_by": a.get("killed_by", "").strip(), "extra": a.get("killed_by_extra", "").strip(),
            "playtime": _num(a.get("playtime")), "kills": int(_num(a.get("enemies_killed"))),
            "x": _num(a.get("death_pos.x")), "y": _num(a.get("death_pos.y")),
            "biomes": biomes, "hp": _num(a.get("hp")), "hearts": int(_num(a.get("heart_containers"))),
            "items": int(_num(a.get("items"))), "teleports": int(_num(a.get("teleports"))),
            "healed": _num(a.get("healed")),
        })
    return out


def fmt_time(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def summary(rs, translate=lambda k: k):
    """Headline numbers and lists for the Stats tab."""
    wins = [r for r in rs if r["win"]]
    deaths = [r for r in rs if r["dead"]]
    # longest streak of consecutive runs that did not end in death
    best = cur = 0
    for r in rs:
        cur = 0 if r["dead"] else cur + 1
        best = max(best, cur)
    months = OrderedDict()
    for r in rs:
        if r["when"]:
            k = r["when"].strftime("%Y-%m")
            m = months.setdefault(k, [0, 0, 0])
            m[0] += 1
            m[1] += r["dead"]
            m[2] += r["win"]
    biomes = Counter()
    for r in rs:
        for b in set(r["biomes"]):
            biomes[b] += 1
    poly = Counter()
    for r in deaths:
        m = re.search(r"polymorphed to (.+)$", r["extra"])
        if m:
            poly[m.group(1)] += 1
    return {
        "runs": len(rs), "wins": len(wins), "deaths": len(deaths),
        "win_rate": (len(wins) / len(rs) * 100) if rs else 0,
        "fastest_win": min((r["playtime"] for r in wins), default=None),
        "last_win": max((r["when"] for r in wins if r["when"]), default=None),
        "first_win": min((r["when"] for r in wins if r["when"]), default=None),
        "best_streak": best,
        "months": months,
        "biomes": [(translate(b.lstrip("$")), n) for b, n in biomes.most_common()],
        "polymorph": poly.most_common(),
        "max_hp": max((r["hp"] for r in rs), default=0),
        "max_hearts": max((r["hearts"] for r in rs), default=0),
        "most_items": max((r["items"] for r in rs), default=0),
        "teleports": sum(r["teleports"] for r in rs),
        "healed": sum(r["healed"] for r in rs),
    }


def death_points(rs):
    """[(chunk x, chunk y, in a parallel world?)] for runs that ended in death."""
    pts = []
    world_px = WORLD_W_CHUNKS * 512
    for r in rs:
        if not r["dead"] or (r["x"] == 0 and r["y"] == 0):
            continue
        x = r["x"] + world_px / 2
        parallel = not (0 <= x < world_px)
        cx = int((x % world_px) // 512)
        cy = int(r["y"] // 512) + MAP_OFFSET_Y
        pts.append((cx, cy, parallel))
    return pts


def creature_records(save_dir, translate=lambda k: k):
    """Lifetime tallies: who killed the most creatures, and what creatures die to."""
    killers, causes = Counter(), Counter()
    for f in glob.glob(os.path.join(save_dir, "stats", "stats_*.xml")):
        name = os.path.basename(f)[6:-4]
        try:
            text = open(f, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        m = re.search(r"<Stats\b([^>]*)>", text)
        if m:
            k = int(_num(_attrs(m.group(1)).get("kills")))
            if k and name not in ("player",):
                killers[name] += k
        dm = re.search(r"<death_map>(.*?)</death_map>", text, re.S)
        if dm:
            for key, val in re.findall(r'key="([^"]*)" value="(\d+)"', dm.group(1)):
                cause = key.split("|")[-1].strip().lstrip("$")
                causes[translate(cause) if cause else "unknown"] += int(val)
    return killers.most_common(), causes.most_common()


def orbs(save_dir):
    """(set of main-world orb numbers 0-10, {parallel world index: count})."""
    main, parallel = set(), Counter()
    for f in glob.glob(os.path.join(save_dir, "persistent", "orbs_new", "*")):
        name = os.path.basename(f)
        if not name.isdigit():
            continue
        oid = int(name)
        world, num = divmod(oid, 128)
        if world == 0:
            main.add(num)
        else:
            parallel[world] += 1
    return main, dict(parallel)


def _wands_in(text):
    """[(sprite path, name, [spell ids])] for each wand entity in an XML blob."""
    wands = []
    # split at entities tagged as wands
    for m in re.finditer(r'<Entity\b[^>]*tags="[^"]*\bwand\b[^"]*"[^>]*>', text):
        start = m.end()
        depth, i = 1, start
        while depth and i < len(text):
            o = text.find("<Entity", i)
            c = text.find("</Entity>", i)
            if c < 0:
                break
            if 0 <= o < c:
                depth += 1
                i = o + 7
            else:
                depth -= 1
                i = c + 9
        body = text[start:i]
        sprite = re.search(r'image_file="(data/items_gfx/wands/[^"]+)"', body)
        name = re.search(r'ui_name="([^"$][^"]*)"', body)
        spells = [s for s in re.findall(r'action_id="([A-Z0-9_]+)"', body)]
        if sprite:
            wands.append((sprite.group(1), name.group(1) if name else "Wand", spells))
    return wands


def bones(save_dir):
    """Wands carried by ghosts of past characters."""
    out = []
    for f in sorted(glob.glob(os.path.join(save_dir, "persistent", "bones_new", "*.xml"))):
        try:
            text = open(f, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        found = _wands_in(text)
        if not found:   # a bones file is usually a single wand entity at the root
            sprite = re.search(r'image_file="(data/items_gfx/wands/[^"]+)"', text)
            if sprite:
                name = re.search(r'ui_name="([^"$][^"]*)"', text)
                found = [(sprite.group(1), name.group(1) if name else "Wand",
                          re.findall(r'action_id="([A-Z0-9_]+)"', text))]
        out += found
    return out


def current_run(save_dir):
    """HP, gold, wands, perks and orbs of the run in progress (None if there is none)."""
    try:
        ptext = open(os.path.join(save_dir, "player.xml"), encoding="utf-8", errors="replace").read()
    except OSError:
        return None
    dm = re.search(r"<DamageModelComponent\b([^>]*)>", ptext, re.S)
    wl = re.search(r"<WalletComponent\b([^>]*)>", ptext, re.S)
    da = _attrs(dm.group(1)) if dm else {}
    wa = _attrs(wl.group(1)) if wl else {}
    q = ptext.find('name="inventory_quick"')
    full = ptext.find('name="inventory_full"')
    wands = _wands_in(ptext[q:full if full > q else len(ptext)]) if q >= 0 else []
    perks, orbs_now = [], []
    try:
        wtext = open(os.path.join(save_dir, "world_state.xml"), encoding="utf-8", errors="replace").read()
        perks = sorted({p for p in re.findall(r"PERK_PICKED_([A-Z0-9_]+)", wtext) if not p.endswith("_PICKUP_COUNT")})
        om = re.search(r"<orbs_found_thisrun>(.*?)</orbs_found_thisrun>", wtext, re.S)
        if om:
            orbs_now = [int(x) for x in re.findall(r"-?\d+", om.group(1))]
    except OSError:
        pass
    return {
        "hp": _num(da.get("hp")) * 25, "max_hp": _num(da.get("max_hp")) * 25,
        "gold": int(_num(wa.get("money"))), "wands": wands, "perks": perks, "orbs": orbs_now,
    }
