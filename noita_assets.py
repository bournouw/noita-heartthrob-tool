"""Load graphics from the user's own Noita installation at runtime.

Nothing from the game is bundled into the executable: pillar sprites, cave
textures, UI frames and the pixel font are read from the installed game's
data/data.wak and data/fonts each time the app starts.
"""
import csv
import io
import mmap
import os
import re
import struct
import threading
import xml.etree.ElementTree as ET

from PIL import Image

STEAM_DEFAULTS = [
    r"C:\Program Files (x86)\Steam",
    r"C:\Program Files\Steam",
]

UNIX_STEAM_DEFAULTS = [
    "~/.local/share/Steam",
    "~/.steam/steam",
    "~/.steam/root",
    "~/.var/app/com.valvesoftware.Steam/.local/share/Steam",
    "~/Library/Application Support/Steam",
]


def _steam_library_paths():
    paths = []
    roots = list(STEAM_DEFAULTS) if os.name == "nt" else [os.path.expanduser(p) for p in UNIX_STEAM_DEFAULTS]
    for steam in roots:
        vdf = os.path.join(steam, "steamapps", "libraryfolders.vdf")
        paths.append(steam)
        try:
            with open(vdf, encoding="utf-8", errors="replace") as f:
                for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                    paths.append(m.group(1).replace("\\\\", "\\"))
        except OSError:
            pass
    # common extra library locations on other drives (Windows)
    if os.name == "nt":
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
    extras = (
        (r"C:\GOG Games\Noita", r"C:\Program Files (x86)\GOG Galaxy\Games\Noita")
        if os.name == "nt"
        else (os.path.expanduser("~/Games/Noita"), os.path.expanduser("~/GOG Games/Noita"))
    )
    for cand in extras:
        if is_noita_install(cand):
            return cand
    return None


def find_proton_save_dir():
    """Return Steam Proton's save00 path on Linux/Steam Deck if present, else None."""
    if os.name == "nt":
        return None
    rel = os.path.join(
        "steamapps", "compatdata", "881100", "pfx", "drive_c",
        "users", "steamuser", "AppData", "LocalLow", "Nolla_Games_Noita", "save00",
    )
    for lib in _steam_library_paths():
        cand = os.path.join(lib, rel)
        if os.path.isdir(cand):
            return cand
    return None


class Wak:
    """Reader for Noita's data.wak archive (header, then table of contents).

    Keeps the archive memory-mapped (falling back to a locked file handle) so
    hundreds of asset reads avoid repeated open/close syscalls.
    """

    def __init__(self, path):
        self.path = path
        self.index = {}
        self._lock = threading.Lock()
        self._file = open(path, "rb")
        self._mm = None
        try:
            _, count, toc_end, _ = struct.unpack("<4I", self._file.read(16))
            toc = self._file.read(toc_end - 16)
            i = 0
            for _ in range(count):
                off, size, nl = struct.unpack_from("<3I", toc, i)
                i += 12
                name = toc[i:i + nl].decode("utf-8", "replace")
                i += nl
                self.index[name] = (off, size)
            try:
                if os.fstat(self._file.fileno()).st_size > 0:
                    self._mm = mmap.mmap(self._file.fileno(), 0, access=mmap.ACCESS_READ)
            except (OSError, ValueError):
                self._mm = None
        except Exception:
            self.close()
            raise

    def read(self, name):
        off, size = self.index[name]
        mm = self._mm
        if mm is not None:
            return mm[off:off + size]
        with self._lock:
            self._file.seek(off)
            return self._file.read(size)

    def image(self, name):
        return Image.open(io.BytesIO(self.read(name))).convert("RGBA")

    def close(self):
        mm = getattr(self, "_mm", None)
        if mm is not None:
            self._mm = None
            try:
                mm.close()
            except OSError:
                pass
        f = getattr(self, "_file", None)
        if f is not None:
            self._file = None
            try:
                f.close()
            except OSError:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def __del__(self):
        self.close()


class BitmapFont:
    """Noita's pixel font (white glyphs with a 1px black shadow)."""

    def __init__(self, png_path, xml_path):
        self.sheet = Image.open(png_path).convert("RGBA")
        root = ET.parse(xml_path).getroot()
        self.line_h = int(root.findtext("LineHeight", "7").strip())
        self.glyphs = {}
        self._widths = {}
        self.height = 0
        for q in root.iter("QuadChar"):
            a = {k: int(float(v)) for k, v in q.attrib.items()}
            box = (a["rect_x"], a["rect_y"], a["rect_x"] + a["rect_w"], a["rect_y"] + a["rect_h"])
            gid = a["id"]
            w = a["width"]
            self.glyphs[gid] = (self.sheet.crop(box), w, a.get("offset_x", 0), a.get("offset_y", 0))
            self._widths[gid] = w
            self.height = max(self.height, a["rect_h"])
        self._fallback_glyph = self.glyphs.get(ord("?"))
        self._fallback_w = self._widths.get(ord("?"), 0)
        self._space_w = self._widths.get(ord(" "), self._fallback_w)
        self._tint_cache = {}
        self._tint_lock = threading.Lock()

    def _glyph(self, ch):
        return self.glyphs.get(ord(ch), self._fallback_glyph)

    def width(self, text):
        widths = self._widths
        fb = self._fallback_w
        return sum(widths.get(ord(c), fb) for c in text)

    def _tinted(self, ch, color):
        key = (ch, color)
        im = self._tint_cache.get(key)
        if im is None:
            g = self._glyph(ch)[0]
            if color == (255, 255, 255):
                im = g
            else:
                r, _gg, _b, a = g.split()
                # white pixels take the colour, black shadow stays black
                lum = r
                im = Image.merge("RGBA", (
                    lum.point(lambda v: v * color[0] // 255),
                    lum.point(lambda v: v * color[1] // 255),
                    lum.point(lambda v: v * color[2] // 255),
                    a))
            with self._tint_lock:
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
        sp = self._space_w
        for para in text.split("\n"):
            cur = ""
            cur_w = 0
            for word in para.split(" "):
                ww = self.width(word)
                if not cur:
                    cur = word
                    cur_w = ww
                elif cur_w + sp + ww <= max_w:
                    cur = cur + " " + word
                    cur_w += sp + ww
                else:
                    lines.append(cur)
                    cur = word
                    cur_w = ww
            lines.append(cur)
        return lines

    def fit(self, text, max_w):
        if self.width(text) <= max_w:
            return text
        ell_w = self.width("...")
        budget = max_w - ell_w
        if budget <= 0:
            return "..."
        widths = self._widths
        fb = self._fallback_w
        total = 0
        end = 0
        for i, ch in enumerate(text):
            cw = widths.get(ord(ch), fb)
            if total + cw > budget:
                break
            total += cw
            end = i + 1
        return text[:end] + "..."


class Assets:
    """Everything the cavern view needs, loaded from the Noita install."""

    PILLAR_DIR = "data/biome_impl/pillars/"

    def __init__(self, install):
        self.install = install
        wak = Wak(os.path.join(install, "data", "data.wak"))
        self.wak = wak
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
        self.translations, self.names, self._biome_names = self._load_all_translations()
        self._wizard = None

    def close(self):
        self.wak.close()

    def _load_all_translations(self):
        tr, names, biomes = {}, {}, {}
        path = os.path.join(self.install, "data", "translations", "common.csv")
        try:
            with open(path, encoding="utf-8", newline="") as f:
                for row in csv.reader(f):
                    if len(row) > 1 and row[0]:
                        k = row[0]
                        v = row[1].replace("\\n", " ")
                        tr[k] = v
                        if k.startswith("animal_"):
                            names[k[7:]] = row[1]
                        elif k.startswith("biome_"):
                            biomes[k[6:]] = row[1]
        except OSError:
            pass
        return tr, names, biomes

    def names_biome(self, script):
        """Biome display name from the game's translations ('' if none)."""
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
