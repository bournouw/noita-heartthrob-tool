"""The Stats dashboard: one image (game pixels) of cards built from save_extras."""
import io

from PIL import Image, ImageDraw

import render as R
import save_extras as X
from progress_data import heat_color

W, H = 840, 640


class StatsData:
    """Everything the dashboard needs, read once per reload."""

    def __init__(self, cat, save_dir):
        self.ok = bool(save_dir)
        t = lambda k: cat.t(k, k)
        self.runs = X.runs(save_dir) if save_dir else []
        self.s = X.summary(self.runs, t)
        self.deaths = X.death_points(self.runs)
        self.killers, self.causes = X.creature_records(save_dir, t) if save_dir else ([], [])
        self.orbs_main, self.orbs_par = X.orbs(save_dir) if save_dir else (set(), {})
        self.bones = X.bones(save_dir) if save_dir else []
        self.current = X.current_run(save_dir) if save_dir else None
        visited = {b.lstrip("$") for r in self.runs for b in r["biomes"]}
        _base, grid = cat._world()
        names = {}
        for row in grid:
            for script in row:
                if not script:
                    continue
                key = "biome_" + script.rsplit("/", 1)[-1][:-4]
                if key in cat.tr and cat.tr[key]:
                    names[key] = cat.tr[key][:1].upper() + cat.tr[key][1:]
        self.never = sorted({n for k, n in names.items() if k not in visited})

    def lines(self):
        """Headline rows for the side panel."""
        s = self.s
        rows = [("Runs recorded", f"{s['runs']:,}"), ("Wins", f"{s['wins']:,}"),
                ("Win rate", f"{s['win_rate']:.1f}%"), ("Deaths", f"{s['deaths']:,}")]
        if s["fastest_win"]:
            rows.append(("Fastest win", X.fmt_time(s["fastest_win"])))
        if s["first_win"]:
            rows.append(("First win", s["first_win"].strftime("%d %b %Y")))
        if s["last_win"]:
            rows.append(("Latest win", s["last_win"].strftime("%d %b %Y")))
        rows += [("Longest run streak without dying", f"{s['best_streak']}"),
                 ("Most items in a run", f"{s['most_items']:,}"),
                 ("Teleports", f"{s['teleports']:,}"), ("HP healed", f"{int(s['healed'] * 25):,}"),
                 ("Wand ghosts' wands", f"{len(self.bones)}"),
                 ("Orbs (main world)", f"{len(self.orbs_main)}/11")]
        return rows


def _card(img, assets, x, y, w, h, title):
    frame = R.nine_slice(assets.frame, w, h)
    frame.putalpha(frame.getchannel("A").point(lambda a: 190 if 0 < a < 250 else a))
    img.alpha_composite(frame, (x, y))
    assets.font.draw(img, (x + 7, y + 5), title, R.GOLD)
    return x + 7, y + 18, w - 14, h - 24


def _big(assets, img, x, y, text, col):
    assets.font_big.draw(img, (x, y), text, col)


def _wand_sprite(cat, path):
    cache = cat.__dict__.setdefault("_wand_sprites", {})
    if path not in cache:
        img = None
        try:
            if path.endswith(".xml"):
                import re
                xml = cat.wak.read(path).decode("utf-8", "replace")
                fn = re.search(r'filename="([^"]+)"', xml)
                img = cat.wak.image(fn.group(1)) if fn else None
                ra = re.search(r"<RectAnimation\b([^>]*)>", xml)
                if img is not None and ra:
                    a = dict(re.findall(r'(\w+)="([^"]*)"', ra.group(1)))
                    x, y = int(a.get("pos_x", 0)), int(a.get("pos_y", 0))
                    img = img.crop((x, y, x + int(a["frame_width"]), y + int(a["frame_height"])))
            else:
                img = cat.wak.image(path)
        except (KeyError, ValueError):
            img = None
        cache[path] = img
    return cache[path]


def _spell_icon(cat, sid):
    idx = cat.__dict__.setdefault("_spell_by_id", {s.key: s for s in cat.spells})
    it = idx.get(sid)
    return cat.icon(it) if it else None


def _draw_wand(img, cat, x, y, wand, max_w):
    """Wand sprite then its spells as small icons; returns the height used."""
    path, _name, spells = wand
    spr = _wand_sprite(cat, path)
    if spr is not None:
        img.alpha_composite(spr, (x, y + max(0, (16 - spr.height) // 2)))
    sx = x + (spr.width + 4 if spr is not None else 0)
    for sid in spells:
        ic = _spell_icon(cat, sid)
        if ic is None:
            continue
        if sx + 16 > x + max_w:
            break
        img.alpha_composite(ic, (sx, y))
        sx += 17
    return 18


CARD_SIZES = [(270, 156), (562, 156), (300, 236), (260, 236), (264, 236), (186, 232), (360, 232), (278, 232)]
CARD_GAP = 8


def layout(max_w):
    """Flow the cards left to right, wrapping at max_w. Returns (positions, width, height)."""
    pos, x, y, row_h, width = [], 0, 0, 0, 0
    for w, h in CARD_SIZES:
        if x and x + w > max_w:
            x, y, row_h = 0, y + row_h + CARD_GAP, 0
        pos.append((x, y))
        x += w + CARD_GAP
        row_h = max(row_h, h)
        width = max(width, x - CARD_GAP)
    return pos, width, y + row_h


def best_layout(box_w, box_h):
    """Widest flow that keeps the biggest whole-number scale while fitting the box."""
    best = None
    for max_w in range(560, 1400, 20):
        pos, w, h = layout(max_w)
        k = min(box_w / w, box_h / h)
        score = (int(k) if k >= 1 else k, -abs(w / h - box_w / box_h))
        if best is None or score > best[0]:
            best = (score, max_w)
    return best[1]


def render(assets, cat, data, max_w=840):
    pos, W_, H_ = layout(max_w)
    img = Image.new("RGBA", (W_, H_))
    f = assets.font
    s = data.s
    d = ImageDraw.Draw(img)

    # --- victories
    x, y, w, h = _card(img, assets, *pos[0], 270, 156, "Victories")
    _big(assets, img, x, y + 2, f"{s['wins']} wins", R.GREEN if s["wins"] else R.PALE)
    f.draw(img, (x + 110, y + 6), f"of {s['runs']:,} runs  ({s['win_rate']:.1f}%)", R.PALE)
    rows = [("Fastest win", X.fmt_time(s["fastest_win"]) if s["fastest_win"] else "-"),
            ("First win", s["first_win"].strftime("%d %b %Y") if s["first_win"] else "-"),
            ("Latest win", s["last_win"].strftime("%d %b %Y") if s["last_win"] else "-"),
            ("Deaths", f"{s['deaths']:,}"),
            ("Longest streak without dying", f"{s['best_streak']} runs"),
            ("Most items in one run", f"{s['most_items']:,}"),
            ("Teleports, all runs", f"{s['teleports']:,}")]
    yy = y + 22
    for label, value in rows:
        f.draw(img, (x, yy), label, R.DIM)
        f.draw(img, (x + w - f.width(value), yy), value, R.PALE)
        yy += 11

    # --- runs over time (bars per month: runs, deaths, wins)
    x, y, w, h = _card(img, assets, *pos[1], 562, 156, "Runs over time (per month)")
    months = list(data.s["months"].items())
    if months:
        months = months[-36:]
        top = max(m[1][0] for m in months) or 1
        ch = h - 22
        bw = max(3, min(14, (w - 4) // len(months) - 2))
        for i, (key, (n, dead, won)) in enumerate(months):
            bx = x + i * (bw + 2)
            hh = int(ch * n / top)
            hd = int(ch * dead / top)
            d.rectangle((bx, y + ch - hh, bx + bw - 1, y + ch), fill=(110, 100, 130, 255))
            d.rectangle((bx, y + ch - hd, bx + bw - 1, y + ch), fill=(190, 80, 80, 255))
            if won:
                d.rectangle((bx, y + ch - hh - 3, bx + bw - 1, y + ch - hh - 1), fill=R.GOLD + (255,))
            if i % max(1, len(months) // 6) == 0:
                f.draw(img, (bx, y + ch + 3), key[2:].replace("-", "/"), R.DIM)
        f.draw(img, (x + w - 150, y - 13), "runs", (150, 140, 170))
        f.draw(img, (x + w - 118, y - 13), "deaths", (210, 110, 110))
        f.draw(img, (x + w - 74, y - 13), "win (gold)", R.GOLD)
        f.draw(img, (x + w - f.width(f"peak {top}") , y), f"peak {top}", R.DIM)

    # --- death map
    x, y, w, h = _card(img, assets, *pos[2], 300, 236, "Where you died (main world)")
    base, grid = cat._world()
    k = 4
    counts = {}
    for cx, cy, par in data.deaths:
        if not par and 0 <= cy < base.height and 0 <= cx < base.width:
            counts[(cx, cy)] = counts.get((cx, cy), 0) + 1
    m = base.copy()
    px = m.load()
    if counts:
        top = max(counts.values())
        for (cx, cy), n in counts.items():
            px[cx, cy] = heat_color((n / top) ** 0.5)
    big = m.resize((m.width * k, m.height * k), Image.NEAREST).convert("RGBA")
    mx = x + (w - big.width) // 2
    img.alpha_composite(big, (mx, y))
    par = sum(1 for p in data.deaths if p[2])
    f.draw(img, (x, y + big.height + 4),
           f"{len(data.deaths) - par} deaths shown, {par} in parallel worlds", R.DIM)

    # --- biomes reached
    x, y, w, h = _card(img, assets, *pos[3], 260, 236, "Biomes reached (runs)")
    top = data.s["biomes"][0][1] if data.s["biomes"] else 1
    yy = y
    for name, n in data.s["biomes"][:19]:
        name = name[:1].upper() + name[1:]
        f.draw(img, (x, yy), f.fit(name, 120), R.PALE)
        bx = x + 124
        bwid = int((w - 124 - 34) * n / top)
        d.rectangle((bx, yy + 3, bx + max(1, bwid), yy + 7), fill=(150, 110, 210, 255))
        v = f"{n}"
        f.draw(img, (x + w - f.width(v), yy), v, R.DIM)
        yy += 11

    # --- creature records
    x, y, w, h = _card(img, assets, *pos[4], 264, 236, "Creature records")
    f.draw(img, (x, y), "Most creatures killed (by them)", R.GOLD)
    yy = y + 12
    for key, n in data.killers[:6]:
        f.draw(img, (x, yy), f.fit(cat.t("animal_" + key, key), w - 50), R.PALE)
        v = f"{n:,}"
        f.draw(img, (x + w - f.width(v), yy), v, R.DIM)
        yy += 11
    yy += 6
    f.draw(img, (x, yy), "What creatures die to", R.GOLD)
    yy += 12
    for cause, n in data.causes[:5]:
        f.draw(img, (x, yy), f.fit(cause.capitalize(), w - 60), R.PALE)
        v = f"{n:,}"
        f.draw(img, (x + w - f.width(v), yy), v, R.DIM)
        yy += 11
    if data.s["polymorph"]:
        yy += 6
        f.draw(img, (x, yy), "Died while polymorphed into", R.GOLD)
        yy += 12
        for who, n in data.s["polymorph"][:3]:
            f.draw(img, (x, yy), f.fit(who, w - 30), R.PALE)
            f.draw(img, (x + w - f.width(f"{n}x"), yy), f"{n}x", R.DIM)
            yy += 11

    # --- orbs
    x, y, w, h = _card(img, assets, *pos[5], 186, 232, "Orbs of True Knowledge")
    try:
        orb = cat.wak.image("data/items_gfx/orb.png")
    except KeyError:
        orb = None
    for i in range(11):
        ox, oy = x + (i % 4) * 42 + 6, y + (i // 4) * 30 + 2
        have = i in data.orbs_main
        if orb is not None:
            o = orb if have else orb.convert("LA").convert("RGBA")
            if not have:
                o.putalpha(o.getchannel("A").point(lambda v: v * 35 // 100))
            img.alpha_composite(o, (ox, oy))
        f.draw(img, (ox + 18, oy + 4), str(i), R.PALE if have else R.DIM)
    yy = y + 96
    f.draw(img, (x, yy), f"Main world: {len(data.orbs_main)}/11", R.GREEN if len(data.orbs_main) == 11 else R.PALE)
    yy += 12
    for world, n in sorted(data.orbs_par.items()):
        f.draw(img, (x, yy), f"Parallel world {world}: {n} orbs", R.PALE)
        yy += 11
    if data.current and data.current["orbs"]:
        f.draw(img, (x, yy + 4), f"Held this run: {len(data.current['orbs'])}", R.DIM)

    # --- wand graveyard
    x, y, w, h = _card(img, assets, *pos[6], 360, 232, f"Wand ghosts' wands ({len(data.bones)})")
    per_col = (h - 12) // 18
    col_w = (w - 6) // 2
    shown = data.bones[:per_col * 2]
    for i, wand in enumerate(shown):
        cx = x + (i // per_col) * (col_w + 6)
        _draw_wand(img, cat, cx, y + (i % per_col) * 18, wand, col_w)
    if len(data.bones) > len(shown):
        f.draw(img, (x, y + per_col * 18 + 1), f"and {len(data.bones) - len(shown)} more", R.DIM)

    # --- current run
    x, y, w, h = _card(img, assets, *pos[7], 278, 232, "Current run")
    cr = data.current
    if not cr:
        f.draw(img, (x, y), "No run in progress.", R.DIM)
    else:
        f.draw(img, (x, y), f"HP {int(cr['hp']):,} / {int(cr['max_hp']):,}", R.GREEN)
        f.draw(img, (x + 120, y), f"Gold {cr['gold']:,}", R.GOLD)
        yy = y + 13
        for wand in cr["wands"][:4]:
            yy += _draw_wand(img, cat, x, yy, wand, w)
        yy += 4
        f.draw(img, (x, yy), f"Perks this run ({len(cr['perks'])})", R.GOLD)
        yy += 12
        pidx = {p.key: p for p in cat.perks}
        px0 = x
        for pid in cr["perks"]:
            it = pidx.get(pid)
            ic = cat.icon(it) if it else None
            if ic is None:
                continue
            if px0 + 16 > x + w:
                px0 = x
                yy += 17
                if yy > y + h - 16:
                    break
            img.alpha_composite(ic, (px0, yy))
            px0 += 17
    return img
