"""Poster extras: biome themes for the backdrop, and perk / spell / creature panels.

Biome themes are built from each biome's own art in the player's Noita install
(data/biome/<biome>.xml -> background_image and background_edge_* images).
"""
import random
import re

from PIL import Image, ImageDraw, ImageEnhance, ImageStat

import render as R

# biome spawn-script name -> label used when the game has no translation for it
THEME_BIOMES = [
    ("coalmine", None), ("excavationsite", None), ("snowcave", None), ("snowcastle", None),
    ("fungicave", None), ("rainforest", None), ("rainforest_dark", None), ("vault", None),
    ("vault_frozen", None), ("crypt", None), ("wizardcave", None), ("wandcave", None),
    ("pyramid_left", "Pyramid"), ("sandcave", None), ("robobase", None), ("fungiforest", "Overgrown Cavern"),
    ("the_end", "Meat Realm"), ("lava", None), ("snowcastle_hourglass_chamber", "Hourglass Chamber"),
]

CELL, GAP = 20, 2


def theme_list(assets):
    """[(key, label)] for the poster dialog: classic cave, Wizards' Den, then one per biome."""
    out = [("cave", "Classic cave"), ("wizard", "Wizards' Den (with torches)")]
    seen = set()
    for script, fallback in THEME_BIOMES:
        info = _biome_art(assets, script)
        if not info or info["bg_path"] in seen:
            continue
        seen.add(info["bg_path"])
        name = assets.names_biome(script) or fallback or script.replace("_", " ").title()
        out.append(("biome:" + script, name[:1].upper() + name[1:]))
    return out


def _biome_art(assets, script):
    cache = assets.__dict__.setdefault("_biome_art_cache", {})
    if script in cache:
        return cache[script]
    info = None
    try:
        xml = assets.wak.read(f"data/biome/{script}.xml").decode("utf-8", "replace")
        m = re.search(r'background_image="([^"]+)"', xml)
        if m and m.group(1) not in ("", "0"):
            info = {"bg_path": m.group(1), "bg": assets.wak.image(m.group(1))}
            for edge in ("top", "bottom"):
                e = re.search(rf'background_edge_{edge}="([^"]+)"', xml)
                try:
                    info[edge] = assets.wak.image(e.group(1)) if e else None
                except KeyError:
                    info[edge] = None
    except KeyError:
        info = None
    cache[script] = info
    return info


def _light_from(img):
    """A glow colour that suits a backdrop: its average hue, brightened."""
    r, g, b = ImageStat.Stat(img.convert("RGB")).mean
    m = max(r, g, b, 1)
    col = [c / m * 255 for c in (r, g, b)]
    return tuple(int(c * 0.7 + 255 * 0.3) for c in col)


def backdrop(assets, theme, w, h, seed=11):
    """(image, light colour) for a poster backdrop in the chosen theme."""
    if theme == "wizard":
        img, torches = R.draw_wizard_den(assets, w, h, seed=seed)
        for tx, ty in torches:
            img = R.add_light(img, R.radial_light(w, h, tx, ty, 70, R.GHOST_FLAME, 0.35))
        return img, R.WIZARD_LIGHT
    if theme.startswith("biome:"):
        info = _biome_art(assets, theme[6:])
        if info:
            bg = R.tile(info["bg"], w, h, offset=(40, 20))
            mean = ImageStat.Stat(bg.convert("L")).mean[0]
            bg = ImageEnhance.Brightness(bg).enhance(max(1.0, min(3.0, 48 / max(mean, 1))))
            rock = ImageEnhance.Brightness(bg).enhance(0.55)
            ceil = rock.crop((0, 0, w, R.CEIL_H + 18))
            bg.paste(ceil, (0, 0), R.jagged_mask(w, R.CEIL_H + 18, seed, top_edge=True, rough=14))
            floor = rock.crop((0, 0, w, R.FLOOR_H + 10))
            bg.paste(floor, (0, h - R.FLOOR_H - 10), R.jagged_mask(w, R.FLOOR_H + 10, seed + 1, False, 8))
            rnd = random.Random(seed)
            if info.get("top") is not None:
                e = info["top"]
                for x in range(-rnd.randint(0, e.width), w, e.width):
                    bg.alpha_composite(e, (x, R.CEIL_H - 8))
            if info.get("bottom") is not None:
                e = info["bottom"]
                for x in range(-rnd.randint(0, e.width), w, e.width):
                    bg.alpha_composite(e, (x, h - R.FLOOR_H - e.height + 6))
            return bg, _light_from(info["bg"])
    return R.draw_cavern(assets, None, w, h, seed=seed), (255, 170, 90)


# ---------------------------------------------------------------- progress panels
def _compact(n):
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}m".replace(".0m", "m")
    if n >= 10_000:
        return f"{n // 1000}k"
    if n >= 1000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return str(n)


def _cell(cat, item, ok, ghost_cache):
    bg = cat.bg(item)
    icon = cat.icon(item)
    cell = Image.new("RGBA", (CELL, CELL))
    if bg is not None:
        cell.alpha_composite(bg if ok else ImageEnhance.Brightness(bg).enhance(0.35), (0, 0))
    if icon is not None:
        if not ok:
            g = ghost_cache.get(item.icon)
            if g is None:
                g = ImageEnhance.Brightness(icon.convert("LA").convert("RGBA")).enhance(0.45)
                g.putalpha(icon.getchannel("A").point(lambda v: v * 55 // 100))
                ghost_cache[item.icon] = g
            icon = g
        cell.alpha_composite(icon, ((CELL - icon.width) // 2, (CELL - icon.height) // 2))
    return cell


def _grid(assets, cat, progress, items, per_row, badges):
    """One icon grid in game-list order; creatures can carry a kill-count badge."""
    f = assets.font
    rows = (len(items) + per_row - 1) // per_row
    w = per_row * (CELL + GAP) - GAP
    h = rows * (CELL + GAP) - GAP
    img = Image.new("RGBA", (w, h))
    ghosts = {}
    for n, it in enumerate(items):
        x = (n % per_row) * (CELL + GAP)
        y = (n // per_row) * (CELL + GAP)
        ok = progress.unlocked(it)
        img.alpha_composite(_cell(cat, it, ok, ghosts), (x, y))
        if badges and it.kind == "enemy":
            k = progress.kills.get(it.key, 0)
            if not k:
                from progress_data import KILL_PROXIES
                k = progress.kills.get(KILL_PROXIES.get(it.key, ""), 0)
            if k:
                t = _compact(k)
                tw = f.width(t) + 2
                badge = Image.new("RGBA", (tw, 9), (12, 8, 16, 215))
                f.draw(badge, (1, -1), t, R.GOLD)
                img.alpha_composite(badge, (x + CELL - tw, y))
    return img


SECTIONS = [("perks", "Perks"), ("spells", "Spells"), ("enemies", "Creatures")]


def render_panels(assets, cat, progress, show, badges, height, theme):
    """A column of framed perk / spell / creature panels sized to the poster's height (game pixels)."""
    chosen = [(k, label) for k, label in SECTIONS if k in show]
    if not chosen:
        return None
    lists = {"perks": cat.perks, "spells": cat.spells, "enemies": cat.enemies}
    pad, title_h, gap = 8, 14, 8
    avail = height - 2 * 24 - gap * (len(chosen) - 1) - len(chosen) * (title_h + 2 * pad)

    def need(width):
        per = max(1, (width - 2 * pad + GAP) // (CELL + GAP))
        return sum(((len(lists[k]) + per - 1) // per) * (CELL + GAP) for k, _ in chosen), per

    width = 200
    while need(width)[0] > avail and width < 2400:
        width += CELL + GAP
    per_row = need(width)[1]
    img, light = backdrop(assets, theme, width + 24, height, seed=23)
    img = R.add_light(img, R.radial_light(img.width, height, img.width // 2, height // 2,
                                          max(300, height // 2), light, 0.35))
    f = assets.font
    grids = {key: _grid(assets, cat, progress, lists[key], per_row, badges) for key, _l in chosen}
    total = sum(title_h + g.height + 2 * pad for g in grids.values()) + gap * (len(chosen) - 1)
    y = max(24, (height - total) // 2)          # centre the stack in the column
    for key, label in chosen:
        items = lists[key]
        grid = grids[key]
        ph = title_h + grid.height + 2 * pad
        frame = R.nine_slice(assets.frame, width, ph)
        frame.putalpha(frame.getchannel("A").point(lambda a: 175 if 0 < a < 250 else a))
        img.alpha_composite(frame, (12, y))
        got, tot = progress.counts(items)
        f.draw(img, (12 + pad, y + 5), label, R.GOLD)
        v = f"{got}/{tot}"
        f.draw(img, (12 + width - pad - f.width(v), y + 5), v, R.GREEN if got == tot else R.PALE)
        img.alpha_composite(grid, (12 + (width - grid.width) // 2, y + title_h + pad))
        y += ph + gap
    return img


def attach(poster, panels):
    """Put the panels column to the right of the poster (both in game pixels)."""
    if panels is None:
        return poster
    out = Image.new("RGBA", (poster.width + panels.width, max(poster.height, panels.height)), (0, 0, 0, 255))
    out.alpha_composite(poster, (0, 0))
    out.alpha_composite(panels, (poster.width, 0))
    return out
