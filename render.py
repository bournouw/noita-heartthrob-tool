"""Pixel-art rendering of the pillar cavern, shared by the app and the poster export.

Everything is composed at 1x "game pixel" resolution with Pillow and scaled up
with nearest-neighbour so it stays crisp.
"""
from dataclasses import dataclass
import random
from datetime import date

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from pillar_data import END_CAPS, PILLARS, SPRITE_IDS

PIECE = 48
COL_GAP = 30
LABEL_H = 34
CEIL_H = 44
FLOOR_H = 26
TOTAL = sum(len(p[2]) for p in PILLARS)
MAX_SLOTS = max(len(p[2]) for p in PILLARS)
PILLARS_W = len(PILLARS) * PIECE + (len(PILLARS) - 1) * COL_GAP
SCENE_H = CEIL_H + LABEL_H + (MAX_SLOTS + 1) * PIECE + 18 + FLOOR_H

GOLD = (233, 196, 106)
PALE = (220, 214, 200)
DIM = (130, 124, 112)
RED = (214, 110, 96)
GREEN = (140, 210, 120)

_CAVE_COLORS = (GOLD, PALE, DIM)
_WIZARD_COLORS = ((205, 165, 255), (222, 214, 236), (138, 124, 160))


@dataclass(frozen=True)
class Theme:
    """Immutable UI colour & frame bundle (safe to pass across worker threads)."""
    gold: tuple
    pale: tuple
    dim: tuple
    frame: Image.Image
    frame_hi: Image.Image


def _tint_frame(img, dark, light):
    rgb = ImageOps.colorize(img.convert("L"), dark, light).convert("RGBA")
    rgb.putalpha(img.getchannel("A"))
    return rgb


# Per-theme UI palette: (gold, pale, dim, frame_dark, frame_light, frame_hi_light)
THEME_PALETTES = {
    "giant_tree": ((246, 208, 112), (234, 236, 224), (154, 170, 174), (10, 16, 18), (166, 188, 152), (244, 208, 118)),
    "cave": ((233, 196, 106), (220, 214, 200), (130, 124, 112), None, None, None),
    "wizard": ((205, 165, 255), (222, 214, 236), (138, 124, 160), (10, 6, 16), (170, 140, 220), (210, 150, 255)),
    "biome:coalmine": ((240, 186, 104), (228, 216, 198), (144, 128, 108), (14, 10, 6), (195, 155, 105), (242, 190, 115)),
    "biome:excavationsite": ((236, 172, 92), (224, 212, 194), (138, 124, 108), (14, 11, 8), (186, 142, 98), (240, 178, 104)),
    "biome:snowcave": ((136, 216, 252), (218, 236, 246), (118, 150, 172), (6, 14, 22), (125, 188, 226), (156, 226, 255)),
    "biome:snowcastle": ((166, 210, 238), (216, 228, 238), (124, 142, 158), (10, 14, 20), (140, 174, 202), (185, 222, 248)),
    "biome:fungicave": ((244, 134, 214), (236, 214, 232), (156, 118, 150), (18, 6, 16), (206, 114, 182), (250, 146, 224)),
    "biome:rainforest": ((154, 224, 118), (218, 234, 206), (118, 148, 108), (6, 16, 8), (120, 184, 104), (162, 232, 126)),
    "biome:rainforest_dark": ((196, 132, 174), (218, 204, 214), (136, 112, 130), (14, 6, 12), (160, 104, 142), (210, 140, 186)),
    "biome:vault": ((168, 228, 120), (216, 226, 204), (126, 140, 116), (10, 14, 8), (138, 176, 114), (178, 236, 132)),
    "biome:vault_frozen": ((124, 224, 234), (212, 234, 238), (112, 148, 156), (6, 16, 18), (112, 184, 196), (144, 234, 244)),
    "biome:crypt": ((228, 196, 126), (222, 214, 228), (136, 128, 150), (12, 10, 18), (178, 156, 126), (234, 202, 136)),
    "biome:wizardcave": ((205, 165, 255), (222, 214, 236), (138, 124, 160), (10, 6, 16), (170, 140, 220), (210, 150, 255)),
    "biome:wandcave": ((148, 188, 255), (218, 226, 246), (120, 134, 172), (8, 10, 22), (132, 162, 224), (168, 204, 255)),
    "biome:pyramid_left": ((244, 204, 116), (236, 224, 196), (156, 138, 106), (18, 12, 6), (204, 168, 102), (248, 212, 126)),
    "biome:sandcave": ((236, 182, 118), (232, 218, 198), (150, 132, 110), (18, 11, 6), (196, 150, 102), (242, 190, 128)),
    "biome:robobase": ((118, 226, 242), (214, 230, 236), (116, 142, 152), (8, 14, 18), (110, 182, 204), (140, 234, 250)),
    "biome:fungiforest": ((170, 238, 142), (224, 236, 218), (124, 154, 124), (8, 18, 10), (134, 198, 128), (184, 246, 156)),
    "biome:the_end": ((248, 124, 104), (238, 212, 206), (158, 114, 108), (20, 6, 6), (204, 104, 92), (252, 138, 116)),
    "biome:lava": ((255, 162, 82), (242, 218, 198), (164, 122, 98), (22, 8, 4), (218, 126, 72), (255, 174, 96)),
    "biome:snowcastle_hourglass_chamber": ((236, 204, 134), (224, 224, 214), (140, 138, 126), (12, 12, 14), (188, 166, 122), (242, 212, 144)),
    "biome:winter_caves": ((156, 222, 255), (222, 236, 248), (124, 152, 176), (8, 14, 24), (136, 190, 230), (170, 230, 255)),
    "biome:gold": ((255, 220, 96), (246, 236, 196), (168, 148, 92), (20, 14, 4), (224, 186, 86), (255, 228, 112)),
    "biome:clouds": ((204, 228, 255), (232, 238, 248), (144, 158, 182), (10, 14, 24), (166, 194, 228), (212, 234, 255)),
}


def make_theme(assets, name):
    """Return a cached immutable Theme for 'cave', 'wizard', or any 'biome:<script>' key."""
    cache = assets.__dict__.setdefault("_themes", {})
    if name not in cache:
        base_frame = assets.__dict__.setdefault("_base_frame", assets.frame)
        base_frame_hi = assets.__dict__.setdefault("_base_frame_hi", assets.frame_hi)
        spec = THEME_PALETTES.get(name, THEME_PALETTES["cave"])
        gold, pale, dim, fd, fl, fhi = spec
        if fd is None:
            cache[name] = Theme(gold, pale, dim, frame=base_frame, frame_hi=base_frame_hi)
        else:
            cache[name] = Theme(
                gold, pale, dim,
                frame=_tint_frame(base_frame, fd, fl),
                frame_hi=_tint_frame(base_frame_hi, fd, fhi),
            )
    return cache[name]


def _resolve_theme(assets, theme=None):
    if theme is not None:
        return theme
    return Theme(GOLD, PALE, DIM, assets.frame, assets.frame_hi)


def hex_rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def tile(tex, w, h, offset=(0, 0)):
    out = Image.new("RGBA", (w, h))
    tw, th = tex.size
    ox, oy = offset[0] % tw, offset[1] % th
    for y in range(-oy, h, th):
        for x in range(-ox, w, tw):
            out.paste(tex, (x, y))
    return out


def darken(img, f):
    return ImageEnhance.Brightness(img).enhance(f)


def nine_slice(src, w, h, c=4):
    """Stretch a small 9-piece frame image (Noita UI style) to w x h."""
    sw, sh = src.size
    out = Image.new("RGBA", (w, h))
    mid_w, mid_h = max(1, w - 2 * c), max(1, h - 2 * c)
    pieces = {
        (0, 0): (0, 0, c, c), (1, 0): (c, 0, sw - c, c), (2, 0): (sw - c, 0, sw, c),
        (0, 1): (0, c, c, sh - c), (1, 1): (c, c, sw - c, sh - c), (2, 1): (sw - c, c, sw, sh - c),
        (0, 2): (0, sh - c, c, sh), (1, 2): (c, sh - c, sw - c, sh), (2, 2): (sw - c, sh - c, sw, sh),
    }
    xs = [(0, c), (c, mid_w), (w - c, c)]
    ys = [(0, c), (c, mid_h), (h - c, c)]
    for (i, j), box in pieces.items():
        part = src.crop(box).resize((xs[i][1], ys[j][1]), Image.NEAREST)
        out.paste(part, (xs[i][0], ys[j][0]))
    return out


def jagged_mask(w, h, seed, top_edge, rough=10):
    """Mask for a rock band whose free edge is a rough cave outline."""
    rnd = random.Random(seed)
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    y = rough / 2
    for x in range(0, w, 3):
        y = max(1, min(rough, y + rnd.choice((-2, -1, 0, 0, 1, 2))))
        if rnd.random() < 0.04:  # occasional stalactite / rock spike
            spike = rnd.randint(rough, rough * 2)
        else:
            spike = 0
        if top_edge:  # band hangs from the top; edge is at the bottom
            d.rectangle((x, 0, x + 2, h - rough + y + spike), fill=255)
        else:
            d.rectangle((x, rough - y - spike, x + 2, h), fill=255)
    return m


def _radial_mask_small(sw, sh, small, cx, cy, r, strength):
    g = Image.new("L", (sw, sh), 0)
    d = ImageDraw.Draw(g)
    steps = 24
    cx_s, cy_s = cx / small, cy / small
    for i in range(steps, 0, -1):
        rr = r * i / steps / small
        v = int(255 * strength * (1 - i / steps) ** 1.6)
        d.ellipse((cx_s - rr, cy_s - rr * 0.8, cx_s + rr, cy_s + rr * 0.8), fill=v)
    return g


def radial_light(w, h, cx, cy, r, color, strength):
    """Warm additive light falloff, like torchlight in a cave."""
    small = 4
    sw, sh = max(1, w // small), max(1, h // small)
    g = _radial_mask_small(sw, sh, small, cx, cy, r, strength)
    g = g.resize((w, h), Image.BILINEAR).filter(ImageFilter.GaussianBlur(6))
    rgb = ImageOps.colorize(g, (0, 0, 0), color)
    out = rgb.convert("RGBA")
    out.putalpha(g)
    return out


def add_light(base, light):
    rgb = ImageChops.add(base.convert("RGB"), light.convert("RGB"))
    out = rgb.convert("RGBA")
    out.putalpha(base.getchannel("A"))
    return out


def add_lights(base, lights):
    """Accumulate multiple (cx, cy, r, color, strength) lights in one low-res pass."""
    if not lights:
        return base
    w, h = base.size
    small = 4
    sw, sh = max(1, w // small), max(1, h // small)
    acc = Image.new("RGB", (sw, sh), (0, 0, 0))
    for cx, cy, r, color, strength in lights:
        g = _radial_mask_small(sw, sh, small, cx, cy, r, strength)
        acc = ImageChops.add(acc, ImageOps.colorize(g, (0, 0, 0), color))
    acc = acc.filter(ImageFilter.GaussianBlur(1.5)).resize((w, h), Image.BILINEAR)
    rgb = ImageChops.add(base.convert("RGB"), acc)
    out = rgb.convert("RGBA")
    out.putalpha(base.getchannel("A"))
    return out


def vignette(w, h, strength=0.75):
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    steps = 30
    for i in range(steps):
        f = i / steps
        d.rectangle((f * w * 0.18, f * h * 0.18, w - f * w * 0.18, h - f * h * 0.18),
                    fill=int(255 * (1 - (1 - f) ** 2 * strength)))
    return m.filter(ImageFilter.GaussianBlur(20))


class PieceArt:
    """Pre-processed piece sprites: lit (unlocked) and ghost (missing)."""

    def __init__(self, assets):
        self.lit, self.ghost = {}, {}
        for flag, pid in SPRITE_IDS.items():
            spr = assets.pieces[pid]
            self.lit[flag] = ImageEnhance.Contrast(ImageEnhance.Brightness(spr).enhance(2.1)).enhance(1.15)
            g = ImageEnhance.Brightness(spr.convert("LA").convert("RGBA")).enhance(0.9)
            a = g.getchannel("A").point(lambda v: v * 38 // 100)
            g.putalpha(a)
            self.ghost[flag] = g
        self.part = ImageEnhance.Brightness(assets.part).enhance(1.6)
        pg = self.part.copy()
        pg.putalpha(pg.getchannel("A").point(lambda v: v * 30 // 100))
        self.part_ghost = pg
        self.ends = [ImageEnhance.Brightness(e).enhance(1.9) for e in assets.ends]


def draw_text_center(font, img, cx, y, text, color):
    font.draw(img, (cx - font.width(text) // 2, y), text, color)


def draw_cavern(assets, art, w, h, seed=7):
    """Background: cave wall, ceiling, floor, torchlight. Returns RGBA image."""
    bg = tile(assets.bg_cave, w, h, offset=(80, 30))
    far = tile(assets.bg_far, w, h, offset=(0, 90))
    bg = Image.blend(darken(far, 0.55), darken(bg, 0.85), 0.65)
    # ceiling
    ceil = darken(tile(assets.rock, w, CEIL_H + 18, (seed * 13, 0)), 0.9)
    bg.paste(ceil, (0, 0), jagged_mask(w, CEIL_H + 18, seed, top_edge=True, rough=14))
    # floor
    floor = darken(tile(assets.rock_dark, w, FLOOR_H + 10, (seed * 7, 0)), 1.05)
    bg.paste(floor, (0, h - FLOOR_H - 10), jagged_mask(w, FLOOR_H + 10, seed + 1, top_edge=False, rough=8))
    return bg


def pillar_layout(x0, floor_y):
    """Yield (pillar_index, piece_index, x, y) for every slot (bottom to top)."""
    for pi, (_n, _c, pieces) in enumerate(PILLARS):
        x = x0 + pi * (PIECE + COL_GAP)
        for i in range(len(pieces)):
            yield pi, i, x, floor_y - (i + 1) * PIECE


def draw_pillars(img, assets, art, flags, x0, floor_y, glow=True, col_gap=COL_GAP, theme=None):
    """Draw the six pillars onto img. Returns {(pi, i): (x, y, w, h)} hit boxes."""
    th = _resolve_theme(assets, theme)
    boxes = {}
    if glow:
        glow_layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow_layer)
        for pi, (_name, color, pieces) in enumerate(PILLARS):
            x = x0 + pi * (PIECE + col_gap)
            rgb = hex_rgb(color)
            for i, (flag, *_rest) in enumerate(pieces):
                y = floor_y - (i + 1) * PIECE
                if flag in flags:
                    gd.rectangle((x + 6, y + 6, x + PIECE - 6, y + PIECE - 6), fill=rgb + (120,))
        glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(10))
        img.alpha_composite(glow_layer)

    for pi, (name, color, pieces) in enumerate(PILLARS):
        x = x0 + pi * (PIECE + col_gap)
        got = sum(1 for p in pieces if p[0] in flags)
        for i, (flag, *_rest) in enumerate(pieces):
            y = floor_y - (i + 1) * PIECE
            unlocked = flag in flags
            if not unlocked:
                # faint empty pillar segment behind the ghost of the missing piece
                img.alpha_composite(art.part_ghost, (x, y))
            img.alpha_composite(art.lit[flag] if unlocked else art.ghost[flag], (x, y))
            boxes[(pi, i)] = (x, y, PIECE, PIECE)
        top_y = floor_y - (len(pieces) + 1) * PIECE
        img.alpha_composite(art.ends[END_CAPS[pi] - 1], (x, top_y))
        # label above the cap
        f = assets.font
        lines = f.wrap(name, PIECE + min(col_gap, 60) - 4)[:2]
        ly = top_y - 6 - len(lines) * 10 - 10
        for k, ln in enumerate(lines):
            draw_text_center(f, img, x + PIECE // 2, ly + k * 10, ln, hex_rgb(color))
        count = f"{got}/{len(pieces)}"
        draw_text_center(f, img, x + PIECE // 2, ly + len(lines) * 10,
                         count, GREEN if got == len(pieces) else th.pale)
    return boxes


def draw_title(img, assets, cx, y, unlocked, theme=None):
    th = _resolve_theme(assets, theme)
    fb = assets.font_big
    title = "Pillars of Achievement"
    draw_text_center(fb, img, cx, y, title, th.gold)
    sub = f"{unlocked} / {TOTAL} pieces raised"
    draw_text_center(assets.font, img, cx, y + 17, sub, th.pale)


def draw_watermark(assets, img, theme=None):
    """Draw a compact bottom-left app watermark with the Heart Mage icon, name, and repo URL."""
    th = _resolve_theme(assets, theme)
    f = assets.font
    title = "Noita Heartthrob Tool"
    url = "github.com/bournouw/noita-heartthrob-tool"
    icon = assets.__dict__.get("_watermark_icon")
    if icon is None:
        try:
            raw = assets.wak.image("data/ui_gfx/animal_icons/wizard_hearty.png")
            bb = raw.getbbox()
            if bb:
                raw = raw.crop(bb)
            icon = raw
        except KeyError:
            icon = False
        assets._watermark_icon = icon
    ic_w = (icon.width + 6) if icon else 0
    ic_h = icon.height if icon else 0
    txt_w = max(f.width(title), f.width(url))
    pad_x, pad_y = 6, 5
    w = pad_x * 2 + ic_w + txt_w
    h = max(pad_y * 2 + 19, pad_y * 2 + ic_h)
    box = nine_slice(th.frame, w, h)
    box.putalpha(box.getchannel("A").point(lambda a: 205 if 0 < a < 250 else a))
    if icon:
        box.alpha_composite(icon, (pad_x, (h - ic_h) // 2))
    tx = pad_x + ic_w
    ty = (h - 19) // 2
    f.draw(box, (tx, ty), title, th.gold)
    f.draw(box, (tx, ty + 10), url, th.pale)
    margin = 8
    out = img.copy() if img.mode == "RGBA" else img.convert("RGBA")
    out.alpha_composite(box, (margin, max(0, out.height - h - margin)))
    return out


def panel(assets, w, h, theme=None):
    th = _resolve_theme(assets, theme)
    return nine_slice(th.frame, w, h)


# ---------------------------------------------------------------- poster
def render_poster(assets, flags, stat_rows, save_label="", scale=4, stats=None,
                  backdrop=None, art=None, theme=None, include_plaque=True, stat_sections=None):
    """Large shareable image: cavern with pillars plus an optional stats plaque."""
    th = theme if theme is not None else make_theme(assets, "cave")
    art = art if art is not None else PieceArt(assets)
    secs = stat_sections if stat_sections is not None else {"pillars_breakdown", "deadliest_foes", "most_slain"}
    unlocked = sum(1 for _n, _c, ps in PILLARS for p in ps if p[0] in flags)
    plaque_w = 250
    margin = 36
    w = (margin + PILLARS_W + margin + plaque_w + margin) if include_plaque else (margin + PILLARS_W + margin)
    h = SCENE_H + 40
    if backdrop is not None:       # themed backdrop: (image, light colour)
        img, light_col = backdrop(w, h)
    else:
        img, light_col = draw_cavern(assets, art, w, h, seed=11), (255, 170, 90)
    floor_y = h - FLOOR_H - 4
    x0 = margin
    img = add_lights(img, [(x0 + PILLARS_W // 2, floor_y - 260, 420, light_col, 0.55)])
    draw_pillars(img, assets, art, flags, x0, floor_y, theme=th)
    draw_title(img, assets, x0 + PILLARS_W // 2, 10, unlocked, theme=th)

    if include_plaque:
        # stats plaque
        px = w - margin - plaque_w
        py = CEIL_H + 26
        ph = h - py - FLOOR_H - 30
        img.alpha_composite(panel(assets, plaque_w, ph, theme=th), (px, py))
        f, fb = assets.font, assets.font_big
        y = py + 10
        draw_text_center(fb, img, px + plaque_w // 2, y, "Chronicle", th.gold)
        y += 22
        if save_label:
            draw_text_center(f, img, px + plaque_w // 2, y, f.fit(save_label, plaque_w - 20), th.dim)
            y += 14
        pct = round(100 * unlocked / TOTAL)
        draw_text_center(fb, img, px + plaque_w // 2, y + 2, f"{pct}%", GREEN if pct == 100 else th.pale)
        y += 22
        # progress bar
        bx, bw = px + 14, plaque_w - 28
        d = ImageDraw.Draw(img)
        d.rectangle((bx, y, bx + bw, y + 5), fill=(30, 28, 24, 255), outline=(148, 128, 100, 255))
        d.rectangle((bx + 1, y + 1, bx + 1 + int((bw - 2) * unlocked / TOTAL), y + 4), fill=th.gold + (255,))
        y += 16
        # per pillar
        if "pillars_breakdown" in secs:
            for name, color, ps in PILLARS:
                got = sum(1 for p in ps if p[0] in flags)
                f.draw(img, (px + 14, y), name, hex_rgb(color))
                val = f"{got}/{len(ps)}"
                f.draw(img, (px + plaque_w - 14 - f.width(val), y), val, GREEN if got == len(ps) else th.pale)
                y += 11
        visible_rows = [(lbl, val) for lbl, val in (stat_rows or ()) if lbl != "Pillar pieces"]
        if visible_rows:
            y += 8
            d.line((px + 14, y, px + plaque_w - 14, y), fill=(148, 128, 100, 160))
            y += 8
            for label, value in visible_rows:
                if y > py + ph - 30:
                    break
                f.draw(img, (px + 14, y), label, th.dim)
                value = f.fit(value, plaque_w - 28 - f.width(label) - 8)
                f.draw(img, (px + plaque_w - 14 - f.width(value), y), value, th.pale)
                y += 11
        for sec_key, title, items in (("deadliest_foes", "Deadliest foes", (stats or {}).get("nemeses")),
                                      ("most_slain", "Most slain", (stats or {}).get("victims"))):
            if sec_key not in secs or not items or y > py + ph - 70:
                continue
            y += 8
            d.line((px + 14, y, px + plaque_w - 14, y), fill=(148, 128, 100, 160))
            y += 8
            f.draw(img, (px + 14, y), title, th.gold)
            y += 13
            for k, (who, n) in enumerate(items, 1):
                f.draw(img, (px + 14, y), f.fit(f"{k}. {who}", plaque_w - 90), th.pale)
                val = f"{n:,}"
                f.draw(img, (px + plaque_w - 14 - f.width(val), y), val, th.dim)
                y += 11
        foot = f"Recorded {date.today().strftime('%d %b %Y')}"
        draw_text_center(f, img, px + plaque_w // 2, py + ph - 16, foot, th.dim)

    img = Image.composite(img, Image.new("RGBA", img.size, (0, 0, 0, 255)), vignette(w, h, 0.55))
    return img if scale == 1 else img.resize((w * scale, h * scale), Image.NEAREST)


# ---------------------------------------------------------------- Wizards' Den theme (app window)
WIZARD_LIGHT = (175, 105, 255)      # violet glow of the den
GHOST_FLAME = (120, 205, 255)       # ghostly torch light


def set_theme(assets, name):
    """Switch the shared accent colours / UI frames: 'wizard' for the app window, 'cave' for posters."""
    global GOLD, PALE, DIM
    th = make_theme(assets, name)
    GOLD, PALE, DIM = th.gold, th.pale, th.dim
    assets.frame, assets.frame_hi = th.frame, th.frame_hi
    return th


def draw_wizard_den(assets, w, h, seed=5):
    """Backdrop for the app window: the Wizards' Den, built from the game's own biome art.
    Returns (image, [(x, y) of each hanging torch flame])."""
    wz = assets.wizard()
    rnd = random.Random(seed)
    bg = tile(wz["bg"], w, h, offset=(60, 30))
    bg = ImageEnhance.Brightness(bg).enhance(1.35)
    bg = Image.blend(bg, Image.new("RGBA", (w, h), (60, 26, 96, 255)), 0.22)
    # purple rock ceiling and floor with the den's ragged edge silhouettes
    rock = ImageEnhance.Brightness(tile(wz["rock"], w, CEIL_H + 18, (seed * 11, 0))).enhance(0.95)
    bg.paste(rock, (0, 0), jagged_mask(w, CEIL_H + 18, seed, top_edge=True, rough=14))
    edge = wz["edge_top"]
    for x in range(-rnd.randint(0, edge.width), w, edge.width):
        bg.alpha_composite(edge, (x, CEIL_H - 8))
    floor = tile(wz["rock"], w, FLOOR_H + 10, (seed * 5, 0))
    bg.paste(floor, (0, h - FLOOR_H - 10), jagged_mask(w, FLOOR_H + 10, seed + 1, top_edge=False, rough=8))
    eb = wz["edge_bottom"]
    for x in range(-rnd.randint(0, eb.width), w, eb.width):
        bg.alpha_composite(eb, (x, h - FLOOR_H - eb.height + 6))
    # banners and ghostly torches hanging from the ceiling
    torches = []
    x = rnd.randint(20, 60)
    while x < w - 30:
        if rnd.random() < 0.55:
            d = rnd.choice(wz["drapes"])
            bg.alpha_composite(d, (x, CEIL_H - 6))
            x += d.width + rnd.randint(70, 140)
        else:
            chain_len = rnd.randint(4, 9)
            ch = wz["torch_chain"]
            y = CEIL_H - 4
            for _ in range(chain_len):
                bg.alpha_composite(ch, (x + 4, y))
                y += ch.height
            base, flame = wz["torch_base"], wz["torch_flame"]
            bg.alpha_composite(base, (x, y))
            bg.alpha_composite(flame, (x - 1, y - flame.height + 6))
            torches.append((x + 5, y - 4))
            x += rnd.randint(110, 190)
    return bg, torches
