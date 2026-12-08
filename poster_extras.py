"""Poster extras: biome themes for the backdrop, and perk / spell / creature panels.

Biome themes are built from each biome's own art in the player's Noita install
(data/biome/<biome>.xml -> background_image and background_edge_* images).
"""
import random
import re

from PIL import Image, ImageEnhance, ImageStat

import render as R
from progress_data import KILL_PROXIES

# biome spawn-script name -> label used when the game has no translation for it
THEME_BIOMES = [
    ("coalmine", None), ("excavationsite", None), ("snowcave", None), ("snowcastle", None),
    ("fungicave", None), ("rainforest", None), ("rainforest_dark", None), ("vault", None),
    ("vault_frozen", None), ("crypt", None), ("wizardcave", None), ("wandcave", None),
    ("pyramid_left", "Pyramid"), ("sandcave", None), ("robobase", None), ("fungiforest", "Overgrown Cavern"),
    ("the_end", "Meat Realm"), ("lava", None), ("snowcastle_hourglass_chamber", "Hourglass Chamber"),
    ("winter_caves", "Snowy Chasm"), ("gold", "The Gold"), ("clouds", "Cloudscape"),
]

# Per-theme live animation profile: (kind, colors, description)
BIOME_ANIMATIONS = {
    "giant_tree": ("leaves", ("#7ec468", "#aedc7c", "#ffe694", "#d8f0ff"),
                   "Drifting forest leaves, sunlit pollen & sky wisps"),
    "wizard": ("arcane", ("#c9a0ff", "#78cdff", "#e8d0ff", "#9b6bff"),
               "Flickering ghostly torches & drifting arcane wisps"),
    "cave": ("embers", ("#ffaa5a", "#ffd480", "#e9c46a", "#ff8440"),
             "Warm floating cave embers & drifting dust"),
    "biome:coalmine": ("embers", ("#ffb055", "#ff7733", "#ffd888", "#d49a5a"),
                       "Rising mine lantern sparks & coal dust"),
    "biome:excavationsite": ("embers", ("#ff9c44", "#ff6622", "#e0b070", "#8c7a66"),
                             "Glowing coal pit embers & drifting ash"),
    "biome:snowcave": ("snow", ("#e8f8ff", "#b8e4ff", "#88d0ff", "#ffffff"),
                       "Gently falling snowflakes & icy wind drift"),
    "biome:snowcastle": ("sparks", ("#a8e6ff", "#ffe87a", "#ffffff", "#78c4f0"),
                         "Hiisi welding sparks & cold drifting mist"),
    "biome:fungicave": ("spores", ("#ff78d8", "#d66bff", "#78ffe0", "#ffb4ec"),
                        "Floating bioluminescent fungal spores"),
    "biome:rainforest": ("fireflies", ("#c8ff70", "#88e868", "#fff088", "#5ad460"),
                         "Wandering jungle fireflies & glowing pollen"),
    "biome:rainforest_dark": ("spores", ("#d868a8", "#9a50c8", "#ff6666", "#78446c"),
                              "Shadowy cavern motes & crimson glints"),
    "biome:vault": ("acid", ("#9eff50", "#64d840", "#ffd460", "#b8ff88"),
                    "Rising toxic fumes & industrial sparks"),
    "biome:vault_frozen": ("snow", ("#a8f4ff", "#70d8e8", "#e0fcff", "#58b8cc"),
                           "Drifting ice crystals & sub-zero frost"),
    "biome:crypt": ("wisps", ("#f0d080", "#b8a0ff", "#ffe8a8", "#8880cc"),
                    "Rising spectral wisps & temple runes"),
    "biome:wizardcave": ("arcane", ("#c9a0ff", "#78cdff", "#ff9cf0", "#9068e8"),
                         "Swirling violet mana motes & arcane sparks"),
    "biome:wandcave": ("stars", ("#90c0ff", "#ffe490", "#ffffff", "#7898ff"),
                       "Twinkling stardust & orbiting magic glints"),
    "biome:pyramid_left": ("sand", ("#f4cc74", "#e0b058", "#ffe4a0", "#c49448"),
                           "Drifting golden desert sand & sun motes"),
    "biome:sandcave": ("sand", ("#e8b478", "#d09658", "#f6d2a4", "#b47c44"),
                       "Blowing sandstone dust & warm grains"),
    "biome:robobase": ("sparks", ("#68f0ff", "#ffe060", "#ffffff", "#40c0e8"),
                       "Crackling electrical sparks & power pulses"),
    "biome:fungiforest": ("spores", ("#a4ff78", "#ff88e0", "#68ffd0", "#d8ff98"),
                          "Glowing overgrown spores & mystic mist"),
    "biome:the_end": ("lava", ("#ff5840", "#ff9848", "#ff3020", "#ffd068"),
                      "Rising hellfire embers & glowing volcanic ash"),
    "biome:lava": ("lava", ("#ff7828", "#ffb848", "#ff4018", "#ffe080"),
                   "Rising molten lava sparks & magma glow"),
    "biome:snowcastle_hourglass_chamber": ("sand", ("#f0d080", "#88e0e8", "#ffe8a8", "#c8a858"),
                                           "Slowly falling golden hourglass sands"),
    "biome:winter_caves": ("snow", ("#dceeff", "#98d4ff", "#ffffff", "#78b8ee"),
                           "Swirling blizzard snow & glacial crystals"),
    "biome:gold": ("stars", ("#ffe060", "#fff4a0", "#ffbe30", "#ffffff"),
                   "Shimmering gold glints & gleaming dust"),
    "biome:clouds": ("snow", ("#ffffff", "#d8ecff", "#b8d8ff", "#eef6ff"),
                     "Drifting cloud wisps & high-altitude mist"),
}

CELL, GAP = 20, 2


def theme_list(assets):
    """[(key, label)] for the Themes tab & poster dialog: Giant Tree default, cave, Wizards' Den, then biomes."""
    out = [
        ("giant_tree", "Giant Tree (Default)"),
        ("cave", "Classic cave"),
        ("wizard", "Wizards' Den (with torches)"),
    ]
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


def theme_animation(theme):
    """Return (kind, colors, description) for a theme key."""
    return BIOME_ANIMATIONS.get(theme, BIOME_ANIMATIONS["cave"])


def _get_scene_assets(assets):
    sa = assets.__dict__.get("_scene_assets")
    if sa is None:
        import scene
        sa = scene.SceneAssets(assets)
        assets.__dict__["_scene_assets"] = sa
    return sa


def backdrop_ex(assets, theme, w, h, seed=11, center_x=None, span_w=None, base_y=None,
                ground_y=None, pillar_pitch=None):
    """(image, light_colour, torches) for a backdrop in the chosen theme."""
    if theme == "giant_tree":
        import scene
        sa = _get_scene_assets(assets)
        img = scene.render_tree_backdrop(sa, w, h, time_name="Day",
                                         center_x=center_x, span_w=span_w, base_y=base_y,
                                         ground_y=ground_y, pillar_pitch=pillar_pitch)
        return img, (255, 224, 150), []
    if theme == "wizard":
        img, torches = R.draw_wizard_den(assets, w, h, seed=seed)
        if torches:
            img = R.add_lights(img, [(tx, ty, 70, R.GHOST_FLAME, 0.35) for tx, ty in torches])
        return img, R.WIZARD_LIGHT, torches
    if theme.startswith("biome:"):
        info = _biome_art(assets, theme[6:])
        if info:
            bg = R.tile(info["bg"], w, h, offset=(40, 20))
            mean = ImageStat.Stat(bg.convert("L")).mean[0]
            bg = ImageEnhance.Brightness(bg).enhance(max(1.0, min(3.0, 48 / max(mean, 1))))
            rock = ImageEnhance.Brightness(bg).enhance(0.55)
            ceil_h = min(h, R.CEIL_H + 18)
            ceil = rock.crop((0, 0, w, ceil_h))
            bg.paste(ceil, (0, 0), R.jagged_mask(w, ceil_h, seed, top_edge=True, rough=min(14, max(2, ceil_h // 3))))
            fl_h = min(h, R.FLOOR_H + 10)
            floor = rock.crop((0, max(0, h - fl_h), w, h))
            bg.paste(floor, (0, h - fl_h), R.jagged_mask(w, fl_h, seed + 1, False, min(8, max(2, fl_h // 3))))
            rnd = random.Random(seed)
            if info.get("top") is not None:
                e = info["top"]
                for x in range(-rnd.randint(0, e.width), w, e.width):
                    bg.alpha_composite(e, (x, R.CEIL_H - 8))
            if info.get("bottom") is not None:
                e = info["bottom"]
                for x in range(-rnd.randint(0, e.width), w, e.width):
                    bg.alpha_composite(e, (x, h - R.FLOOR_H - e.height + 6))
            return bg, _light_from(info["bg"]), []
    return R.draw_cavern(assets, None, w, h, seed=seed), (255, 170, 90), []


def backdrop(assets, theme, w, h, seed=11):
    """(image, light colour) for a poster backdrop in the chosen theme."""
    img, light, _torches = backdrop_ex(assets, theme, w, h, seed=seed)
    return img, light


def theme_thumbnail(assets, theme, w=120, h=64):
    """Cached small preview swatch of a biome theme (game pixels)."""
    cache = assets.__dict__.setdefault("_theme_thumbs", {})
    key = (theme, w, h)
    if key not in cache:
        if theme == "giant_tree":
            rw, rh = max(w * 3, 320), max(h * 3, 140)
            img, _light = backdrop(assets, theme, rw, rh, seed=17)
            cache[key] = img.resize((w, h), Image.LANCZOS)
        else:
            # Render at 2x game height so ceiling/floor edges fit nicely, then crop/resize
            rw, rh = max(w * 2, 220), max(h * 2, 140)
            img, light = backdrop(assets, theme, rw, rh, seed=17)
            img = R.add_lights(img, [(rw // 2, rh // 2, max(120, rw // 2), light, 0.4)])
            cache[key] = img.resize((w, h), Image.LANCZOS)
    return cache[key]


# ---------------------------------------------------------------- progress panels
def _compact(n):
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}m".replace(".0m", "m")
    if n >= 10_000:
        return f"{n // 1000}k"
    if n >= 1000:
        return f"{n / 1000:.1f}k".replace(".0k", "k")
    return str(n)


def _cell(cat, item, ok):
    bg = cat.bg(item) if ok else cat.bg_dim(item)
    icon = cat.icon(item) if ok else cat.ghost_icon(item)
    cell = Image.new("RGBA", (CELL, CELL))
    if bg is not None:
        cell.alpha_composite(bg, (0, 0))
    if icon is not None:
        cell.alpha_composite(icon, ((CELL - icon.width) // 2, (CELL - icon.height) // 2))
    return cell


def _grid(assets, cat, progress, items, per_row, badges, gold_col):
    """One icon grid in game-list order; creatures can carry a kill-count badge."""
    f = assets.font
    rows = (len(items) + per_row - 1) // per_row
    w = per_row * (CELL + GAP) - GAP
    h = rows * (CELL + GAP) - GAP
    img = Image.new("RGBA", (w, h))
    for n, it in enumerate(items):
        x = (n % per_row) * (CELL + GAP)
        y = (n // per_row) * (CELL + GAP)
        ok = progress.unlocked(it)
        img.alpha_composite(_cell(cat, it, ok), (x, y))
        if badges and it.kind == "enemy":
            k = progress.kills.get(it.key, 0)
            if not k:
                k = progress.kills.get(KILL_PROXIES.get(it.key, ""), 0)
            if k:
                t = _compact(k)
                tw = f.width(t) + 2
                badge = Image.new("RGBA", (tw, 9), (12, 8, 16, 215))
                f.draw(badge, (1, -1), t, gold_col)
                img.alpha_composite(badge, (x + CELL - tw, y))
    return img


SECTIONS = [("perks", "Perks"), ("spells", "Spells"), ("enemies", "Creatures")]


def render_panels(assets, cat, progress, show, badges, height, theme, theme_obj=None):
    """A column of framed perk / spell / creature panels sized to the poster's height (game pixels)."""
    th = theme_obj if theme_obj is not None else R.make_theme(assets, "cave")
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
    img = R.add_lights(img, [(img.width // 2, height // 2, max(300, height // 2), light, 0.35)])
    f = assets.font
    grids = {key: _grid(assets, cat, progress, lists[key], per_row, badges, th.gold) for key, _l in chosen}
    total = sum(title_h + g.height + 2 * pad for g in grids.values()) + gap * (len(chosen) - 1)
    y = max(24, (height - total) // 2)          # centre the stack in the column
    for key, label in chosen:
        items = lists[key]
        grid = grids[key]
        ph = title_h + grid.height + 2 * pad
        frame = R.nine_slice(th.frame, width, ph)
        frame.putalpha(frame.getchannel("A").point(lambda a: 175 if 0 < a < 250 else a))
        img.alpha_composite(frame, (12, y))
        got, tot = progress.counts(items)
        f.draw(img, (12 + pad, y + 5), label, th.gold)
        v = f"{got}/{tot}"
        f.draw(img, (12 + width - pad - f.width(v), y + 5), v, R.GREEN if got == tot else th.pale)
        img.alpha_composite(grid, (12 + (width - grid.width) // 2, y + title_h + pad))
        y += ph + gap
    return img


def render_stats_panel(assets, cat, statsdata, height, theme, theme_obj=None):
    """Render the full Stats dashboard cards (including all wand ghosts' wands) matched to poster height."""
    import stats_view
    th = theme_obj if theme_obj is not None else R.make_theme(assets, "cave")
    pad = 16
    avail_h = max(240, height - 2 * pad)
    bones_count = len(statsdata.bones)
    best = None
    for max_w in range(562, 1360, 20):
        _pos, bw, bh = stats_view.layout(max_w, bones_count=bones_count)
        # Prefer layouts that fit vertically without enlarging the poster, closest to avail_h
        overflow = max(0, bh - avail_h)
        score = (overflow, abs(bh - avail_h), bw)
        if best is None or score < best[0]:
            best = (score, max_w, bw, bh)
    max_w = best[1]
    board = stats_view.render(assets, cat, statsdata, max_w=max_w, theme=th, expand_bones=True)
    out_w = board.width + 2 * pad
    out_h = max(height, board.height + 2 * pad)
    bg, light = backdrop(assets, theme, out_w, out_h, seed=31)
    bg = R.add_lights(bg, [(out_w // 2, out_h // 2, max(300, out_h // 2), light, 0.35)])
    y0 = max(pad, (out_h - board.height) // 2)
    bg.alpha_composite(board, (pad, y0))
    return bg


def attach(poster, panels):
    """Put the panels column to the right of the poster (both in game pixels)."""
    if panels is None:
        return poster
    out = Image.new("RGBA", (poster.width + panels.width, max(poster.height, panels.height)), (0, 0, 0, 255))
    out.alpha_composite(poster, (0, 0))
    out.alpha_composite(panels, (poster.width, 0))
    return out
