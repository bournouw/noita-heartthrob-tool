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
import random
import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date

from PIL import Image, ImageChops, ImageDraw, ImageEnhance

import render as R
from pillar_data import END_CAPS, PILLARS, SPRITE_IDS

SPAWN_COLOR = (0xC2, 0xD0, 0xB4)
PIECE = 48
PILLAR_SPACING = 110   # px between pillars in spawn_pillars() (mountain_tree.lua)
TIMES = {"Day": 0, "Sunset": 1, "Night": 2, "Dawn": 3}

# Unique / special wands (label, sprite path, fallback grip_x, fallback grip_y)
SPECIAL_WANDS = [
    ("Starting Wand", "data/items_gfx/handgun.xml", 3, 3),
    ("Bomb Wand", "data/items_gfx/bomb_wand.xml", 3, 3),
    ("Wand of Swiftness", "data/items_gfx/wands/custom/good_01.xml", 3, 4),
    ("Wand of Destruction", "data/items_gfx/wands/custom/good_02.xml", 3, 4),
    ("Wand of Multitudes", "data/items_gfx/wands/custom/good_03.xml", 3, 4),
    ("Experimental Wand 1", "data/entities/items/wands/experimental/experimental_wand_1_sprite.xml", 3, 4),
    ("Experimental Wand 2", "data/entities/items/wands/experimental/experimental_wand_2_sprite.xml", 3, 4),
    ("Experimental Wand (Actual Wand)", "data/items_gfx/wands/custom/actual_wand.xml", 4, 3),
    ("Kantele", "data/items_gfx/kantele.xml", 1, 3),
    ("Flutist's Wand (Huilu)", "data/items_gfx/flute.xml", 1, 3),
    ("Kantele hauen leukaluusta", "data/items_gfx/wands/custom/leukaluu_kantele.png", 1, 4),
    ("Hauen leukaluu", "data/items_gfx/wands/custom/leukaluu.png", 3, 5),
    ("Vasta", "data/items_gfx/wands/custom/vasta.png", 3, 6),
    ("Vihta", "data/items_gfx/wands/custom/vihta.png", 3, 6),
    ("Ruusu", "data/items_gfx/wands/custom/plant_01.xml", 3, 4),
    ("Varpuluuta", "data/items_gfx/wands/custom/plant_02.png", 3, 5),
    ("Valtikka", "data/items_gfx/wands/custom/scepter_01.xml", 3, 4),
    ("Arpaluu", "data/items_gfx/wands/custom/skull_01.xml", 3, 4),
    ("Kiekurakeppi", "data/items_gfx/wands/custom/wood_01.xml", 3, 3),
    ("Wooden Wand (Custom 2)", "data/items_gfx/wands/custom/wood_02.xml", 3, 3),
    ("Chainsaw Wand", "data/items_gfx/wands/custom/chainsaw.xml", 6, 3),
]


def wand_catalog(assets):
    """Cached list of (key, label, path_or_None, grip_x, grip_y) for all Noita wands."""
    cached = assets.__dict__.get("_wand_catalog")
    if cached is not None:
        return cached
    wak = assets.wak
    out = [
        ("auto", "Current save wand", None, 0, 0),
        ("none", "No wand (empty hand)", None, 0, 0),
    ]
    seen_paths = set()
    for label, path, gx, gy in SPECIAL_WANDS:
        if path in wak.index:
            out.append((path, f"[Special] {label}", path, gx, gy))
            seen_paths.add(path)
    # Procedural wands from data/scripts/gun/procedural/wands.lua
    try:
        wlua = wak.read("data/scripts/gun/procedural/wands.lua").decode("utf-8", "replace")
        pat = re.compile(
            r'name\s*=\s*"([^"]+)"[^}]*?file\s*=\s*"([^"]+)"[^}]*?grip_x\s*=\s*(-?\d+)[^}]*?grip_y\s*=\s*(-?\d+)',
            re.S,
        )
        for name, fpath, gx, gy in pat.findall(wlua):
            if fpath not in wak.index or fpath in seen_paths:
                continue
            m_num = re.search(r'wand_(\d+)\.png$', fpath)
            tag = f"#{m_num.group(1)}" if m_num else os.path.basename(fpath)
            out.append((fpath, f"{tag} - {name}", fpath, int(gx), int(gy)))
            seen_paths.add(fpath)
    except KeyError:
        pass
    # Any leftover wand_*.png not listed in wands.lua (e.g. wand_1000.png)
    for fpath in sorted(wak.index):
        if fpath.startswith("data/items_gfx/wands/wand_") and fpath.endswith(".png") and fpath not in seen_paths:
            m_num = re.search(r'wand_(\d+)\.png$', fpath)
            tag = f"#{m_num.group(1)}" if m_num else os.path.basename(fpath)
            out.append((fpath, f"{tag} - Wand", fpath, 3, 5))
            seen_paths.add(fpath)
    assets._wand_catalog = out
    assets._wand_by_key = {entry[0]: entry for entry in out}
    return out


class SceneAssets:
    """Extra game data needed for the scene, loaded lazily from data.wak."""

    def __init__(self, assets):
        self.a = assets
        self.wak = assets.wak
        w = self.wak
        base = "data/biome_impl/spliced/"
        self.tree_mat = w.image(base + "tree.png")
        self.tree_vis = w.image(base + "tree_visual.png")
        try:
            self.tree_bg = w.image(base + "tree_background.png")
        except KeyError:
            self.tree_bg = None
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
        inc = PILLAR_SPACING
        count = len(PILLARS)
        self.pillar_xs = [int(sx - count * inc * 0.5 + i * inc) for i in range(count)]
        self.standing_spot = _standing_spot(self.tree_mat, self.pillar_xs, sy)
        self.egg_spots = self._find_pixels((0x93, 0x93, 0xD2), max_y=420)
        self._load_tree_props()

    def _find_pixels(self, rgb, max_y=None):
        """Find all (x, y) coordinates of a spawn marker colour in tree.png."""
        m = self.tree_mat.convert("RGB")
        if max_y is not None:
            m = m.crop((0, 0, m.width, min(m.height, max_y)))
        raw = m.tobytes()
        needle = bytes(rgb)
        out = []
        pos = raw.find(needle)
        while pos != -1:
            if pos % 3 == 0:
                idx = pos // 3
                out.append((idx % m.width, idx // m.width))
                pos += 3
            else:
                pos += 1
            pos = raw.find(needle, pos)
        return out

    def _load_tree_props(self):
        """Load the in-game props on top of the Giant Tree: music machine + stand, eggs, explosive fungi."""
        w = self.wak
        # 1) Music machine stand (material + visual)
        try:
            ms_mat = w.image("data/biome_impl/overworld/music_machine_stand.png")
            ms_vis = w.image("data/biome_impl/overworld/music_machine_stand_visual.png")
            stand = Image.new("RGBA", ms_vis.size)
            stand.paste(ms_vis, (0, 0), _solid_tree_mask(ms_mat))
            self.music_stand = stand
            self.music_stand_top = _surface_y(ms_mat.load(), ms_mat.height, ms_mat.width // 2, 0, ms_mat.height)
        except KeyError:
            self.music_stand = None
            self.music_stand_top = 18
        # 2) Music machine
        try:
            self.music_machine = w.image("data/props_gfx/music_machine.png")
        except KeyError:
            self.music_machine = None
        # 3) Eggs in the bird's nest
        try:
            self.egg_sprite = w.image("data/items_gfx/egg_worm.png")
        except KeyError:
            self.egg_sprite = None
        # 4) Explosive fungus / spores assembled from cap + stalks + foot (matching physics_fungus*.xml)
        self.fungi = {}
        try:
            foot = w.image("data/props_gfx/physics_fungus_foot.png")
            stalk = w.image("data/props_gfx/physics_fungus_stalk.png")
            specs = {
                "small":  ("data/props_gfx/physics_fungus_cap_02.png", 2, 3),
                "medium": ("data/props_gfx/physics_fungus_cap_01.png", 2, 4),
                "big":    ("data/props_gfx/physics_fungus_cap_03.png", 0, 6),
            }
            for kind, (cap_path, cap_oy, n_stalks) in specs.items():
                cap = w.image(cap_path)
                cx = max(cap.width // 2, 12)
                top_pad = 12
                foot_y = 5 + n_stalks * 6
                fh = top_pad + foot_y + foot.height + 2
                fw = cx * 2
                im = Image.new("RGBA", (fw, fh))
                # Draw foot -> stalks -> cap so cap overlaps stalk cleanly
                im.alpha_composite(foot, (cx - 3, top_pad + foot_y))
                for si in range(n_stalks - 1, -1, -1):
                    im.alpha_composite(stalk, (cx - 3, top_pad + 5 + si * 6))
                im.alpha_composite(cap, (cx - cap.width // 2, top_pad + cap_oy - cap.height // 2))
                bbox = im.getbbox()
                if bbox:
                    crop = im.crop(bbox)
                    # anchor = (centre x, bottom of foot)
                    self.fungi[kind] = (crop, cx - bbox[0], bbox[3] - bbox[1])
        except KeyError:
            pass
        # Tree prop placements from data/biome/_pixel_scenes.xml (relative to tree origin -2048, -1324)
        self.music_stand_pos = (95, -36)
        self.music_machine_x = 143
        px = self.tree_mat.load()
        mh = self.tree_mat.height
        raw_fungi = [
            ("medium", 224, 54),
            ("big",    239, 64),
            ("medium", 311, 53),
            ("medium", 343, 119),
            ("small",  353, 119),
        ]
        self.fungus_spots = [
            (kind, fx, _surface_y(px, mh, fx, max(0, fy - 12), min(mh, fy + 24)))
            for kind, fx, fy in raw_fungi
        ]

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
                    ox = ra.get("offset_x") or root.get("offset_x") or off_x
                    oy = ra.get("offset_y") or root.get("offset_y") or off_y
                    return img, int(round(float(ox))), int(round(float(oy)))
                ox = root.get("offset_x") or off_x
                oy = root.get("offset_y") or off_y
                return img, int(round(float(ox))), int(round(float(oy)))
            return self.wak.image(path), int(round(float(off_x))), int(round(float(off_y)))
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
        is_wand = (
            "items_gfx/wands/" in img
            or "wands/experimental/" in img
            or img.endswith(("handgun.xml", "bomb_wand.xml", "kantele.xml", "flute.xml"))
        )
        if is_wand and "enabled_in_hand" in attrs.get("_tags", ""):
            wands.append((attrs.get("_enabled") == "1", img,
                          attrs.get("offset_x", "0"), attrs.get("offset_y", "0")))
    if not wands:
        return None
    wands.sort(key=lambda w: not w[0])  # the enabled (in hand) one first
    _, img, ox, oy = wands[0]
    return img, float(ox), float(oy)


def resolve_wand(assets, sa, wand_choice="auto", save_dir=None):
    """Resolve a wand choice ('auto', 'none', or a catalog key) to (image, gx, gy) or None."""
    if not wand_choice or wand_choice == "auto":
        if save_dir:
            hw = held_wand(save_dir)
            if hw:
                return sa.wand_sprite(*hw)
        return None
    if wand_choice == "none":
        return None
    wand_catalog(assets)
    entry = assets._wand_by_key.get(wand_choice)
    if entry is not None:
        _k, _lbl, path, gx, gy = entry
        if path:
            return sa.wand_sprite(path, gx, gy)
        return None
    return sa.wand_sprite(wand_choice, 3, 5)


def wand_preview(assets, sa, wand_choice="auto", flags=(), save_dir=None, scale=2):
    """Small crisp sprite preview of the Noita holding the chosen wand for the poster dialog."""
    wand = resolve_wand(assets, sa, wand_choice, save_dir=save_dir)
    spr, _anchor = _player_sprite(sa, flags, wand)
    bbox = spr.getbbox()
    if bbox:
        spr = spr.crop(bbox)
    return spr if scale == 1 else spr.resize((spr.width * scale, spr.height * scale), Image.NEAREST)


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


def _solid_tree_mask(mat):
    """100% opaque mask wherever the tree material map is solid (non-black, non-transparent)."""
    r, g, b, a = mat.split()
    non_black = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v else 0)
    return ImageChops.darker(non_black, a.point(lambda v: 255 if v else 0))


def _draw_stars(img, horizon_y, seed=42):
    """Subtle deterministic pixel stars for the Night sky above the horizon."""
    rnd = random.Random(seed)
    d = ImageDraw.Draw(img)
    W = img.width
    max_y = max(40, min(img.height - 60, horizon_y))
    count = max(40, (W * max_y) // 3200)
    for _ in range(count):
        x = rnd.randint(2, W - 3)
        y = rnd.randint(2, max_y)
        fade = 1.0 - (y / max(1, max_y)) * 0.75
        bright = int(rnd.randint(155, 255) * fade)
        tint = rnd.choice(((255, 255, 255), (225, 235, 255), (255, 244, 220)))
        col = (tint[0] * bright // 255, tint[1] * bright // 255, tint[2] * bright // 255, 255)
        d.point((x, y), fill=col)
        if bright > 215 and rnd.random() < 0.25:
            dim = (col[0] // 2, col[1] // 2, col[2] // 2, 180)
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                d.point((x + dx, y + dy), fill=dim)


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
    # canvas with room for the wand to the right (and slightly left/above for long staves)
    pad_l, pad_r, pad_t = 8, 34, 12
    out = Image.new("RGBA", (fw + pad_l + pad_r, fh + pad_t))
    for l in layers:
        out.alpha_composite(l, (pad_l, pad_t))
    # arm + wand, held at about chest height
    hand_x, hand_y = pad_l + 8, pad_t + 9
    if wand:
        wimg, gx, gy = wand
        wx, wy = hand_x - gx, hand_y - gy
        if wx < 0 or wy < 0 or wx + wimg.width > out.width or wy + wimg.height > out.height:
            # crop-safe composite if a wand extends past canvas bounds
            tmp = Image.new("RGBA", out.size)
            tmp.paste(wimg, (wx, wy), wimg)
            out = Image.alpha_composite(out, tmp)
        else:
            out.alpha_composite(wimg, (wx, wy))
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


def scene_layout(sa, flags, ghosts=False):
    """Return (left, top_y, W, H, bottom) in Giant Tree coordinates for the given pillar state."""
    _sx, sy = sa.spawn
    if ghosts:
        tallest = max(len(pieces) for _n, _c, pieces in PILLARS)
    else:
        tallest = max((sum(1 for p in pieces if p[0] in flags) for _n, _c, pieces in PILLARS), default=0)
    top_y = sy - PIECE * (3 + tallest + 1) - 64
    tree_w = sa.tree_mat.width
    left, right = -24, tree_w + 24
    bottom = min(sa.tree_mat.height, sy + 240)
    return left, top_y, right - left, bottom - top_y, bottom


def _paste_rgba(dst, src, x, y):
    """Alpha-composite src onto dst safely even if (x, y) is partially outside bounds."""
    if x >= dst.width or y >= dst.height or x + src.width <= 0 or y + src.height <= 0:
        return
    if x >= 0 and y >= 0 and x + src.width <= dst.width and y + src.height <= dst.height:
        dst.alpha_composite(src, (x, y))
        return
    sx0 = max(0, -x)
    sy0 = max(0, -y)
    sx1 = min(src.width, dst.width - x)
    sy1 = min(src.height, dst.height - y)
    if sx1 > sx0 and sy1 > sy0:
        dst.alpha_composite(src.crop((sx0, sy0, sx1, sy1)), (max(0, x), max(0, y)))


def render_scene(assets, sa, flags, save_dir=None, time_name="Day",
                 ghosts=False, stat_rows=None, stats=None, scale=4, art=None, theme=None,
                 wand_choice="auto", stat_sections=None, player_pos=None):
    th = theme if theme is not None else R.make_theme(assets, "cave")
    sx, sy = sa.spawn
    xs = sa.pillar_xs
    stacks = []
    for (_n, _c, pieces) in PILLARS:
        if ghosts:
            stacks.append([(p[0], p[0] in flags) for p in pieces])
        else:
            stacks.append([(p[0], True) for p in pieces if p[0] in flags])
    left, top_y, W, H, bottom = scene_layout(sa, flags, ghosts=ghosts)
    tree_w = sa.tree_mat.width
    pal = sa.palette(time_name)

    # --- sky (upper sky deepens subtly as in sky_gradient.frag)
    sky_high = tuple(int(pal["sky_top"][i] * f) for i, f in enumerate((0.72, 0.77, 0.88)))
    img = Image.new("RGBA", (W, H))
    grad_top_h = max(1, int(H * 0.55))
    img.paste(_vertical_gradient(W, grad_top_h, sky_high, pal["sky_top"]), (0, 0))
    img.paste(_vertical_gradient(W, H - grad_top_h, pal["sky_top"], pal["sky_bottom"]), (0, grad_top_h))

    horizon = H - 150
    if time_name == "Night":
        _draw_stars(img, horizon - 40)
    m2 = _tint(sa.mount2, pal["mount2"])
    _tile_x(img, m2, horizon - m2.height + 180, offset=200)
    c2 = _tint(sa.clouds2, pal["cloud2"], 1.15)
    _tile_x(img, c2, horizon - c2.height + 80, offset=90)
    m1 = _mountains1(sa.mount1, pal["mount_hi"], pal["mount_back"])
    _tile_x(img, m1, horizon - m1.height + 240, offset=330)
    c1 = _tint(sa.clouds1, pal["cloud1"], 1.15)
    _tile_x(img, c1, H - c1.height + 110, offset=400)

    sky = img
    img = Image.new("RGBA", (W, H))  # world layers, lit for the time of day

    # --- 1) tree_background.png (dark splintered wood canopy behind the pillars)
    if sa.tree_bg is not None:
        tbg = sa.tree_bg.crop((0, 0, tree_w, max(1, bottom)))
        img.alpha_composite(tbg, (-left, -top_y))

    # --- 2) pillars (LoadPixelScene background layer: over tree_background, behind solid bark)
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

    # --- 3) solid foreground tree bark (100% opaque in front of the pillars, matching in-game)
    vis = sa.tree_vis.crop((0, 0, tree_w, max(1, bottom)))
    mat = sa.tree_mat.crop((0, 0, tree_w, max(1, bottom)))
    mask = _solid_tree_mask(mat)
    img.paste(vis, (-left, -top_y), mask)

    # --- 4) Giant Tree world props (music machine + pedestal, explosive fungi, eggs in nest)
    if sa.music_stand is not None:
        msx, msy = sa.music_stand_pos
        _paste_rgba(img, sa.music_stand, msx - left, msy - top_y)
        if sa.music_machine is not None:
            stand_top = msy + sa.music_stand_top
            mm = sa.music_machine
            _paste_rgba(img, mm, sa.music_machine_x - left - mm.width // 2, stand_top - top_y - mm.height + 1)
    for kind, fx, fy in sa.fungus_spots:
        if kind in sa.fungi:
            fimg, fax, fay = sa.fungi[kind]
            _paste_rgba(img, fimg, fx - left - fax, fy - top_y - fay + 2)
    if sa.egg_sprite is not None:
        egg = sa.egg_sprite
        for ex, ey in sa.egg_spots:
            _paste_rgba(img, egg, ex - left - egg.width // 2, ey - top_y - egg.height // 2 + 6)

    # --- 5) the player, standing on the tree (or at custom dragged position)
    wand = resolve_wand(assets, sa, wand_choice=wand_choice, save_dir=save_dir)
    spr, (ax, ay) = _player_sprite(sa, flags, wand)
    if player_pos is not None:
        px_t, py_t = int(round(player_pos[0])), int(round(player_pos[1]))
        px_t = max(left + 8, min(left + W - 8, px_t))
        py_t = max(top_y + 20, min(bottom - 2, py_t))
    else:
        px_t, py_t = sa.standing_spot
    _paste_rgba(img, spr, px_t - left - ax, py_t - top_y - ay)

    light = {"Day": 1.0, "Sunset": 0.9, "Night": 0.55, "Dawn": 0.88}.get(time_name, 1.0)
    img = Image.alpha_composite(sky, ImageEnhance.Brightness(img).enhance(light))

    # --- optional stats plaque on the right
    if stat_rows is not None:
        img = _attach_plaque(assets, img, flags, stat_rows, stats, pal, portrait=spr,
                             theme=th, stat_sections=stat_sections)
    return img if scale == 1 else img.resize((img.width * scale, img.height * scale), Image.NEAREST)


def render_tree_backdrop(sa, w, h, time_name="Day", world_light=0.92, sky_dim=0.80,
                         center_x=None, span_w=None, base_y=None, ground_y=None, pillar_pitch=None):
    """Render the in-game Giant Tree surface setting (sky, mountains, clouds, tree crown & props)
    without pillars or player, sized to any w x h backdrop in game pixels.

    When `center_x` is provided, the tree's in-game pillar center aligns to `center_x`.
    When `span_w` is provided, the tree scales cleanly so its full crown (music box to nest)
    fits comfortably around `center_x` without clipping off the edges.
    When `base_y` is provided, the crown anchors to `base_y` and the trunk continues to `h`.
    When `ground_y` is provided, the tree's surface at the in-game pillar spawn row sits at
    `ground_y` instead, so pillars whose bases are drawn at `ground_y` stand on top of the
    tree as they do in game. `pillar_pitch` (distance between drawn pillars) then sets the
    tree scale so the in-game pillar spacing (110 px) lines up with the drawn pillars.
    """
    w, h = max(1, int(w)), max(1, int(h))
    pal = sa.palette(time_name)

    # --- sky gradient (subtly toned for crisp UI text legibility)
    def _dim(rgb, f):
        return tuple(max(0, min(255, int(c * f))) for c in rgb)

    sky_top = _dim(pal["sky_top"], sky_dim)
    sky_bot = _dim(pal["sky_bottom"], sky_dim)
    sky_high = tuple(int(sky_top[i] * f) for i, f in enumerate((0.68, 0.74, 0.86)))
    img = Image.new("RGBA", (w, h))
    grad_top_h = max(1, int(h * 0.52))
    img.paste(_vertical_gradient(w, grad_top_h, sky_high, sky_top), (0, 0))
    img.paste(_vertical_gradient(w, h - grad_top_h, sky_top, sky_bot), (0, grad_top_h))

    # Scale parallax layers gently when rendering small thumbnails
    scale = min(1.0, min(w / 760.0, h / 460.0))

    def _fit(im):
        if scale >= 0.99:
            return im
        return im.resize((max(1, int(round(im.width * scale))), max(1, int(round(im.height * scale)))), Image.NEAREST)

    horizon = h - max(24, int(150 * scale))
    if time_name == "Night":
        _draw_stars(img, max(10, horizon - int(40 * scale)))

    m2 = _fit(_tint(sa.mount2, _dim(pal["mount2"], sky_dim + 0.08)))
    _tile_x(img, m2, horizon - m2.height + int(175 * scale), offset=int(200 * scale))
    c2 = _fit(_tint(sa.clouds2, _dim(pal["cloud2"], sky_dim + 0.08), 1.10))
    _tile_x(img, c2, horizon - c2.height + int(75 * scale), offset=int(90 * scale))
    m1 = _fit(_mountains1(sa.mount1, _dim(pal["mount_hi"], sky_dim + 0.08), _dim(pal["mount_back"], sky_dim + 0.08)))
    _tile_x(img, m1, horizon - m1.height + int(230 * scale), offset=int(330 * scale))
    c1 = _fit(_tint(sa.clouds1, _dim(pal["cloud1"], sky_dim + 0.08), 1.10))
    _tile_x(img, c1, h - c1.height + int(105 * scale), offset=int(400 * scale))

    # --- Giant Tree crown + props (music machine + pedestal, explosive fungi, nest eggs)
    _sx, sy = sa.spawn
    tree_w = sa.tree_mat.width
    pillar_cx = (sa.pillar_xs[0] + sa.pillar_xs[-1] + PIECE) / 2.0
    fit_w = float(span_w) if span_w is not None else float(w)
    anchor_y = float(base_y) if base_y is not None else float(h)
    crown_h = min(sa.tree_mat.height, sy + 240)
    pad_top = 64  # headroom above y=0 so the stone hand pedestal & music machine never clip
    crop_top = 0
    if ground_y is not None:
        # In game the pillars rise from the spawn row (sy) on top of the crown
        if pillar_pitch:
            t_scale = max(0.05, float(pillar_pitch) / PILLAR_SPACING)
        else:
            t_scale = min(1.0, fit_w / 940.0)
        ty = int(round(float(ground_y) - (sy + pad_top) * t_scale))
    else:
        t_scale = min(1.0, fit_w / 940.0, (anchor_y * 0.56) / max(1, crown_h))
        # Place the tree crown so the music box, fungi, and nest frame the base of the pillars
        ty = int(round(anchor_y - (crown_h + pad_top) * t_scale))
    # Extend the tree trunk seamlessly all the way to the bottom of the window
    need_src_h = int((h - ty) / max(0.05, t_scale)) - pad_top + 4
    bottom = min(sa.tree_mat.height, max(crown_h, crop_top + need_src_h))
    crop_h = max(1, bottom - crop_top)

    tree_layer = Image.new("RGBA", (tree_w, crop_h + pad_top))
    if sa.tree_bg is not None:
        tree_layer.alpha_composite(sa.tree_bg.crop((0, crop_top, tree_w, bottom)), (0, pad_top))

    vis = sa.tree_vis.crop((0, crop_top, tree_w, bottom))
    mat = sa.tree_mat.crop((0, crop_top, tree_w, bottom))
    tree_layer.paste(vis, (0, pad_top), _solid_tree_mask(mat))

    # Props positioned in crop coordinates (offset by pad_top)
    if sa.music_stand is not None:
        msx, msy = sa.music_stand_pos
        _paste_rgba(tree_layer, sa.music_stand, msx, msy - crop_top + pad_top)
        if sa.music_machine is not None:
            stand_top = msy + sa.music_stand_top
            mm = sa.music_machine
            _paste_rgba(tree_layer, mm, sa.music_machine_x - mm.width // 2,
                        stand_top - crop_top + pad_top - mm.height + 1)
    for kind, fx, fy in sa.fungus_spots:
        if kind in sa.fungi:
            fimg, fax, fay = sa.fungi[kind]
            _paste_rgba(tree_layer, fimg, fx - fax, fy - crop_top + pad_top - fay + 2)
    if sa.egg_sprite is not None:
        egg = sa.egg_sprite
        for ex, ey in sa.egg_spots:
            _paste_rgba(tree_layer, egg, ex - egg.width // 2, ey - crop_top + pad_top - egg.height // 2 + 6)

    if t_scale < 0.99:
        tree_layer = tree_layer.resize(
            (max(1, int(round(tree_w * t_scale))), max(1, int(round((crop_h + pad_top) * t_scale)))),
            Image.NEAREST,
        )
    if world_light != 1.0:
        tree_layer = ImageEnhance.Brightness(tree_layer).enhance(world_light)

    cx = w // 2 if center_x is None else int(round(center_x))
    tx = int(round(cx - pillar_cx * t_scale))
    _paste_rgba(img, tree_layer, tx, ty)
    return img


def _attach_plaque(assets, scene, flags, stat_rows, stats, pal, portrait=None, theme=None,
                   stat_sections=None):
    th = theme if theme is not None else R.make_theme(assets, "cave")
    secs = stat_sections if stat_sections is not None else {"pillars_breakdown", "deadliest_foes", "most_slain"}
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
    if "pillars_breakdown" in secs:
        for name, color, ps in PILLARS:
            got = sum(1 for p in ps if p[0] in flags)
            f.draw(out, (bx, y), name, R.hex_rgb(color))
            v = f"{got}/{len(ps)}"
            f.draw(out, (bx + inner - f.width(v), y), v, R.GREEN if got == len(ps) else th.pale)
            y += 11
    visible_rows = [(lbl, val) for lbl, val in (stat_rows or ()) if lbl != "Pillar pieces"]
    if visible_rows:
        y += 6
        d.line((bx, y, bx + inner, y), fill=(148, 128, 100, 160))
        y += 8
        for label, value in visible_rows:
            if y > py + ph - 40:
                break
            f.draw(out, (bx, y), label, th.dim)
            value = f.fit(value, inner - f.width(label) - 6)
            f.draw(out, (bx + inner - f.width(value), y), value, th.pale)
            y += 11
    for sec_key, title, items in (("deadliest_foes", "Deadliest foes", (stats or {}).get("nemeses")),
                                  ("most_slain", "Most slain", (stats or {}).get("victims"))):
        if sec_key not in secs or not items or y > py + ph - 70:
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
