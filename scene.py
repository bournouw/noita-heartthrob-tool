"""Reconstruct the in-game pillar site on top of the Giant Tree.

Geometry follows the game: the Giant Tree pixel scene (data/biome_impl/spliced/
tree*.png) contains the pillar spawn pixel (colour c2d0b4), and spawn_pillars()
in mountain_tree.lua places six pillars 110 px apart around it. One plain segment
goes under ground level and three plain segments above it, then one stone for
every unlocked piece (no gaps), then the end cap.

The player is drawn from the game's own player sprites, with the permanent
cosmetics the save has earned and, when available, the wand from player.xml.
"""
import io
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date

from PIL import Image, ImageDraw, ImageEnhance

import render as R
from pillar_data import END_CAPS, PILLARS, SPRITE_IDS

SPAWN_COLOR = (0xC2, 0xD0, 0xB4)
PIECE = 48
TIMES = {"Day": 0, "Sunset": 1, "Night": 2, "Dawn": 3}


class SceneAssets:
    """Extra game data needed for the scene, loaded lazily from data.wak."""

    def __init__(self, assets):
        self.a = assets
        self.wak = assets.wak
        w = self.wak
        base = "data/biome_impl/spliced/"
        self.tree_mat = w.image(base + "tree.png")
        self.tree_vis = w.image(base + "tree_visual.png")
        self.colors = Image.open(io.BytesIO(w.read("data/weather_gfx/parallax_colors.bmp"))).convert("RGB")
        g = "data/weather_gfx/"
        self.clouds1 = w.image(g + "parallax_clounds_01.png")
        self.clouds2 = w.image(g + "parallax_clounds_02.png")
        self.mount1 = w.image(g + "parallax_mountains_01.png")
        self.mount2 = w.image(g + "parallax_mountains_02.png")
        self.player = w.image("data/enemies_gfx/player.png")
        self.layers = {k: w.image(f"data/enemies_gfx/{k}.png")
                       for k in ("player_hat2", "player_amulet", "player_amulet_gem")}
        self.arm = w.image("data/enemies_gfx/player_arm.png")
        try:
            self.fade = ImageEnhance.Brightness(
                w.image("data/biome_impl/pillars/pillar_part_fade.png")
            ).enhance(1.35)
        except KeyError:
            self.fade = None
        self.art_part = ImageEnhance.Brightness(assets.part).enhance(1.25)
        self.lit_pieces = {pid: ImageEnhance.Brightness(spr).enhance(1.35) for pid, spr in assets.pieces.items()}
        self.lit_ends = [ImageEnhance.Brightness(e).enhance(1.35) for e in assets.ends]
        self.spawn = self._find_spawn()
        self._palettes = {}
        sx, sy = self.spawn
        inc = 110
        count = len(PILLARS)
        self.pillar_xs = [int(sx - count * inc * 0.5 + i * inc) for i in range(count)]
        self.standing_spot = _standing_spot(self.tree_mat, self.pillar_xs, sy)

    def _find_spawn(self):
        m = self.tree_mat.convert("RGB")
        raw = m.tobytes()
        needle = bytes(SPAWN_COLOR)
        pos = raw.find(needle)
        while pos != -1:
            if pos % 3 == 0:
                idx = pos // 3
                return idx % m.width, idx // m.width
            pos = raw.find(needle, pos + 1)
        return 512, 117

    def palette(self, time_name):
        """Sky colours from the game's parallax colour table."""
        if time_name in self._palettes:
            return self._palettes[time_name]
        col = TIMES.get(time_name, 0) * 128
        c = self.colors

        def row(y):
            # most common colour in that bar segment, ignoring the label/tick pixels
            seg = c.crop((col + 2, y - 2, col + 126, y + 3))
            cnt = Counter(p for p in seg.getdata() if p not in ((255, 255, 255), (0, 0, 0)))
            return cnt.most_common(1)[0][0] if cnt else c.getpixel((col + 5, y))

        pal = {
            "sky_top": row(4),
            # row 20 is a 1px gradient across the whole day cycle; sample a representative point
            "sky_bottom": c.getpixel((col + {0: 5, 1: 3, 2: 44, 3: 3}[TIMES.get(time_name, 0)], 20)),
            "cloud1": row(42), "cloud2": row(62),
            "mount_hi": row(82), "mount_back": row(102), "mount2": row(122),
        }
        self._palettes[time_name] = pal
        return pal

    def wand_sprite(self, path, off_x, off_y):
        """Return (image, grip_x, grip_y) for a wand sprite path from player.xml."""
        try:
            if path.endswith(".xml"):
                root = ET.fromstring(self.wak.read(path).decode("utf-8", "replace"))
                img = self.wak.image(root.get("filename"))
                ra = root.find("RectAnimation")
                if ra is not None:
                    gx, gy = int(ra.get("pos_x", 0)), int(ra.get("pos_y", 0))
                    fw, fh = int(ra.get("frame_width")), int(ra.get("frame_height"))
                    img = img.crop((gx, gy, gx + fw, gy + fh))
                    return img, int(ra.get("offset_x", 0)), int(ra.get("offset_y", 0))
                return img, int(float(root.get("offset_x", 0))), int(float(root.get("offset_y", 0)))
            return self.wak.image(path), int(off_x), int(off_y)
        except (KeyError, ValueError, ET.ParseError, TypeError):
            return None


def held_wand(save_dir):
    """Find the wand the player is holding (or the first quick-slot wand) in player.xml."""
    path = os.path.join(save_dir, "player.xml")
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    start = text.find('name="inventory_quick"')
    if start < 0:
        return None
    region = text[start:]
    end = region.find('name="inventory_full"')
    region = region[:end] if end > 0 else region
    wands = []
    for m in re.finditer(r'<SpriteComponent\s([^>]*?)>', region):
        attrs = dict(re.findall(r'(\w[\w.]*)="([^"]*)"', m.group(1)))
        img = attrs.get("image_file", "")
        if "items_gfx/wands/" in img and "enabled_in_hand" in attrs.get("_tags", ""):
            wands.append((attrs.get("_enabled") == "1", img,
                          attrs.get("offset_x", "0"), attrs.get("offset_y", "0")))
    if not wands:
        return None
    wands.sort(key=lambda w: not w[0])  # the enabled (in hand) one first
    _, img, ox, oy = wands[0]
    return img, float(ox), float(oy)


def _tint(mask_img, color, alpha_scale=1.0):
    a = mask_img.getchannel("A").point(lambda v: int(v * alpha_scale))
    out = Image.new("RGBA", mask_img.size, color + (255,))
    out.putalpha(a)
    return out


def _mountains1(img, color_hi, color_back):
    """parallax_mountains_01 uses two key colours: back and highlight (C-level ops)."""
    r, _g, _b, a = img.split()
    hi_mask = r.point(lambda v: 255 if v > 110 else 0)
    hi_img = Image.new("RGB", img.size, color_hi)
    back_img = Image.new("RGB", img.size, color_back)
    out = Image.composite(hi_img, back_img, hi_mask).convert("RGBA")
    out.putalpha(a)
    return out


def _tile_x(dst, src, y, offset=0):
    x = -(offset % src.width)
    while x < dst.width:
        dst.alpha_composite(src, (x, y))
        x += src.width


def _vertical_gradient(w, h, top, bottom):
    g = Image.new("RGBA", (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        g.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,))
    return g.resize((w, h))


def _player_sprite(sa, flags, wand):
    """Compose the standing player (facing right) with earned cosmetics and wand."""
    fw, fh = 12, 19
    box = (0, 1, fw, 1 + fh)  # "stand" animation, frame 0
    body = sa.player.crop(box)
    layers = [body]
    if "secret_amulet" in flags:
        layers.append(sa.layers["player_amulet"].crop(box))
    if "secret_amulet_gem" in flags:
        layers.append(sa.layers["player_amulet_gem"].crop(box))
    if "secret_hat" in flags:
        layers.append(sa.layers["player_hat2"].crop(box))
    # canvas with room for the wand to the right
    pad_l, pad_r, pad_t = 4, 30, 10
    out = Image.new("RGBA", (fw + pad_l + pad_r, fh + pad_t))
    for l in layers:
        out.alpha_composite(l, (pad_l, pad_t))
    # arm + wand, held at about chest height
    hand_x, hand_y = pad_l + 8, pad_t + 9
    if wand:
        wimg, gx, gy = wand
        out.alpha_composite(wimg, (hand_x - gx, hand_y - gy))
    arm = sa.arm.crop((0, 0, 5, 5))
    out.alpha_composite(arm, (pad_l + 5, pad_t + 7))
    # feet are at the bottom row of the frame; anchor = feet centre
    anchor = (pad_l + 6, pad_t + fh)
    return out, anchor


def _surface_y(px, height, x, y_from, y_to):
    """First solid (non-air) pixel in the tree material map, scanning down."""
    for y in range(max(0, y_from), min(height, y_to)):
        r, g, b, a = px[x, y]
        if a and (r, g, b) != (0, 0, 0):
            return y
    return y_to


def _standing_spot(mat, xs, sy):
    """Flattest bit of ground in the gaps between pillars, preferring the middle."""
    centre = (xs[2] + PIECE + xs[3]) / 2
    px = mat.load()
    mh = mat.height
    mw = mat.width
    y_from, y_to = sy - 120, sy + 120
    surf = {}

    def col_y(xx):
        xx = max(0, min(mw - 1, xx))
        v = surf.get(xx)
        if v is None:
            v = surf[xx] = _surface_y(px, mh, xx, y_from, y_to)
        return v

    best = None
    for k in range(len(xs) - 1):
        for x in range(xs[k] + PIECE + 8, xs[k + 1] - 8):
            hs = [col_y(xx) for xx in range(x - 4, x + 5)]
            score = (max(hs) - min(hs)) * 4 + abs(x - centre) * 0.15
            if best is None or score < best[0]:
                best = (score, x, min(hs))
    return (best[1], best[2]) if best is not None else (int(centre), sy)


def render_scene(assets, sa, flags, save_dir=None, time_name="Sunset",
                 ghosts=False, stat_rows=None, stats=None, scale=4, art=None, theme=None):
    th = theme if theme is not None else R.make_theme(assets, "cave")
    sx, sy = sa.spawn
    xs = sa.pillar_xs
    stacks = []
    for (_n, _c, pieces) in PILLARS:
        if ghosts:
            stacks.append([(p[0], p[0] in flags) for p in pieces])
        else:
            stacks.append([(p[0], True) for p in pieces if p[0] in flags])
    tallest = max(len(s) for s in stacks)
    top_y = sy - PIECE * (3 + tallest + 1) - 64
    left, right = xs[0] - 70, xs[-1] + PIECE + 70
    bottom = sy + 210
    W, H = right - left, bottom - top_y
    pal = sa.palette(time_name)

    # --- sky
    img = _vertical_gradient(W, H, pal["sky_top"], pal["sky_bottom"])
    horizon = H - 120
    m2 = _tint(sa.mount2, pal["mount2"])
    _tile_x(img, m2, horizon - m2.height + 140, offset=200)
    c2 = _tint(sa.clouds2, pal["cloud2"], 1.4)
    _tile_x(img, c2, horizon - c2.height + 40, offset=90)
    m1 = _mountains1(sa.mount1, pal["mount_hi"], pal["mount_back"])
    _tile_x(img, m1, horizon - m1.height + 200, offset=330)
    c1 = _tint(sa.clouds1, pal["cloud1"], 1.3)
    _tile_x(img, c1, H - c1.height + 60, offset=400)

    sky = img
    img = Image.new("RGBA", (W, H))  # foreground layer, lit for the time of day

    # --- tree (visual colours where the material map is solid)
    vis = sa.tree_vis.crop((left, 0, right, max(1, bottom)))
    mat = sa.tree_mat.crop((left, 0, right, max(1, bottom)))
    mask = mat.convert("RGB").point(lambda v: 255 if v else 0).convert("L")
    mask = Image.composite(mask, Image.new("L", mask.size, 0), mat.getchannel("A"))
    img.paste(vis, (0, -top_y), mask)

    # --- pillars, exactly as spawn_pillars() lays them out
    ghost = (art.ghost if art is not None else R.PieceArt(assets).ghost) if ghosts else {}
    for i, x in enumerate(xs):
        X = x - left
        y = sy - top_y
        img.alpha_composite(sa.art_part, (X, y))              # under ground level
        if sa.fade is not None:
            img.alpha_composite(sa.fade, (X, y + PIECE))
        py = y
        for _ in range(3):                                    # plain base
            py -= PIECE
            img.alpha_composite(sa.art_part, (X, py))
        for flag, on in stacks[i]:
            py -= PIECE
            img.alpha_composite(sa.lit_pieces[SPRITE_IDS[flag]] if on else ghost[flag], (X, py))
        py -= PIECE
        img.alpha_composite(sa.lit_ends[END_CAPS[i] - 1], (X, py))

    # --- the player, standing in the middle gap
    wand = None
    if save_dir:
        hw = held_wand(save_dir)
        if hw:
            wand = sa.wand_sprite(*hw)
    spr, (ax, ay) = _player_sprite(sa, flags, wand)
    gap_x, ground = sa.standing_spot
    img.alpha_composite(spr, (gap_x - left - ax, ground - top_y - ay))

    light = {"Day": 1.0, "Sunset": 0.9, "Night": 0.55, "Dawn": 0.88}.get(time_name, 1.0)
    img = Image.alpha_composite(sky, ImageEnhance.Brightness(img).enhance(light))

    # --- optional stats plaque on the right
    if stat_rows:
        img = _attach_plaque(assets, img, flags, stat_rows, stats, pal, portrait=spr, theme=th)
    return img if scale == 1 else img.resize((img.width * scale, img.height * scale), Image.NEAREST)


def _attach_plaque(assets, scene, flags, stat_rows, stats, pal, portrait=None, theme=None):
    th = theme if theme is not None else R.make_theme(assets, "cave")
    pw = 250
    H = scene.height
    out = Image.new("RGBA", (scene.width + pw, H))
    out.alpha_composite(scene)
    # backdrop: the sky colour continued, darkened
    back = _vertical_gradient(pw, H, tuple(int(c * 0.35) for c in pal["sky_top"]),
                              tuple(int(c * 0.2) for c in pal["sky_bottom"]))
    out.alpha_composite(back, (scene.width, 0))
    f, fb = assets.font, assets.font_big
    unlocked = sum(1 for _n, _c, ps in PILLARS for p in ps if p[0] in flags)
    px, py, ph = scene.width + 12, 24, H - 48
    out.alpha_composite(R.panel(assets, pw - 24, ph, theme=th), (px, py))
    cx = px + (pw - 24) // 2
    y = py + 12
    R.draw_text_center(fb, out, cx, y, "Pillars of", th.gold)
    R.draw_text_center(fb, out, cx, y + 16, "Achievement", th.gold)
    y += 40
    if portrait is not None:
        bbox = portrait.getbbox()
        if bbox:
            p = portrait.crop(bbox)
            k = max(1, min(4, 130 // max(1, p.width)))
            big = p.resize((p.width * k, p.height * k), Image.NEAREST)
            glow = _vertical_gradient(big.width + 24, big.height + 16, pal["sky_top"], pal["sky_bottom"])
            glow.putalpha(90)
            out.alpha_composite(glow, (cx - glow.width // 2, y))
            out.alpha_composite(big, (cx - big.width // 2, y + 8))
            y += glow.height + 8
    pct = round(100 * unlocked / R.TOTAL)
    R.draw_text_center(fb, out, cx, y, f"{unlocked} / {R.TOTAL}  ({pct}%)", th.pale)
    y += 22
    d = ImageDraw.Draw(out)
    bx, bw = px + 12, pw - 48
    d.rectangle((bx, y, bx + bw, y + 5), fill=(30, 28, 24, 255), outline=(148, 128, 100, 255))
    d.rectangle((bx + 1, y + 1, bx + 1 + int((bw - 2) * unlocked / R.TOTAL), y + 4), fill=th.gold + (255,))
    y += 16
    inner = pw - 48
    for name, color, ps in PILLARS:
        got = sum(1 for p in ps if p[0] in flags)
        f.draw(out, (bx, y), name, R.hex_rgb(color))
        v = f"{got}/{len(ps)}"
        f.draw(out, (bx + inner - f.width(v), y), v, R.GREEN if got == len(ps) else th.pale)
        y += 11
    y += 6
    d.line((bx, y, bx + inner, y), fill=(148, 128, 100, 160))
    y += 8
    for label, value in stat_rows:
        if label == "Pillar pieces" or y > py + ph - 40:
            continue
        f.draw(out, (bx, y), label, th.dim)
        value = f.fit(value, inner - f.width(label) - 6)
        f.draw(out, (bx + inner - f.width(value), y), value, th.pale)
        y += 11
    for title, items in (("Deadliest foes", (stats or {}).get("nemeses")),
                         ("Most slain", (stats or {}).get("victims"))):
        if not items or y > py + ph - 70:
            continue
        y += 6
        d.line((bx, y, bx + inner, y), fill=(148, 128, 100, 160))
        y += 8
        f.draw(out, (bx, y), title, th.gold)
        y += 12
        for k, (who, n) in enumerate(items, 1):
            f.draw(out, (bx, y), f.fit(f"{k}. {who}", inner - 50), th.pale)
            v = f"{n:,}"
            f.draw(out, (bx + inner - f.width(v), y), v, th.dim)
            y += 11
    R.draw_text_center(f, out, cx, py + ph - 16, f"Recorded {date.today().strftime('%d %b %Y')}", th.dim)
    return out
