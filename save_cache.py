"""Single-pass save-file loader with incremental caching for immutable session files.

Noita writes two XML files per finished run in <save>/stats/sessions/ (*_stats.xml
and *_kills.xml). Previously, save_stats.py, save_extras.py and progress_data.py
each scanned and parsed those directories independently on startup and every reload.

This module reads each file once, caches completed session files by
(filename, mtime_ns, size) in memory (and optionally on disk), and exposes one
SaveSnapshot object shared by all views.
"""
import json
import os
import re
import threading
from collections import Counter
from datetime import datetime

VICTORY_BIOME = "$biome_boss_victoryroom"   # The Work (End): Greed ending
_ATTR_RE = re.compile(r'([\w.]+)="([^"]*)"')
_STATS_TAG_RE = re.compile(r"<stats\b([^>]*)>")
_CAP_STATS_TAG_RE = re.compile(r"<Stats\b([^>]*)>")
_BIOMES_RE = re.compile(r"<biomes_visited>(.*?)</biomes_visited>", re.S)
_KEY_RE = re.compile(r'key="([^"]+)"')
_KILL_MAP_RE = re.compile(r"<kill_map>(.*?)</kill_map>", re.S)
_DEATH_MAP_RE = re.compile(r"<death_map>(.*?)</death_map>", re.S)
_KV_RE = re.compile(r'key="([^"]*)"\s+value="([^"]*)"')
_CACHE_VERSION = 2   # bump whenever parsed fields (e.g. "win") change meaning
_WIN_CAUSES = {"midas", "$damage_midas", "$damage_the_work"}


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _is_win(biomes, killed_by):
    """True if the run completed The Work (normal Victory Room OR Mountain Altar)."""
    if VICTORY_BIOME in biomes:
        return True
    # Completing The Work at the Mountain Altar (Toxic / Pure 11-orb endings)
    # turns the world to gold and credits DAMAGE_MIDAS ("Midas" / "$damage_midas"),
    # without visiting $biome_boss_victoryroom. Match the cause exactly so material deaths
    # such as "| damage from material: midas" are not mistaken for wins.
    _who, _, how = (killed_by or "").partition("|")
    return how.strip().lower() in _WIN_CAUSES


def _parse_session_stats(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    m = _STATS_TAG_RE.search(text)
    if not m:
        return None
    a = dict(_ATTR_RE.findall(m.group(1)))
    bm = _BIOMES_RE.search(text)
    biomes = _KEY_RE.findall(bm.group(1)) if bm else []
    stamp = os.path.basename(path).split("_")[0]
    killed_by = a.get("killed_by", "").strip()
    gold_inf = a.get("gold_infinite", "0") not in ("0", "")
    return {
        "stamp": stamp,
        "dead": a.get("dead") == "1",
        "win": _is_win(biomes, killed_by),
        "killed_by": killed_by,
        "extra": a.get("killed_by_extra", "").strip(),
        "playtime": _num(a.get("playtime")),
        "playtime_str": a.get("playtime_str", ""),
        "kills": int(_num(a.get("enemies_killed"))),
        "gold": 0 if gold_inf else int(_num(a.get("gold_all"))),
        "projectiles": int(_num(a.get("projectiles_shot"))),
        "kicks": int(_num(a.get("kicks"))),
        "teleports": int(_num(a.get("teleports"))),
        "wands_edited": int(_num(a.get("wands_edited"))),
        "items": int(_num(a.get("items"))),
        "damage_taken": _num(a.get("damage_taken")),
        "healed": _num(a.get("healed")),
        "x": _num(a.get("death_pos.x")),
        "y": _num(a.get("death_pos.y")),
        "biomes": biomes,
        "hp": _num(a.get("hp")),
        "hearts": int(_num(a.get("heart_containers"))),
        "seed": a.get("world_seed", "").strip(),
    }


def _parse_session_kills(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return {}
    km = _KILL_MAP_RE.search(text)
    if not km:
        return {}
    out = {}
    for k, v in _KV_RE.findall(km.group(1)):
        n = int(_num(v))
        if n:
            out[k] = out.get(k, 0) + n
    return out


def _parse_creature_stat(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    m = _CAP_STATS_TAG_RE.search(text)
    if not m:
        return None
    a = dict(_ATTR_RE.findall(m.group(1)))
    dm = _DEATH_MAP_RE.search(text)
    death_map = [(k, int(_num(v))) for k, v in _KV_RE.findall(dm.group(1))] if dm else []
    return {
        "deaths": int(_num(a.get("deaths"))),
        "player_kills": int(_num(a.get("player_kills"))),
        "kills": int(_num(a.get("kills"))),
        "death_map": death_map,
    }


def _hydrate_run(raw):
    run = dict(raw)
    try:
        run["when"] = datetime.strptime(raw["stamp"], "%Y%m%d-%H%M%S")
    except (ValueError, KeyError):
        run["when"] = None
    return run


class SessionCache:
    """In-memory + optional JSON disk cache for immutable session XML files."""

    def __init__(self, cache_path=None):
        self.cache_path = cache_path
        self._stats = {}    # (save_key, filename) -> [mtime_ns, size, parsed_dict]
        self._kills = {}    # (save_key, filename) -> [mtime_ns, size, {creature: count}]
        self._dirty = False
        # snapshots may be built from the Tk thread (F5) and a worker (auto-refresh) at once;
        # serialise them so the dicts aren't mutated mid-flush and the .tmp file isn't shared
        self._lock = threading.RLock()
        if cache_path:
            self._load_disk()

    def _load_disk(self):
        try:
            with open(self.cache_path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("version") != _CACHE_VERSION:
                return
            for k, v in data.get("stats", {}).items():
                sk, fn = k.split("\0", 1)
                self._stats[(sk, fn)] = v
            for k, v in data.get("kills", {}).items():
                sk, fn = k.split("\0", 1)
                self._kills[(sk, fn)] = v
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def flush(self):
        if not self._dirty or not self.cache_path:
            return
        try:
            os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
            payload = {
                "version": _CACHE_VERSION,
                "stats": {f"{sk}\0{fn}": v for (sk, fn), v in self._stats.items()},
                "kills": {f"{sk}\0{fn}": v for (sk, fn), v in self._kills.items()},
            }
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            os.replace(tmp, self.cache_path)
            self._dirty = False
        except OSError:
            pass

    def load_snapshot(self, save_dir):
        with self._lock:
            return SaveSnapshot(save_dir, self)


class SaveSnapshot:
    """All stats/session/creature data read from a save folder in a single pass."""

    def __init__(self, save_dir, cache=None):
        self.save_dir = save_dir
        self.runs = []
        self.session_kills = Counter()
        self.creature_stats = {}  # creature_name -> {deaths, player_kills, kills, death_map}
        if not save_dir:
            return
        save_key = os.path.normcase(os.path.normpath(save_dir))
        stats_dir = os.path.join(save_dir, "stats")
        sess_dir = os.path.join(stats_dir, "sessions")

        # 1. Scan stats/sessions once via os.scandir (much faster than two globs)
        stats_files = []
        kills_files = []
        try:
            with os.scandir(sess_dir) as it:
                for entry in it:
                    name = entry.name
                    if name.endswith("_stats.xml"):
                        stats_files.append(entry)
                    elif name.endswith("_kills.xml"):
                        kills_files.append(entry)
        except OSError:
            pass

        stats_files.sort(key=lambda e: e.name)
        for entry in stats_files:
            try:
                st = entry.stat()
            except OSError:
                continue
            ck = (save_key, entry.name)
            cached = cache._stats.get(ck) if cache is not None else None
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                parsed = cached[2]
            else:
                parsed = _parse_session_stats(entry.path)
                if cache is not None:
                    cache._stats[ck] = [st.st_mtime_ns, st.st_size, parsed]
                    cache._dirty = True
            if parsed is not None:
                self.runs.append(_hydrate_run(parsed))

        for entry in kills_files:
            try:
                st = entry.stat()
            except OSError:
                continue
            ck = (save_key, entry.name)
            cached = cache._kills.get(ck) if cache is not None else None
            if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
                parsed = cached[2]
            else:
                parsed = _parse_session_kills(entry.path)
                if cache is not None:
                    cache._kills[ck] = [st.st_mtime_ns, st.st_size, parsed]
                    cache._dirty = True
            for k, v in parsed.items():
                self.session_kills[k] += v

        # 2. Scan stats/stats_*.xml once
        try:
            with os.scandir(stats_dir) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("stats_") and name.endswith(".xml"):
                        creature = name[6:-4]
                        parsed = _parse_creature_stat(entry.path)
                        if parsed is not None:
                            self.creature_stats[creature] = parsed
        except OSError:
            pass

        if cache is not None:
            cache.flush()


def save_signature(save_dir, flags_dir):
    """Cheap change-detection token covering flags, current run, and session history."""
    if not flags_dir:
        return None
    parts = []
    try:
        st = os.stat(flags_dir)
        parts.append(("flags", st.st_mtime_ns, len(os.listdir(flags_dir))))
    except OSError:
        return None
    if save_dir:
        for rel in ("player.xml", "world_state.xml"):
            try:
                st = os.stat(os.path.join(save_dir, rel))
                parts.append((rel, st.st_mtime_ns, st.st_size))
            except OSError:
                parts.append((rel, None, None))
        sess = os.path.join(save_dir, "stats", "sessions")
        try:
            st = os.stat(sess)
            with os.scandir(sess) as it:
                cnt = sum(1 for _ in it)
            parts.append(("sessions", st.st_mtime_ns, cnt))
        except OSError:
            parts.append(("sessions", None, 0))
    return tuple(parts)
