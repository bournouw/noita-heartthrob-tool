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

    runs = deaths = 0
    kills = gold = projectiles = kicks = teleports = wands_edited = items = 0
    playtime = dmg_taken = healed = 0.0
    longest = (0.0, "")
    most_kills = (0, "")
    richest = (0, "")
    killers = Counter()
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
        dmg_taken += r["damage_taken"]
        healed += r["healed"]
        if pt > longest[0]:
            longest = (pt, r["playtime_str"])
        if k > most_kills[0]:
            most_kills = (k, r["stamp"])
        if g > richest[0]:
            richest = (g, r["stamp"])
        if r["dead"]:
            deaths += 1
            who, _, how = r["killed_by"].partition("|")
            who, how = who.strip(), how.strip()
            label = who or (how.capitalize() if how else "")
            if label:
                killers[label] += 1

    killed = snap.session_kills
    top_victim = None
    if killed:
        key, n = killed.most_common(1)[0]
        top_victim = (translate(key), n)

    return {
        "runs": runs,
        "deaths": deaths,
        "kills": kills,
        "gold": gold,
        "playtime": playtime,
        "projectiles": projectiles,
        "kicks": kicks,
        "teleports": teleports,
        "wands_edited": wands_edited,
        "items": items,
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


def stat_lines(st, unlocked, total):
    """Human-readable (label, value) rows for display."""
    rows = [("Pillar pieces", f"{unlocked} / {total}")]
    if not st:
        rows.append(("Run history", "no session files found"))
        return rows
    rows += [
        ("Runs recorded", f"{st['runs']:,}"),
        ("Deaths", f"{st['deaths']:,}"),
        ("Time in the depths", fmt_duration(st["playtime"])),
        ("Enemies slain", f"{st['kills']:,}"),
        ("Gold gathered", f"{st['gold']:,}"),
        ("Projectiles fired", f"{st['projectiles']:,}"),
        ("Kicks delivered", f"{st['kicks']:,}"),
        ("Wands edited", f"{st['wands_edited']:,}"),
        ("Longest run", st["longest_run"]),
        ("Most kills in a run", f"{st['most_kills_run']:,}"),
        ("Richest run", f"{st['richest_run']:,} gold"),
    ]
    if st["nemesis"]:
        rows.append(("Nemesis", f"{st['nemesis'][0]} ({st['nemesis'][1]}x)"))
    if st["top_victim"]:
        rows.append(("Most slain foe", f"{st['top_victim'][0]} ({st['top_victim'][1]:,})"))
    if st["first_date"]:
        rows.append(("First run on record", st["first_date"].strftime("%d %b %Y")))
    return rows
