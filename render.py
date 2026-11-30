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


def _violet(img, dark, light):
    rgb = ImageOps.colorize(img.convert("L"), dark, light).convert("RGBA")
    rgb.putalpha(img.getchannel("A"))
    return rgb


def make_theme(assets, name):
    """Return a cached immutable Theme ('cave' or 'wizard') without mutating global state."""
    cache = assets.__dict__.setdefault("_themes", {})
    if name not in cache:
        base_frame = assets.__dict__.setdefault("_base_frame", assets.frame)
        base_frame_hi = assets.__dict__.setdefault("_base_frame_hi", assets.frame_hi)
        if name == "wizard":
            cache[name] = Theme(
                *_WIZARD_COLORS,
                frame=_violet(base_frame, (10, 6, 16), (170, 140, 220)),
                frame_hi=_violet(base_frame_hi, (14, 6, 24), (210, 150, 255)),
            )
        else:
            cache[name] = Theme(*_CAVE_COLORS, frame=base_frame, frame_hi=base_frame_hi)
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


def panel(assets, w, h, theme=None):
    th = _resolve_theme(assets, theme)
    return nine_slice(th.frame, w, h)


# ---------------------------------------------------------------- poster
def render_poster(assets, flags, stat_rows, save_label="", scale=4, stats=None,
                  backdrop=None, art=None, theme=None):
    """Large shareable image: cavern with pillars plus a stats plaque."""
    th = theme if theme is not None else make_theme(assets, "cave")
    art = art if art is not None else PieceArt(assets)
    unlocked = sum(1 for _n, _c, ps in PILLARS for p in ps if p[0] in flags)
    plaque_w = 250
    margin = 36
    w = margin + PILLARS_W + margin + plaque_w + margin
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
    for name, color, ps in PILLARS:
        got = sum(1 for p in ps if p[0] in flags)
        f.draw(img, (px + 14, y), name, hex_rgb(color))
        val = f"{got}/{len(ps)}"
        f.draw(img, (px + plaque_w - 14 - f.width(val), y), val, GREEN if got == len(ps) else th.pale)
        y += 11
    y += 8
    d.line((px + 14, y, px + plaque_w - 14, y), fill=(148, 128, 100, 160))
    y += 8
    for label, value in stat_rows:
        if label == "Pillar pieces":
            continue
        if y > py + ph - 30:
            break
        f.draw(img, (px + 14, y), label, th.dim)
        value = f.fit(value, plaque_w - 28 - f.width(label) - 8)
        f.draw(img, (px + plaque_w - 14 - f.width(value), y), value, th.pale)
        y += 11
    for title, items in (("Deadliest foes", (stats or {}).get("nemeses")),
                         ("Most slain", (stats or {}).get("victims"))):
        if not items or y > py + ph - 70:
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
