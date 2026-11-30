"""Aggregate lifetime statistics from a Noita save's per-run session files.

Reads <save>/stats/sessions/*_stats.xml and *_kills.xml (plain XML written by
the game at the end of each run). The encrypted _stats.salakieli is not used.
"""
from collections import Counter

from save_cache import SaveSnapshot


def fmt_duration(seconds):
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, _ = divmod(rem, 60)
    if h >= 1:
        return f"{h:,}h {m:02d}m"
    return f"{m}m"


def aggregate(save_dir, translate=None, snapshot=None):
    """Return a dict of lifetime stats, or None if no session data exists."""
    snap = snapshot if snapshot is not None else SaveSnapshot(save_dir)
    if not snap.runs:
        return None
    translate = translate or (lambda k: k)

    runs = deaths = wins = 0
    kills = gold = projectiles = kicks = teleports = wands_edited = items = 0
    playtime = dmg_taken = healed = 0.0
    longest = (0.0, "")
    fastest_win = None
    most_kills = (0, "")
    most_items = 0
    richest = (0, "")
    cur_streak = best_streak = 0
    killers = Counter()
    biomes_seen = set()
    first_date = last_date = None

    for r in snap.runs:
        runs += 1
        d = r["when"]
        if d is not None:
            first_date = d if first_date is None or d < first_date else first_date
            last_date = d if last_date is None or d > last_date else last_date
        k = r["kills"]
        g = r["gold"]
        pt = r["playtime"]
        kills += k
        gold += g
        playtime += pt
        projectiles += r["projectiles"]
        kicks += r["kicks"]
        teleports += r["teleports"]
        wands_edited += r["wands_edited"]
        items += r["items"]
        if r["items"] > most_items:
            most_items = r["items"]
        dmg_taken += r["damage_taken"]
        healed += r["healed"]
        for b in r.get("biomes", ()):
            if b:
                biomes_seen.add(b)
        if pt > longest[0]:
            longest = (pt, r["playtime_str"])
        if k > most_kills[0]:
            most_kills = (k, r["stamp"])
        if g > richest[0]:
            richest = (g, r["stamp"])
        if r.get("win"):
            wins += 1
            if pt > 0 and (fastest_win is None or pt < fastest_win):
                fastest_win = pt
        if r["dead"]:
            deaths += 1
            cur_streak = 0
            who, _, how = r["killed_by"].partition("|")
            who, how = who.strip(), how.strip()
            label = who or (how.capitalize() if how else "")
            if label:
                killers[label] += 1
        else:
            cur_streak += 1
            if cur_streak > best_streak:
                best_streak = cur_streak

    killed = snap.session_kills
    top_victim = None
    if killed:
        key, n = killed.most_common(1)[0]
        top_victim = (translate(key), n)

    return {
        "runs": runs,
        "wins": wins,
        "win_rate": (100.0 * wins / runs) if runs else 0.0,
        "fastest_win": fastest_win,
        "best_streak": best_streak,
        "deaths": deaths,
        "kills": kills,
        "gold": gold,
        "playtime": playtime,
        "avg_run": (playtime / runs) if runs else 0.0,
        "projectiles": projectiles,
        "kicks": kicks,
        "teleports": teleports,
        "wands_edited": wands_edited,
        "items": items,
        "most_items_run": most_items,
        "biomes_visited": len(biomes_seen),
        "damage_taken": dmg_taken,
        "healed": healed,
        "longest_run": longest[1] or fmt_duration(longest[0]),
        "most_kills_run": most_kills[0],
        "richest_run": richest[0],
        "nemesis": killers.most_common(1)[0] if killers else None,
        "nemeses": killers.most_common(3),
        "victims": [(translate(k), n) for k, n in killed.most_common(3)],
        "top_victim": top_victim,
        "first_date": first_date,
        "last_date": last_date,
    }


POSTER_STAT_ITEMS = [
    ("pillars_breakdown", "Per-pillar counts"),
    ("perks_unlocked", "Perks unlocked"),
    ("spells_unlocked", "Spells unlocked"),
    ("enemies_unlocked", "Creatures unlocked"),
    ("orbs_collected", "Orbs collected"),
    ("bones_count", "Wand ghosts' wands"),
    ("runs", "Runs recorded"),
    ("wins", "Wins"),
    ("win_rate", "Win rate"),
    ("fastest_win", "Fastest win"),
    ("best_streak", "Best survival streak"),
    ("deaths", "Deaths"),
    ("playtime", "Time in the depths"),
    ("avg_run", "Avg run length"),
    ("kills", "Enemies slain"),
    ("gold", "Gold gathered"),
    ("projectiles", "Projectiles fired"),
    ("kicks", "Kicks delivered"),
    ("teleports", "Teleports"),
    ("wands_edited", "Wands edited"),
    ("items", "Items collected"),
    ("most_items_run", "Most items in a run"),
    ("biomes_visited", "Biomes visited"),
    ("damage_taken", "Damage taken"),
    ("healed", "HP healed"),
    ("longest_run", "Longest run"),
    ("most_kills_run", "Most kills in a run"),
    ("richest_run", "Richest run"),
    ("nemesis", "Nemesis"),
    ("top_victim", "Most slain foe"),
    ("first_date", "First run on record"),
    ("deadliest_foes", "Deadliest foes (top 3)"),
    ("most_slain", "Most slain (top 3)"),
]

POSTER_SECTION_KEYS = frozenset(("pillars_breakdown", "deadliest_foes", "most_slain"))
ALL_POSTER_STAT_KEYS = tuple(k for k, _ in POSTER_STAT_ITEMS)


def _fmt_hms(seconds):
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}m {sec:02d}s"


def _fmt_big_hp(hp):
    v = int(round(hp))
    if v >= 1_000_000_000_000:
        return f"{v / 1_000_000_000_000:.2f}T HP"
    if v >= 1_000_000_000:
        return f"{v / 1_000_000_000:.2f}B HP"
    if v >= 10_000_000:
        return f"{v / 1_000_000:.1f}M HP"
    return f"{v:,} HP"


def stat_lines(st, unlocked, total, enabled=None, extra=None):
    """Human-readable (label, value) rows for display.

    If `enabled` is provided (a set/collection of keys from POSTER_STAT_ITEMS),
    only rows whose key is in `enabled` are returned.
    `extra` may supply progress/dashboard stats (perks, spells, enemies, orbs, bones).
    """
    rows = [("Pillar pieces", f"{unlocked} / {total}")] if enabled is None else []
    ex = extra or {}
    if enabled is not None:
        for key, label in (
            ("perks_unlocked", "Perks unlocked"),
            ("spells_unlocked", "Spells unlocked"),
            ("enemies_unlocked", "Creatures unlocked"),
            ("orbs_collected", "Orbs collected"),
            ("bones_count", "Wand ghosts' wands"),
        ):
            if key in enabled and key in ex and ex[key]:
                rows.append((label, ex[key]))
    if not st:
        if enabled is None:
            rows.append(("Run history", "no session files found"))
        return rows
    all_rows = [
        ("runs", "Runs recorded", f"{st['runs']:,}"),
        ("wins", "Wins", f"{st.get('wins', 0):,}"),
        ("win_rate", "Win rate", f"{st.get('win_rate', 0.0):.1f}%"),
        ("deaths", "Deaths", f"{st['deaths']:,}"),
    ]
    if st.get("fastest_win"):
        all_rows.append(("fastest_win", "Fastest win", _fmt_hms(st["fastest_win"])))
    if st.get("best_streak"):
        all_rows.append(("best_streak", "Best streak", f"{st['best_streak']:,} runs"))
    all_rows += [
        ("playtime", "Time in the depths", fmt_duration(st["playtime"])),
        ("avg_run", "Avg run length", _fmt_hms(st.get("avg_run", 0))),
        ("kills", "Enemies slain", f"{st['kills']:,}"),
        ("gold", "Gold gathered", f"{st['gold']:,}"),
        ("projectiles", "Projectiles fired", f"{st['projectiles']:,}"),
        ("kicks", "Kicks delivered", f"{st['kicks']:,}"),
        ("teleports", "Teleports", f"{st.get('teleports', 0):,}"),
        ("wands_edited", "Wands edited", f"{st['wands_edited']:,}"),
        ("items", "Items collected", f"{st.get('items', 0):,}"),
        ("most_items_run", "Most items in a run", f"{st.get('most_items_run', 0):,}"),
        ("biomes_visited", "Biomes visited", f"{st.get('biomes_visited', 0):,}"),
        ("damage_taken", "Damage taken", _fmt_big_hp(st.get("damage_taken", 0) * 25)),
        ("healed", "HP healed", _fmt_big_hp(st.get("healed", 0) * 25)),
        ("longest_run", "Longest run", st["longest_run"]),
        ("most_kills_run", "Most kills in a run", f"{st['most_kills_run']:,}"),
        ("richest_run", "Richest run", f"{st['richest_run']:,} gold"),
    ]
    if st["nemesis"]:
        all_rows.append(("nemesis", "Nemesis", f"{st['nemesis'][0]} ({st['nemesis'][1]}x)"))
    if st["top_victim"]:
        all_rows.append(("top_victim", "Most slain foe", f"{st['top_victim'][0]} ({st['top_victim'][1]:,})"))
    if st["first_date"]:
        all_rows.append(("first_date", "First run on record", st["first_date"].strftime("%d %b %Y")))
    # Keep the original compact Chronicle list when enabled is None
    _chronicle_skip = {"wins", "win_rate", "fastest_win", "best_streak", "avg_run",
                       "teleports", "items", "most_items_run", "biomes_visited", "damage_taken", "healed"}
    for key, label, val in all_rows:
        if enabled is None:
            if key not in _chronicle_skip:
                rows.append((label, val))
        elif key in enabled:
            rows.append((label, val))
    return rows
