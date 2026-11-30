"""Extra statistics from a Noita save, beyond the totals in save_stats.py.

All read-only, from plain files in the save folder:
  stats/sessions/*_stats.xml      one per run (date in the file name)
  stats/stats_<creature>.xml      lifetime per-creature tallies
  persistent/orbs_new/<id>        orbs ever picked up (id // 128 = world, id % 128 = orb)
  persistent/bones_new/*.xml      wands carried by ghosts of past characters
  player.xml, world_state.xml     the run in progress (wands, perks, shifts, seed, etc.)
"""
import glob
import os
import re
import struct
from collections import Counter, OrderedDict

from save_cache import SaveSnapshot, VICTORY_BIOME

WORLD_W_CHUNKS = 70                          # biome_map.png is 70x48 chunks of 512 px
MAP_OFFSET_Y = 14                            # biome_offset_y in _biomes_all.xml

_ATTR_RE = re.compile(r'([\w.]+)="([^"]*)"')

# Perk sets for the 5 transformations (perk_utilities.lua)
_TRANSFORMATION_PERKS = [
    ("Ghostly", "PLAYER_GHOSTNESS_LEVEL", ("ANGRY_GHOST", "HUNGRY_GHOST", "DEATH_GHOST"), 3),
    ("Ratty", "PLAYER_RATTINESS_LEVEL", ("PLAGUE_RATS", "REVENGE_RATS", "VOMIT_RATS"), 3),
    ("Funky", "PLAYER_FUNGAL_LEVEL", ("CORDYCEPS", "FUNGAL_DISEASE", "MOLD"), 3),
    ("Lukky", "PLAYER_LUKKINESS_LEVEL", ("ATTACK_FOOT", "LEGGY_FEET", "LUKKI_MINION"), 3),
]
_HALO_PLUS = ("GENOME_MORE_LOVE", "PEACE_WITH_GODS", "EXTRA_LIFE", "SAVING_GRACE")
_HALO_MINUS = ("EXPLODING_CORPSES", "GLOBAL_GORE", "GENOME_MORE_HATRED", "VAMPIRISM")


def _attrs(tag_text):
    return dict(_ATTR_RE.findall(tag_text))


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def runs(save_dir, snapshot=None):
    """One dict per recorded run, oldest first."""
    snap = snapshot if snapshot is not None else SaveSnapshot(save_dir)
    return list(snap.runs)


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


def _death_killer_label(killed_by):
    who, _, how = (killed_by or "").partition("|")
    who, how = who.strip(), how.strip()
    return who or (how.capitalize() if how else "")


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


def death_chunk_details(rs):
    """{(cx, cy): (total_deaths, Counter of killers)} for main-world deaths."""
    world_px = WORLD_W_CHUNKS * 512
    counts = Counter()
    killers = {}
    for r in rs:
        if not r["dead"] or (r["x"] == 0 and r["y"] == 0):
            continue
        x = r["x"] + world_px / 2
        if not (0 <= x < world_px):
            continue
        cx = int((x % world_px) // 512)
        cy = int(r["y"] // 512) + MAP_OFFSET_Y
        key = (cx, cy)
        counts[key] += 1
        lbl = _death_killer_label(r.get("killed_by"))
        if lbl:
            killers.setdefault(key, Counter())[lbl] += 1
    return {k: (n, killers.get(k, Counter())) for k, n in counts.items()}


def creature_records(save_dir, translate=lambda k: k, snapshot=None):
    """Lifetime tallies: who killed the most creatures, and what creatures die to."""
    snap = snapshot if snapshot is not None else SaveSnapshot(save_dir)
    killers, causes = Counter(), Counter()
    for name, info in snap.creature_stats.items():
        if info["kills"] and name not in ("player",):
            killers[name] += info["kills"]
        for key, val in info["death_map"]:
            cause = key.split("|")[-1].strip().lstrip("$")
            causes[translate(cause) if cause else "unknown"] += val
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


def _extract_entity_blocks(text, tag_pattern):
    """Yield (match, inner_body) for each <Entity ...> matching tag_pattern."""
    for m in re.finditer(tag_pattern, text):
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
        yield m, text[start:i]


def _parse_wand_body(body):
    """Parse sprite, name, spells, and AbilityComponent stats from a wand XML blob."""
    sprite = re.search(
        r'image_file="(data/(?:items_gfx/wands/[^"]+|entities/items/wands/[^"]+|items_gfx/(?:handgun|bomb_wand|kantele|flute)\.(?:xml|png)))"',
        body,
    )
    if not sprite:
        return None
    name = re.search(r'ui_name="([^"$][^"]*)"', body)
    # Extract stats from <AbilityComponent>, <gun_config>, <gunaction_config>
    stats = {}
    ab = re.search(r"<AbilityComponent\b([^>]*)>", body, re.S)
    if ab:
        aa = _attrs(ab.group(1))
        if "mana_max" in aa:
            stats["mana_max"] = int(round(_num(aa["mana_max"])))
        if "mana_charge_speed" in aa:
            stats["mana_charge"] = int(round(_num(aa["mana_charge_speed"])))
    gc = re.search(r"<gun_config\b([^>]*)>", body, re.S)
    if gc:
        ga = _attrs(gc.group(1))
        if "shuffle_deck_when_empty" in ga:
            stats["shuffle"] = ga["shuffle_deck_when_empty"] not in ("0", "false", "")
        if "actions_per_round" in ga:
            stats["spells_per_cast"] = int(_num(ga["actions_per_round"], 1))
        if "deck_capacity" in ga:
            stats["capacity"] = int(_num(ga["deck_capacity"]))
        if "reload_time" in ga:
            stats["recharge"] = _num(ga["reload_time"]) / 60.0
    gac = re.search(r"<gunaction_config\b([^>]*)>", body, re.S)
    if gac:
        ga = _attrs(gac.group(1))
        if "fire_rate_wait" in ga:
            stats["cast_delay"] = _num(ga["fire_rate_wait"]) / 60.0
        if "spread_degrees" in ga:
            stats["spread"] = _num(ga["spread_degrees"])

    # Separate normal spells vs always-cast spells (permanently_attached="1")
    spells, always_cast = [], []
    found_cards = False
    for _cm, cbody in _extract_entity_blocks(body, r'<Entity\b[^>]*tags="[^"]*\bcard_action\b[^"]*"[^>]*>'):
        found_cards = True
        am = re.search(r'action_id="([A-Z0-9_]+)"', cbody)
        if not am:
            continue
        sid = am.group(1)
        if 'permanently_attached="1"' in cbody:
            always_cast.append(sid)
        else:
            spells.append(sid)
    if not found_cards:
        spells = re.findall(r'action_id="([A-Z0-9_]+)"', body)
    if always_cast:
        stats["always_cast"] = always_cast
    return (sprite.group(1), name.group(1) if name else "Wand", spells, stats)


def _wands_in(text):
    """[(sprite path, name, [spell ids], stats dict)] for each wand entity in an XML blob."""
    wands = []
    for _m, body in _extract_entity_blocks(text, r'<Entity\b[^>]*tags="[^"]*\bwand\b[^"]*"[^>]*>'):
        w = _parse_wand_body(body)
        if w is not None:
            wands.append(w)
    return wands


def bones(save_dir):
    """Wands carried by ghosts of past characters."""
    out = []
    for f in sorted(glob.glob(os.path.join(save_dir, "persistent", "bones_new", "*.xml"))):
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        found = _wands_in(text)
        if not found:   # a bones file is usually a single wand entity at the root
            w = _parse_wand_body(text)
            if w is not None:
                found = [w]
        out += found
    return out


def _fastlz_decompress(src, limit):
    """Decompress a FastLZ (level 1 or 2) block, stopping once `limit` bytes are produced."""
    if not src:
        return b""
    level = (src[0] >> 5) + 1
    n = len(src)
    out = bytearray()
    ip = 1
    ctrl = src[0] & 31
    while True:
        if ctrl >= 32:   # back-reference
            ln = (ctrl >> 5) - 1
            ofs = (ctrl & 31) << 8
            if level == 1:
                if ln == 6:
                    ln += src[ip]
                    ip += 1
                ref = len(out) - ofs - src[ip] - 1
                ip += 1
            else:
                if ln == 6:
                    while True:
                        c = src[ip]
                        ip += 1
                        ln += c
                        if c != 255:
                            break
                c = src[ip]
                ip += 1
                ref = len(out) - ofs - c - 1
                if c == 255 and ofs == (31 << 8):
                    ofs = (src[ip] << 8) | src[ip + 1]
                    ip += 2
                    ref = len(out) - ofs - 8191 - 1
            if ref < 0:
                raise ValueError("corrupt FastLZ stream")
            for _ in range(ln + 3):
                out.append(out[ref])
                ref += 1
        else:            # literal run
            ctrl += 1
            out += src[ip:ip + ctrl]
            ip += ctrl
        if len(out) >= limit or ip >= n:
            return bytes(out)
        ctrl = src[ip]
        ip += 1


def _read_stream_seed(save_dir):
    """Active world seed from save00/world/.stream_info.

    The file is <u32 LE compressed size><u32 LE raw size> + a FastLZ block; the raw data
    begins with a big-endian u32 version (0x18) followed by the big-endian u32 world seed.
    (Verified against two saves whose seeds were later logged in stats/sessions.)
    """
    path = os.path.join(save_dir, "world", ".stream_info")
    try:
        with open(path, "rb") as f:
            data = f.read()
        if len(data) < 8:
            return ""
        csize, _rsize = struct.unpack_from("<2I", data)
        raw = _fastlz_decompress(data[8:8 + csize], 8)
        if len(raw) >= 8:
            seed = struct.unpack_from(">I", raw, 4)[0]
            if seed > 0:
                return str(seed)
    except (OSError, ValueError, IndexError, struct.error):
        pass
    return ""


def _parse_world_state(save_dir):
    """Parse perks, pickup counts, orbs, seed, fungal shifts, NG+, gods, and transformations."""
    info = {
        "perks": [], "perk_counts": {}, "orbs": [], "seed": "",
        "shifts": [], "ng_plus": 0, "gods_enraged": False,
        "transformations": [], "halo": 0,
    }
    try:
        with open(os.path.join(save_dir, "world_state.xml"), encoding="utf-8", errors="replace") as f:
            wtext = f.read()
    except OSError:
        info["seed"] = _read_stream_seed(save_dir)
        return info

    # lua_globals key/value map
    lua_globals = {}
    lg = re.search(r"<lua_globals>(.*?)</lua_globals>", wtext, re.S)
    if lg:
        for k, v in re.findall(r'key="([^"]+)"\s+value="([^"]*)"', lg.group(1)):
            lua_globals[k] = v

    perks = sorted({p for p in re.findall(r"PERK_PICKED_([A-Z0-9_]+)", wtext)
                    if not p.endswith("_PICKUP_COUNT")})
    perk_counts = {}
    for p in perks:
        raw = lua_globals.get(f"PERK_PICKED_{p}_PICKUP_COUNT")
        perk_counts[p] = int(_num(raw, 1)) if raw is not None else 1
    info["perks"] = perks
    info["perk_counts"] = perk_counts

    om = re.search(r"<orbs_found_thisrun>(.*?)</orbs_found_thisrun>", wtext, re.S)
    if om:
        info["orbs"] = [int(x) for x in re.findall(r"-?\d+", om.group(1))]

    # Fungal shifts: <changed_materials><string>from</string><string>to</string>...</changed_materials>
    cm = re.search(r"<changed_materials>(.*?)</changed_materials>", wtext, re.S)
    if cm:
        mats = re.findall(r"<string>([^<]+)</string>", cm.group(1))
        info["shifts"] = [(mats[i], mats[i + 1]) for i in range(0, len(mats) - 1, 2)]

    # Seed from world_state.xml attribute if present, else world/.stream_info
    sm = re.search(r'world_seed="(\d+)"', wtext)
    info["seed"] = sm.group(1) if sm and sm.group(1) != "0" else _read_stream_seed(save_dir)

    info["ng_plus"] = int(_num(lua_globals.get("NEW_GAME_PLUS_COUNT"), 0))
    info["gods_enraged"] = (
        "workshop_gods_enraged" in wtext
        or lua_globals.get("WORKSHOP_GODS_ENRAGED") not in (None, "", "0")
    )

    # Transformation progress (prefer game's own lua_globals counters, fall back to perk counts)
    trans = []
    for label, gkey, req_perks, target in _TRANSFORMATION_PERKS:
        if gkey in lua_globals:
            lvl = int(_num(lua_globals[gkey]))
        else:
            lvl = sum(perk_counts.get(p, 0) for p in req_perks)
        if lvl > 0:
            missing = [p for p in req_perks if perk_counts.get(p, 0) == 0]
            trans.append((label, lvl, target, missing))
    info["transformations"] = trans

    if "PLAYER_HALO_LEVEL" in lua_globals:
        info["halo"] = int(_num(lua_globals["PLAYER_HALO_LEVEL"]))
    else:
        plus = sum(perk_counts.get(p, 0) for p in _HALO_PLUS)
        minus = sum(perk_counts.get(p, 0) for p in _HALO_MINUS)
        info["halo"] = plus - minus
    return info


def current_run(save_dir):
    """HP, gold, wands, perks, orbs, seed, shifts and transformations of the active run (or None)."""
    try:
        with open(os.path.join(save_dir, "player.xml"), encoding="utf-8", errors="replace") as f:
            ptext = f.read()
    except OSError:
        return None
    dm = re.search(r"<DamageModelComponent\b([^>]*)>", ptext, re.S)
    wl = re.search(r"<WalletComponent\b([^>]*)>", ptext, re.S)
    da = _attrs(dm.group(1)) if dm else {}
    wa = _attrs(wl.group(1)) if wl else {}
    q = ptext.find('name="inventory_quick"')
    full = ptext.find('name="inventory_full"')
    wands = _wands_in(ptext[q:full if full > q else len(ptext)]) if q >= 0 else []
    ws = _parse_world_state(save_dir)
    return {
        "hp": _num(da.get("hp")) * 25, "max_hp": _num(da.get("max_hp")) * 25,
        "gold": int(_num(wa.get("money"))), "wands": wands,
        "perks": ws["perks"], "perk_counts": ws["perk_counts"],
        "orbs": ws["orbs"], "seed": ws["seed"], "shifts": ws["shifts"],
        "ng_plus": ws["ng_plus"], "gods_enraged": ws["gods_enraged"],
        "transformations": ws["transformations"], "halo": ws["halo"],
    }


def format_wand_stats(stats):
    """Readable summary lines for a wand's AbilityComponent stats dict."""
    if not stats:
        return []
    lines = []
    if "shuffle" in stats:
        lines.append("Shuffle: " + ("Yes" if stats["shuffle"] else "No"))
    if "spells_per_cast" in stats:
        lines.append(f"Spells/Cast: {stats['spells_per_cast']}")
    if "cast_delay" in stats:
        lines.append(f"Cast delay: {stats['cast_delay']:.2f}s")
    if "recharge" in stats:
        lines.append(f"Recharge time: {stats['recharge']:.2f}s")
    if "mana_max" in stats:
        chg = f"  (+{stats['mana_charge']}/s)" if "mana_charge" in stats else ""
        lines.append(f"Mana max: {stats['mana_max']:,}{chg}")
    if "capacity" in stats:
        lines.append(f"Capacity: {stats['capacity']}")
    if "spread" in stats:
        lines.append(f"Spread: {stats['spread']:.1f} deg")
    return lines
