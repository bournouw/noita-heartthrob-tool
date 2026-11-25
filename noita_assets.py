"""Load graphics from the user's own Noita installation at runtime.

Nothing from the game is bundled into the executable: pillar sprites, cave
textures, UI frames and the pixel font are read from the installed game's
data/data.wak and data/fonts each time the app starts.
"""
import csv
import io
import os
import re
import struct
import xml.etree.ElementTree as ET

from PIL import Image

STEAM_DEFAULTS = [
    r"C:\Program Files (x86)\Steam",
    r"C:\Program Files\Steam",
]


def _steam_library_paths():
    paths = []
    for steam in STEAM_DEFAULTS:
        vdf = os.path.join(steam, "steamapps", "libraryfolders.vdf")
        paths.append(steam)
        try:
            with open(vdf, encoding="utf-8", errors="replace") as f:
                for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                    paths.append(m.group(1).replace("\\\\", "\\"))
        except OSError:
            pass
    # common extra library locations on other drives
    for d in "DEFGH":
        paths += [rf"{d}:\SteamLibrary", rf"{d}:\Steam"]
    seen, out = set(), []
    for p in paths:
        k = os.path.normcase(os.path.normpath(p))
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def is_noita_install(path):
    return bool(path) and os.path.isfile(os.path.join(path, "data", "data.wak"))


def find_noita_install(hint=None):
    if hint and is_noita_install(hint):
        return hint
    for lib in _steam_library_paths():
        cand = os.path.join(lib, "steamapps", "common", "Noita")
        if is_noita_install(cand):
            return cand
    for cand in (r"C:\GOG Games\Noita", r"C:\Program Files (x86)\GOG Galaxy\Games\Noita"):
        if is_noita_install(cand):
            return cand
    return None


class Wak:
    """Reader for Noita's data.wak archive (header, then table of contents)."""

    def __init__(self, path):
        self.path = path
        self.index = {}
        with open(path, "rb") as f:
            _, count, toc_end, _ = struct.unpack("<4I", f.read(16))
            toc = f.read(toc_end - 16)
        i = 0
        for _ in range(count):
            off, size, nl = struct.unpack_from("<3I", toc, i)
            i += 12
            name = toc[i:i + nl].decode("utf-8", "replace")
            i += nl
            self.index[name] = (off, size)

    def read(self, name):
        off, size = self.index[name]
        with open(self.path, "rb") as f:
            f.seek(off)
            return f.read(size)

    def image(self, name):
        return Image.open(io.BytesIO(self.read(name))).convert("RGBA")


class BitmapFont:
    """Noita's pixel font (white glyphs with a 1px black shadow)."""

    def __init__(self, png_path, xml_path):
        self.sheet = Image.open(png_path).convert("RGBA")
        root = ET.parse(xml_path).getroot()
        self.line_h = int(root.findtext("LineHeight", "7").strip())
        self.glyphs = {}
        self.height = 0
        for q in root.iter("QuadChar"):
            a = {k: int(float(v)) for k, v in q.attrib.items()}
            box = (a["rect_x"], a["rect_y"], a["rect_x"] + a["rect_w"], a["rect_y"] + a["rect_h"])
            self.glyphs[a["id"]] = (self.sheet.crop(box), a["width"], a.get("offset_x", 0), a.get("offset_y", 0))
            self.height = max(self.height, a["rect_h"])
        self._tint_cache = {}

    def _glyph(self, ch):
        return self.glyphs.get(ord(ch)) or self.glyphs.get(ord("?"))

    def width(self, text):
        return sum(self._glyph(c)[1] for c in text)

    def _tinted(self, ch, color):
        key = (ch, color)
        im = self._tint_cache.get(key)
        if im is None:
            g = self._glyph(ch)[0]
            if color == (255, 255, 255):
                im = g
            else:
                r, gg, b, a = g.split()
                # white pixels take the colour, black shadow stays black
                lum = r
                im = Image.merge("RGBA", (
                    lum.point(lambda v: v * color[0] // 255),
                    lum.point(lambda v: v * color[1] // 255),
                    lum.point(lambda v: v * color[2] // 255),
                    a))
            self._tint_cache[key] = im
        return im

    def draw(self, dst, xy, text, color=(255, 255, 255)):
        x, y = xy
        for ch in text:
            g = self._glyph(ch)
            if g is None:
                continue
            dst.alpha_composite(self._tinted(ch, color), (int(x + g[2]), int(y + g[3])))
            x += g[1]
        return x

    def wrap(self, text, max_w):
        lines = []
        for para in text.split("\n"):
            cur = ""
            for word in para.split(" "):
                trial = (cur + " " + word) if cur else word
                if self.width(trial) <= max_w or not cur:
                    cur = trial
                else:
                    lines.append(cur)
                    cur = word
            lines.append(cur)
        return lines

    def fit(self, text, max_w):
        if self.width(text) <= max_w:
            return text
        while text and self.width(text + "...") > max_w:
            text = text[:-1]
        return text + "..."


class Assets:
    """Everything the cavern view needs, loaded from the Noita install."""

    PILLAR_DIR = "data/biome_impl/pillars/"

    def __init__(self, install):
        self.install = install
        wak = Wak(os.path.join(install, "data", "data.wak"))
        self.pieces = {}
        for name in wak.index:
            if name.startswith(self.PILLAR_DIR + "pillar_part_") and name.endswith(".png"):
                pid = name[len(self.PILLAR_DIR + "pillar_part_"):-4]
                if pid not in ("material", "fade"):
                    self.pieces[pid] = wak.image(name)
        self.part = wak.image(self.PILLAR_DIR + "pillar_part.png")
        self.ends = [wak.image(f"{self.PILLAR_DIR}pillar_end_0{i}.png") for i in range(1, 7)]
        self.bg_cave = wak.image("data/weather_gfx/background_coalmine.png")
        self.bg_far = wak.image("data/weather_gfx/background_cave_04.png")
        self.rock = wak.image("data/materials_gfx/rock_alt3.png")
        self.rock_dark = wak.image("data/materials_gfx/coal_static.png")
        self.brick = wak.image("data/materials_gfx/rock_hard_alt.png")
        self.frame = wak.image("data/ui_gfx/decorations/9piece0_gray.png")
        self.frame_hi = wak.image("data/ui_gfx/decorations/9piece0.png")
        fonts = os.path.join(install, "data", "fonts")
        self.font = BitmapFont(os.path.join(fonts, "font_pixel.png"), os.path.join(fonts, "font_pixel.xml"))
        self.font_big = BitmapFont(os.path.join(fonts, "font_pixel_huge.png"), os.path.join(fonts, "font_pixel_huge.xml"))
        self.names = self._load_translations()
        self.wak = wak
        self._wizard = None

    def names_biome(self, script):
        """Biome display name from the game's translations ('' if none)."""
        if not hasattr(self, "_biome_names"):
            self._biome_names = {}
            path = os.path.join(self.install, "data", "translations", "common.csv")
            try:
                with open(path, encoding="utf-8", newline="") as f:
                    for row in csv.reader(f):
                        if len(row) > 1 and row[0].startswith("biome_"):
                            self._biome_names[row[0][6:]] = row[1]
            except OSError:
                pass
        return self._biome_names.get(script, "")

    def wizard(self):
        """Wizards' Den art (backdrop, purple rock, ceiling edge, banners, ghostly hanging torch)."""
        if self._wizard is None:
            w = self.wak
            g = "data/weather_gfx/"
            self._wizard = {
                "bg": w.image(g + "background_wizardcave.png"),
                "edge_top": w.image(g + "edges/background_wizardcave_top.png"),
                "edge_bottom": w.image(g + "edges/background_wizardcave_bottom.png"),
                "rock": w.image("data/materials_gfx/rock_static_purple.png"),
                "drapes": [w.image(f"data/biome_impl/wizardcave/drape_{i}.png") for i in (1, 2, 3)],
                "torch_base": w.image("data/props_gfx/torch_hang_base_ghostly.png"),
                "torch_chain": w.image("data/props_gfx/torch_hang_chain.png"),
                "torch_flame": w.image("data/props_gfx/torch_hang_flame_ghostly.png").crop((0, 0, 12, 19)),
            }
        return self._wizard

    def _load_translations(self):
        names = {}
        path = os.path.join(self.install, "data", "translations", "common.csv")
        try:
            with open(path, encoding="utf-8", newline="") as f:
                for row in csv.reader(f):
                    if len(row) > 1 and row[0].startswith("animal_"):
                        names[row[0][7:]] = row[1]
        except OSError:
            pass
        return names

    def enemy_name(self, key):
        return self.names.get(key, key)


def load_assets(hint=None):
    """Return (Assets, None) or (None, reason)."""
    install = find_noita_install(hint)
    if not install:
        return None, "Noita installation not found"
    try:
        return Assets(install), None
    except (OSError, KeyError, ValueError, ET.ParseError, struct.error) as e:
        return None, f"Could not read Noita data: {e}"
