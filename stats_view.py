"""The Stats dashboard: one image (game pixels) of cards built from save_extras."""
import re

from PIL import Image, ImageDraw

import render as R
import save_extras as X
from progress_data import heat_color

W, H = 840, 640


class StatsData:
    """Everything the dashboard needs, read once per reload."""

    def __init__(self, cat, save_dir, snapshot=None):
        self.ok = bool(save_dir)
        t = lambda k: cat.t(k, k)
        self.runs = X.runs(save_dir, snapshot=snapshot) if save_dir else []
        self.s = X.summary(self.runs, t)
        self.deaths = X.death_points(self.runs)
        self.death_chunks = X.death_chunk_details(self.runs)
        self.killers, self.causes = X.creature_records(save_dir, t, snapshot=snapshot) if save_dir else ([], [])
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

    def lines(self, cat=None):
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
                 ("Ghost Wands", f"{len(self.bones)}"),
                 ("Orbs (main world)", f"{len(self.orbs_main)}/11")]
        cr = self.current
        if cr:
            if cr.get("seed"):
                rows.append(("Current seed", cr["seed"]))
            if cr.get("ng_plus"):
                rows.append(("New Game+", f"NG+{cr['ng_plus']}"))
            if cr.get("gods_enraged"):
                rows.append(("Gods", "Enraged"))
            if cr.get("halo"):
                rows.append(("Halo score", f"{cr['halo']:+d} (need +/-3)"))
            for label, lvl, target, _missing in cr.get("transformations", []):
                rows.append((f"{label} form", f"{lvl}/{target}" + (" (done)" if lvl >= target else "")))
            if cr.get("shifts"):
                rows.append(("Fungal shifts", f"{len(cr['shifts'])} active"))
                if cat is not None:
                    for frm, to in cr["shifts"][:5]:
                        rows.append(("  Shift", f"{cat.material_name(frm)} -> {cat.material_name(to)}"))
        return rows


def _card(img, assets, x, y, w, h, title, th):
    frame = R.nine_slice(th.frame, w, h)
    frame.putalpha(frame.getchannel("A").point(lambda a: 190 if 0 < a < 250 else a))
    img.alpha_composite(frame, (x, y))
    assets.font.draw(img, (x + 7, y + 5), title, th.gold)
    return x + 7, y + 18, w - 14, h - 24


def _big(assets, img, x, y, text, col):
    assets.font_big.draw(img, (x, y), text, col)


def _wand_sprite(cat, path):
    cache = cat.__dict__.setdefault("_wand_sprites", {})
    if path not in cache:
        img = None
        try:
            if path.endswith(".xml"):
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
    it = cat.spell_by_id(sid)
    return cat.icon(it) if it else None


def _draw_wand(img, cat, x, y, wand, max_w):
    """Wand sprite then its spells as small icons; returns the height used."""
    path, _name, spells = wand[0], wand[1], wand[2]
    stats = wand[3] if len(wand) > 3 else {}
    spr = _wand_sprite(cat, path)
    if spr is not None:
        img.alpha_composite(spr, (x, y + max(0, (16 - spr.height) // 2)))
    sx = x + (spr.width + 4 if spr is not None else 0)
    all_spells = list(stats.get("always_cast", ())) + list(spells)
    for sid in all_spells:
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


def _card_sizes(bones_count=None):
    sizes = list(CARD_SIZES)
    if bones_count is not None:
        rows = max(1, (bones_count + 1) // 2)
        h = max(232, 24 + rows * 18 + 6)
        sizes[6] = (360, h)
    return sizes


def layout(max_w, bones_count=None):
    """Flow the cards left to right, wrapping at max_w. Returns (positions, width, height)."""
    pos, x, y, row_h, width = [], 0, 0, 0, 0
    for w, h in _card_sizes(bones_count):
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


def render_with_rects(assets, cat, data, max_w=840, theme=None, bones_scroll=0, expand_bones=False):
    """Render the Stats dashboard and return (image, interactive_rects)."""
    th = theme if theme is not None else R._resolve_theme(assets)
    bones_count = len(data.bones) if expand_bones else None
    sizes = _card_sizes(bones_count)
    pos, W_, H_ = layout(max_w, bones_count=bones_count)
    img = Image.new("RGBA", (W_, H_))
    rects = {}
    f = assets.font
    s = data.s
    d = ImageDraw.Draw(img)

    # --- victories
    x, y, w, h = _card(img, assets, *pos[0], 270, 156, "Victories", th)
    _big(assets, img, x, y + 2, f"{s['wins']} wins", R.GREEN if s["wins"] else th.pale)
    f.draw(img, (x + 110, y + 6), f"of {s['runs']:,} runs  ({s['win_rate']:.1f}%)", th.pale)
    rows = [("Fastest win", X.fmt_time(s["fastest_win"]) if s["fastest_win"] else "-"),
            ("First win", s["first_win"].strftime("%d %b %Y") if s["first_win"] else "-"),
            ("Latest win", s["last_win"].strftime("%d %b %Y") if s["last_win"] else "-"),
            ("Deaths", f"{s['deaths']:,}"),
            ("Longest streak without dying", f"{s['best_streak']} runs"),
            ("Most items in one run", f"{s['most_items']:,}"),
            ("Teleports, all runs", f"{s['teleports']:,}")]
    yy = y + 22
    for label, value in rows:
        f.draw(img, (x, yy), label, th.dim)
        f.draw(img, (x + w - f.width(value), yy), value, th.pale)
        yy += 11

    # --- runs over time (bars per month: runs, deaths, wins)
    x, y, w, h = _card(img, assets, *pos[1], 562, 156, "Runs over time (per month)", th)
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
                d.rectangle((bx, y + ch - hh - 3, bx + bw - 1, y + ch - hh - 1), fill=th.gold + (255,))
            if i % max(1, len(months) // 6) == 0:
                f.draw(img, (bx, y + ch + 3), key[2:].replace("-", "/"), th.dim)
            rects[("stats_month", key, n, dead, won)] = (bx, y, bw + 1, ch + 12)
        f.draw(img, (x + w - 150, y - 13), "runs", (150, 140, 170))
        f.draw(img, (x + w - 118, y - 13), "deaths", (210, 110, 110))
        f.draw(img, (x + w - 74, y - 13), "win (gold)", th.gold)
        f.draw(img, (x + w - f.width(f"peak {top}"), y), f"peak {top}", th.dim)

    # --- death map
    x, y, w, h = _card(img, assets, *pos[2], 300, 236, "Where you died (main world)", th)
    base, _grid = cat._world()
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
    rects[("stats_death_map", k)] = (mx, y, big.width, big.height)
    par = sum(1 for p in data.deaths if p[2])
    f.draw(img, (x, y + big.height + 4),
           f"{len(data.deaths) - par} deaths shown, {par} in parallel worlds", th.dim)

    # --- biomes reached
    x, y, w, h = _card(img, assets, *pos[3], 260, 236, "Biomes reached (runs)", th)
    top = data.s["biomes"][0][1] if data.s["biomes"] else 1
    yy = y
    for name, n in data.s["biomes"][:19]:
        name = name[:1].upper() + name[1:]
        f.draw(img, (x, yy), f.fit(name, 120), th.pale)
        bx = x + 124
        bwid = int((w - 124 - 34) * n / top)
        d.rectangle((bx, yy + 3, bx + max(1, bwid), yy + 7), fill=(150, 110, 210, 255))
        v = f"{n}"
        f.draw(img, (x + w - f.width(v), yy), v, th.dim)
        yy += 11

    # --- creature records
    x, y, w, h = _card(img, assets, *pos[4], 264, 236, "Creature records", th)
    f.draw(img, (x, y), "Most creatures killed (by them)", th.gold)
    yy = y + 12
    for key, n in data.killers[:6]:
        f.draw(img, (x, yy), f.fit(cat.t("animal_" + key, key), w - 50), th.pale)
        v = f"{n:,}"
        f.draw(img, (x + w - f.width(v), yy), v, th.dim)
        yy += 11
    yy += 6
    f.draw(img, (x, yy), "What creatures die to", th.gold)
    yy += 12
    for cause, n in data.causes[:5]:
        f.draw(img, (x, yy), f.fit(cause.capitalize(), w - 60), th.pale)
        v = f"{n:,}"
        f.draw(img, (x + w - f.width(v), yy), v, th.dim)
        yy += 11
    if data.s["polymorph"]:
        yy += 6
        f.draw(img, (x, yy), "Died while polymorphed into", th.gold)
        yy += 12
        for who, n in data.s["polymorph"][:3]:
            f.draw(img, (x, yy), f.fit(who, w - 30), th.pale)
            f.draw(img, (x + w - f.width(f"{n}x"), yy), f"{n}x", th.dim)
            yy += 11

    # --- orbs
    x, y, w, h = _card(img, assets, *pos[5], 186, 232, "Orbs of True Knowledge", th)
    orb, orb_ghost = cat.orb_sprites()
    for i in range(11):
        ox, oy = x + (i % 4) * 42 + 6, y + (i // 4) * 30 + 2
        have = i in data.orbs_main
        if orb is not None:
            img.alpha_composite(orb if have else orb_ghost, (ox, oy))
        f.draw(img, (ox + 18, oy + 4), str(i), th.pale if have else th.dim)
    yy = y + 96
    f.draw(img, (x, yy), f"Main world: {len(data.orbs_main)}/11", R.GREEN if len(data.orbs_main) == 11 else th.pale)
    yy += 12
    for world, n in sorted(data.orbs_par.items()):
        f.draw(img, (x, yy), f"Parallel world {world}: {n} orbs", th.pale)
        yy += 11
    if data.current and data.current["orbs"]:
        f.draw(img, (x, yy + 4), f"Held this run: {len(data.current['orbs'])}", th.dim)

    # --- ghost wands
    bw_card, bh_card = sizes[6]
    cx0, cy0 = pos[6]
    bones_img, bones_rects = render_bones_card(
        assets, cat, data, bw_card, bh_card, theme=th,
        bones_scroll=bones_scroll, expand_bones=expand_bones,
    )
    img.alpha_composite(bones_img, (cx0, cy0))
    for rk, (rx, ry, rw, rh) in bones_rects.items():
        rects[rk] = (cx0 + rx, cy0 + ry, rw, rh)

    # --- current run
    cr = data.current
    cr_title = "Current run"
    if cr and cr.get("ng_plus"):
        cr_title += f" (NG+{cr['ng_plus']})"
    x, y, w, h = _card(img, assets, *pos[7], 278, 232, cr_title, th)
    if not cr:
        f.draw(img, (x, y), "No run in progress.", th.dim)
    else:
        f.draw(img, (x, y), f"HP {int(cr['hp']):,} / {int(cr['max_hp']):,}", R.GREEN)
        f.draw(img, (x + 120, y), f"Gold {cr['gold']:,}", th.gold)
        yy = y + 11
        meta_parts = []
        if cr.get("seed"):
            meta_parts.append(f"Seed {cr['seed']}")
        if cr.get("gods_enraged"):
            meta_parts.append("Gods enraged!")
        if meta_parts:
            f.draw(img, (x, yy), f.fit("  |  ".join(meta_parts), w), R.RED if cr.get("gods_enraged") else th.dim)
            yy += 11
        for wi, wand in enumerate(cr["wands"][:4]):
            wh = _draw_wand(img, cat, x, yy, wand, w)
            rects[("stats_wand", "current", wi)] = (x, yy, w, wh - 1)
            yy += wh
        # Fungal shifts + Transformation/Halo compact summary line
        badges = []
        if cr.get("shifts"):
            badges.append(f"Shifts: {len(cr['shifts'])}")
        if cr.get("halo"):
            badges.append(f"Halo: {cr['halo']:+d}")
        for label, lvl, target, _m in cr.get("transformations", []):
            badges.append(f"{label} {lvl}/{target}")
        if badges and yy + 22 < y + h:
            yy += 2
            f.draw(img, (x, yy), f.fit("  |  ".join(badges), w), th.gold)
            yy += 11
        yy += 2
        f.draw(img, (x, yy), f"Perks this run ({len(cr['perks'])})", th.gold)
        yy += 11
        px0 = x
        for pid in cr["perks"]:
            it = cat.perk_by_id(pid)
            ic = cat.icon(it) if it else None
            if ic is None:
                continue
            if px0 + 16 > x + w:
                px0 = x
                yy += 17
                if yy > y + h - 16:
                    break
            img.alpha_composite(ic, (px0, yy))
            rects[("stats_perk", pid)] = (px0, yy, 16, 16)
            px0 += 17
    return img, rects


def render_bones_card(assets, cat, data, bw_card, bh_card, theme=None,
                      bones_scroll=0, expand_bones=False, dragging=False):
    """Render only the Ghost Wands card (for fast flicker-free scrolling & dragging)."""
    th = R._resolve_theme(assets, theme)
    f = assets.font
    img = Image.new("RGBA", (bw_card, bh_card))
    d = ImageDraw.Draw(img)
    rects = {}
    x, y, w, h = _card(img, assets, 0, 0, bw_card, bh_card, f"Ghost Wands ({len(data.bones)})", th)
    total_bones = len(data.bones)
    cols = 2
    total_rows = (total_bones + cols - 1) // cols
    vis_rows = total_rows if expand_bones else max(1, h // 18)
    scrollable = (not expand_bones) and total_rows > vis_rows
    max_scroll = max(0, total_rows - vis_rows)
    start_row = 0 if expand_bones else max(0, min(int(bones_scroll), max_scroll))
    sb_w = 13 if scrollable else 0
    col_w = (w - sb_w - 6) // cols
    start_idx = start_row * cols
    end_idx = min(total_bones, (start_row + vis_rows) * cols)
    for k, idx in enumerate(range(start_idx, end_idx)):
        wand = data.bones[idx]
        r = k // cols
        c = k % cols
        cx = x + c * (col_w + 6)
        cy = y + r * 18
        _draw_wand(img, cat, cx, cy, wand, col_w)
        rects[("stats_wand", "bones", idx)] = (cx, cy, col_w, 17)
    if scrollable:
        range_txt = f"{start_idx + 1}-{end_idx} / {total_bones}"
        f.draw(img, (bw_card - 8 - f.width(range_txt), 5), range_txt, th.dim)

        # Dedicated vertical scrollbar along the right inside edge (up btn + draggable track/thumb + down btn)
        sb_x = x + w - 9
        btn_h = 10
        can_up = start_row > 0
        can_dn = start_row < max_scroll

        # Up button (crisp pixel triangle)
        up_y = y
        up_col = (th.gold if can_up else th.dim) + (235,)
        d.rectangle((sb_x, up_y, sb_x + 8, up_y + btn_h - 1),
                    fill=(30, 26, 38, 240), outline=up_col)
        d.polygon([(sb_x + 4, up_y + 3), (sb_x + 2, up_y + 6), (sb_x + 6, up_y + 6)], fill=up_col)
        rects[("stats_bones_up",)] = (sb_x - 2, up_y - 1, 13, btn_h + 2)

        # Down button (crisp pixel triangle)
        dn_y = y + h - btn_h - 2
        dn_col = (th.gold if can_dn else th.dim) + (235,)
        d.rectangle((sb_x, dn_y, sb_x + 8, dn_y + btn_h - 1),
                    fill=(30, 26, 38, 240), outline=dn_col)
        d.polygon([(sb_x + 4, dn_y + 6), (sb_x + 2, dn_y + 3), (sb_x + 6, dn_y + 3)], fill=dn_col)
        rects[("stats_bones_down",)] = (sb_x - 2, dn_y - 1, 13, btn_h + 2)

        # Track & draggable thumb
        track_y = up_y + btn_h + 2
        track_h = max(20, dn_y - 2 - track_y)
        d.rectangle((sb_x + 1, track_y, sb_x + 7, track_y + track_h - 1),
                    fill=(18, 16, 24, 220), outline=(72, 66, 84, 200))
        thumb_h = max(18, int(track_h * vis_rows / total_rows))
        thumb_travel = max(1, track_h - thumb_h)
        thumb_rel_y = int(round(thumb_travel * start_row / max(1, max_scroll)))
        thumb_y = track_y + thumb_rel_y
        thumb_fill = tuple(min(255, int(c * 1.18)) for c in th.gold) if dragging else th.gold
        d.rectangle((sb_x + 1, thumb_y, sb_x + 7, thumb_y + thumb_h - 1),
                    fill=thumb_fill + (240,), outline=(255, 250, 235, 220) if dragging else (20, 16, 26, 200))
        # Subtle grip ticks in the middle of the thumb
        mid = thumb_y + thumb_h // 2
        for gy in (mid - 2, mid, mid + 2):
            if thumb_y + 2 <= gy <= thumb_y + thumb_h - 3:
                d.line((sb_x + 3, gy, sb_x + 5, gy), fill=(24, 20, 30, 210))

        rects[("stats_bones_bar", max_scroll, thumb_rel_y, thumb_h)] = (sb_x - 2, track_y, 13, track_h)
        rects[("stats_bones_area", max_scroll, bw_card, bh_card)] = (0, 0, bw_card, bh_card)
    return img, rects


def render(assets, cat, data, max_w=840, theme=None, bones_scroll=0, expand_bones=False):
    return render_with_rects(assets, cat, data, max_w=max_w, theme=theme,
                             bones_scroll=bones_scroll, expand_bones=expand_bones)[0]
