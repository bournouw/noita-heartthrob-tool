"""Cavern-themed tracker window, drawn with the player's own Noita graphics.

Dashboard layout: all sections (pillars, perks, spells, enemies, stats) are on
screen at once. The selected section gets the large area; the others shrink
into previews beside it. Everything is scaled to fit the window, so nothing ever
needs scrolling. Pixel art uses whole-number scaling when close, otherwise a
sharp-pixel fractional scale.
"""
import io
import math
import os
import random
import threading
import tkinter as tk
import traceback
import webbrowser
from datetime import date
from tkinter import filedialog, ttk

from PIL import Image, ImageDraw, ImageEnhance, ImageTk

import poster_extras as PX
import render as R
import save_extras as X
import save_stats
from pillar_data import PILLARS, wiki_source

PANEL_MIN, PANEL_MAX = 256, 320
ROW_H = 11
BTN_H = 17
CELL = 20
GAP = 2
MAIN_FRACTION = 0.68      # share of the content area given to the selected section
TREE_GROUND_FRACTION = 0.24  # Giant Tree theme: share of the pillars area kept for the tree below the pillars
TABS = [("pillars", "Pillars"), ("perks", "Perks"), ("spells", "Spells"), ("enemies", "Enemies"),
        ("stats", "Stats"), ("themes", "Themes")]
MISSING_TITLE = {"pillars": "Locked pillars", "perks": "Locked perks",
                 "spells": "Locked spells", "enemies": "Locked enemies",
                 "stats": "Biomes never reached", "themes": "Biome themes"}
GROUP_COLORS = {
    "Projectile": (214, 110, 96), "Static projectile": (226, 160, 90), "Projectile modifier": (110, 160, 220),
    "Multicast": (190, 190, 120), "Material": (120, 200, 140), "Other": (170, 150, 200),
    "Utility": (140, 200, 210), "Passive": (200, 140, 180), "Perks": (233, 196, 106), "Creatures": (200, 120, 110),
}


def _groups(items):
    groups = []
    for n, it in enumerate(items):
        g = (it.extra or {}).get("grid_group", it.group) if isinstance(it.extra, dict) else it.group
        if not groups or groups[-1][0] != g:
            groups.append((g, []))
        groups[-1][1].append(n)
    return groups


def _grid_size(groups, per_row):
    """(width, height) in game pixels of a grid with this many icons per row."""
    headers = len(groups) > 1
    w = 14 + per_row * (CELL + GAP) - GAP
    h = 14
    for _g, ix in groups:
        h += ((len(ix) + per_row - 1) // per_row) * (CELL + GAP) + (15 if headers else 0)
    return w, h


class _RecFont:
    """Wraps a BitmapFont and records each run of text drawn onto one target image."""

    def __init__(self, font, runs, target, line_h):
        self._f, self._runs, self._target, self._line_h = font, runs, target, line_h

    def __getattr__(self, name):
        return getattr(self._f, name)

    def draw(self, dst, xy, text, color=(255, 255, 255)):
        if dst is self._target and text.strip():
            self._runs.append((int(xy[0]), int(xy[1]), text, self._f, self._line_h))
        return self._f.draw(dst, xy, text, color)


def _flat(img):
    """Opaque RGB copy over black (Tk draws opaque images far faster than see-through ones)."""
    base = Image.new("RGBA", img.size, (0, 0, 0, 255))
    base.alpha_composite(img)
    return base.convert("RGB")


def _nice_scale(k):
    """Snap to a whole number when close, so pixel art stays perfectly crisp."""
    if k >= 1 and k - int(k) < 0.15:
        return float(int(k))
    return k


def _scaled(img, k):
    """Scale pixel art by k: nearest-neighbour for whole numbers, sharp resampling otherwise."""
    if k == int(k):
        k = int(k)
        return img if k == 1 else img.resize((img.width * k, img.height * k), Image.NEAREST)
    size = (max(1, round(img.width * k)), max(1, round(img.height * k)))
    if k > 1:
        up = int(k) + 1
        img = img.resize((img.width * up, img.height * up), Image.NEAREST)
    return img.resize(size, Image.LANCZOS)


def _copy_image_to_clipboard(img):
    """Copy a PIL Image to the Windows clipboard (CF_DIB). Returns (ok, error_message)."""
    rgb = img.convert("RGB")
    try:
        import ctypes
        buf = io.BytesIO()
        rgb.save(buf, "BMP")
        dib = buf.getvalue()[14:]  # strip 14-byte BMP file header -> CF_DIB
        CF_DIB = 8
        GMEM_MOVEABLE = 0x0002
        k32 = ctypes.windll.kernel32
        u32 = ctypes.windll.user32
        hmem = k32.GlobalAlloc(GMEM_MOVEABLE, len(dib))
        if not hmem:
            return False, "GlobalAlloc failed"
        ptr = k32.GlobalLock(hmem)
        ctypes.memmove(ptr, dib, len(dib))
        k32.GlobalUnlock(hmem)
        if not u32.OpenClipboard(0):
            k32.GlobalFree(hmem)
            return False, "Could not open clipboard"
        try:
            u32.EmptyClipboard()
            u32.SetClipboardData(CF_DIB, hmem)
        finally:
            u32.CloseClipboard()
        return True, ""
    except Exception as e:
        return False, str(e)


class _BiomeAnimator:
    """Lightweight native Tk Canvas particle & flame animator tailored to each Noita biome."""

    FRAME_MS = 38  # ~26 FPS, <0.5 ms per frame via canvas.coords()

    def __init__(self, root, canvas, below_item, above_item):
        self.root = root
        self.canvas = canvas
        self.below_item = below_item
        self.above_item = above_item
        self.enabled = True
        self.theme_key = "giant_tree"
        self.bounds = (800, 600)
        self.torches = []   # [(sx, sy)] in screen pixels for Wizards' Den flame flicker
        self._particles = []
        self._torch_items = []
        self._job = None
        self._tick = 0
        self._rnd = random.Random(1337)

    def configure(self, theme_key, width, height, torches=(), enabled=True):
        self.theme_key = theme_key
        self.bounds = (max(60, int(width)), max(60, int(height)))
        self.torches = list(torches)
        self.enabled = bool(enabled)
        self._rebuild()

    def stop(self):
        if self._job is not None:
            try:
                self.root.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        self._clear()

    def _clear(self):
        try:
            self.canvas.delete("biome_anim")
        except tk.TclError:
            pass
        self._particles.clear()
        self._torch_items.clear()

    def _rebuild(self):
        self._clear()
        if self._job is not None:
            try:
                self.root.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        if not self.enabled:
            return
        w, h = self.bounds
        kind, colors, _desc = PX.theme_animation(self.theme_key)
        rnd = self._rnd
        c = self.canvas
        count = {
            "leaves": 34, "snow": 48, "embers": 36, "lava": 44, "spores": 38, "fireflies": 28,
            "arcane": 36, "sparks": 34, "acid": 34, "wisps": 30, "stars": 42, "sand": 48,
        }.get(kind, 36)
        for _ in range(count):
            col = rnd.choice(colors)
            x = rnd.uniform(6, w - 6)
            y = rnd.uniform(6, h - 6)
            sz = rnd.choice((2, 3, 3, 4)) if kind in ("leaves", "snow", "spores", "fireflies", "wisps", "acid") else rnd.choice((2, 2, 3))
            phase = rnd.uniform(0, math.tau)
            if kind == "leaves":
                vx, vy = rnd.uniform(0.25, 0.95), rnd.uniform(0.30, 0.90)
            elif kind == "snow":
                vx, vy = rnd.uniform(-0.35, 0.35), rnd.uniform(0.65, 1.85)
            elif kind in ("embers", "lava"):
                spd = 1.4 if kind == "lava" else 0.9
                vx, vy = rnd.uniform(-0.4, 0.4), -rnd.uniform(0.55, 1.65) * spd
            elif kind == "spores":
                vx, vy = rnd.uniform(-0.25, 0.25), -rnd.uniform(0.18, 0.65)
            elif kind == "fireflies":
                ang = rnd.uniform(0, math.tau)
                spd = rnd.uniform(0.45, 1.1)
                vx, vy = math.cos(ang) * spd, math.sin(ang) * spd
            elif kind == "arcane":
                vx, vy = rnd.uniform(-0.3, 0.3), -rnd.uniform(0.25, 0.85)
            elif kind == "sparks":
                vx, vy = rnd.uniform(-1.8, 1.8), rnd.uniform(0.9, 2.8)
            elif kind == "acid":
                vx, vy = rnd.uniform(-0.2, 0.2), -rnd.uniform(0.45, 1.25)
            elif kind == "wisps":
                vx, vy = rnd.uniform(-0.3, 0.3), -rnd.uniform(0.22, 0.6)
            elif kind == "stars":
                vx, vy = rnd.uniform(-0.08, 0.08), rnd.uniform(-0.08, 0.08)
            else:  # sand
                vx, vy = rnd.uniform(0.8, 2.1), rnd.uniform(0.45, 1.35)
            if kind in ("fireflies", "acid", "spores", "wisps"):
                item = c.create_oval(x, y, x + sz, y + sz, fill=col, outline="", tags="biome_anim")
            else:
                item = c.create_rectangle(x, y, x + sz, y + sz, fill=col, outline="", tags="biome_anim")
            self._particles.append({
                "id": item, "x": x, "y": y, "vx": vx, "vy": vy, "sz": sz,
                "phase": phase, "speed": rnd.uniform(0.05, 0.14), "col": col, "colors": colors,
                "life": rnd.randint(20, 120),
            })
        # Live flickering ghostly flames on Wizards' Den torches
        for tx, ty in self.torches:
            if 0 <= tx < w and 0 <= ty < h:
                glow = c.create_oval(tx - 6, ty - 8, tx + 6, ty + 4, fill="#4ca8d8", outline="",
                                     stipple="gray25", tags="biome_anim")
                core = c.create_rectangle(tx - 2, ty - 5, tx + 2, ty, fill="#a8e8ff", outline="", tags="biome_anim")
                self._torch_items.append((glow, core, tx, ty, rnd.uniform(0, math.tau)))
        try:
            c.tag_raise("biome_anim", self.above_item)
            c.tag_lower("biome_anim", self.below_item)
        except tk.TclError:
            pass
        self._step()

    def _step(self):
        self._job = None
        if not self.enabled:
            return
        try:
            if not self.root.winfo_exists():
                return
        except tk.TclError:
            return
        self._tick += 1
        w, h = self.bounds
        kind = PX.theme_animation(self.theme_key)[0]
        c = self.canvas
        rnd = self._rnd
        t = self._tick
        for p in self._particles:
            p["phase"] += p["speed"]
            ph = p["phase"]
            if kind == "leaves":
                p["x"] += p["vx"] + math.sin(ph) * 0.65
                p["y"] += p["vy"] + math.cos(ph * 0.8) * 0.22
            elif kind == "snow":
                p["x"] += p["vx"] + math.sin(ph) * 0.55
                p["y"] += p["vy"]
            elif kind in ("embers", "lava"):
                p["x"] += p["vx"] + math.sin(ph * 1.4) * 0.45
                p["y"] += p["vy"]
                if (t + p["life"]) % 9 == 0:
                    c.itemconfigure(p["id"], fill=rnd.choice(p["colors"]))
            elif kind == "spores":
                p["x"] += math.sin(ph) * 0.45
                p["y"] += p["vy"] + math.cos(ph * 0.7) * 0.18
            elif kind == "fireflies":
                p["vx"] = max(-1.3, min(1.3, p["vx"] + math.sin(ph * 1.3) * 0.08))
                p["vy"] = max(-1.3, min(1.3, p["vy"] + math.cos(ph * 1.1) * 0.08))
                p["x"] += p["vx"]
                p["y"] += p["vy"]
                if (t + p["life"]) % 14 == 0:
                    vis = math.sin(ph * 1.5) > -0.35
                    c.itemconfigure(p["id"], state="normal" if vis else "hidden")
            elif kind == "arcane":
                p["x"] += math.cos(ph) * 0.6
                p["y"] += p["vy"]
                if (t + p["life"]) % 12 == 0:
                    c.itemconfigure(p["id"], fill=rnd.choice(p["colors"]))
            elif kind == "sparks":
                p["x"] += p["vx"]
                p["y"] += p["vy"]
                p["life"] -= 1
                if p["life"] <= 0:
                    p["x"], p["y"] = rnd.uniform(10, w - 10), rnd.uniform(10, h * 0.65)
                    p["vx"], p["vy"] = rnd.uniform(-2.2, 2.2), rnd.uniform(1.0, 3.2)
                    p["life"] = rnd.randint(15, 50)
                    c.itemconfigure(p["id"], fill=rnd.choice(p["colors"]))
            elif kind == "acid":
                p["x"] += math.sin(ph * 1.2) * 0.3
                p["y"] += p["vy"]
            elif kind == "wisps":
                p["x"] += math.sin(ph) * 0.55
                p["y"] += p["vy"]
                if (t + p["life"]) % 16 == 0:
                    c.itemconfigure(p["id"], fill=rnd.choice(p["colors"]))
            elif kind == "stars":
                p["x"] += p["vx"]
                p["y"] += p["vy"]
                if (t + p["life"]) % 10 == 0:
                    vis = math.sin(ph * 1.6) > -0.2
                    c.itemconfigure(p["id"], state="normal" if vis else "hidden",
                                    fill=rnd.choice(p["colors"]))
            else:  # sand
                p["x"] += p["vx"] + math.sin(ph) * 0.2
                p["y"] += p["vy"]
            # wrap around bounds
            if p["x"] < -6:
                p["x"] = w + 4
            elif p["x"] > w + 6:
                p["x"] = -4
            if p["y"] < -6:
                p["y"] = h + 4
                p["x"] = rnd.uniform(6, w - 6)
            elif p["y"] > h + 6:
                p["y"] = -4
                p["x"] = rnd.uniform(6, w - 6)
            sz = p["sz"]
            c.coords(p["id"], p["x"], p["y"], p["x"] + sz, p["y"] + sz)
        # Animate Wizards' Den torch flames
        for glow, core, tx, ty, ph0 in self._torch_items:
            ph = t * 0.25 + ph0
            dx = math.sin(ph * 1.7) * 1.5
            dy = math.cos(ph * 2.3) * 1.5
            r = 5.5 + math.sin(ph * 2.0) * 1.8
            c.coords(glow, tx + dx - r, ty + dy - r - 2, tx + dx + r, ty + dy + r - 2)
            c.coords(core, tx + dx - 2, ty + dy - 5, tx + dx + 2, ty + dy)
            if t % 5 == 0:
                c.itemconfigure(core, fill=rnd.choice(("#a8e8ff", "#d8f6ff", "#78cdff")))
        self._job = self.root.after(self.FRAME_MS, self._step)


class CavernApp:
    def __init__(self, root, assets, ctx, catalog=None):
        """ctx supplies: get_flags(), flags_dir(), save_dir(), choose_save(), refresh_from_disk(), cfg."""
        self.root = root
        self.a = assets
        self.ctx = ctx
        self.cat = catalog
        self.art = R.PieceArt(assets)
        self._theme_list = PX.theme_list(assets)
        valid_theme_keys = {k for k, _ in self._theme_list}
        cfg = getattr(ctx, "cfg", {})
        if cfg.get("app_theme_user_set") and cfg.get("app_theme") in valid_theme_keys:
            self.app_theme = cfg["app_theme"]
        else:
            self.app_theme = "giant_tree"
        self.theme_anim_on = bool(cfg.get("theme_anim", True))
        self._base_label_colors = dict(self.LABEL_COLORS)
        self._cave_theme = R.make_theme(assets, "cave")
        self._apply_theme_colors(self.app_theme)
        self.ui = 1
        self.cw, self.ch = 1000, 800
        self.panel_w = PANEL_MIN
        self.panel_phys = 300
        self.panel_origin = (0, 0)
        self.tabs_origin = (8, 6)
        self._list_rect = (0, 0, 0, 0)
        saved_tab = cfg.get("tab", "pillars")
        valid_tabs = {k for k, _ in TABS if k in ("pillars", "themes") or catalog is not None}
        self.tab = saved_tab if saved_tab in valid_tabs else "pillars"
        self.hover = None        # ("piece", key) | ("row", n) | ("btn", name) | ("tab", name) | ("section", name)
        self.selected = None     # key of the pinned item
        self.scroll = 0
        self._bones_scroll = 0
        self._bones_scroll_info = None   # dict with screen rects & scale for Ghost Wands scrollbar
        self._bones_dragging = False
        self._bones_drag_grab = 0.0
        self._bones_under_patch = None
        self._last_bg_rgb = None
        self.message = ""
        self.boxes = {}          # key -> rect in screen pixels
        self._section_boxes = {} # section name -> [(key, rect), ...] for fast hit testing
        self.sections = {}       # section name -> rect in screen pixels
        self.buttons, self.tabs, self.rows = {}, {}, []
        self.missing = []
        self.progress = None
        self.stats = None
        self.statsdata = None
        self._scene_assets = None
        self._scene_lock = threading.Lock()
        self._bg_cache = {}
        self._bg_torches = []
        self._content_cache = {}
        self._size = None
        self._resize_job = None
        self._flash_job = None
        self._sel_job = None
        self._reload_busy = False
        self._search_text = ""
        self._missing_only = False
        self._search_visible = False

        # Session cache (persisted alongside config.json if available)
        from save_cache import SessionCache
        cache_path = None
        if hasattr(ctx, "cache_path"):
            cache_path = ctx.cache_path()
        self._session_cache = SessionCache(cache_path)

        root.title("Noita Heartthrob Tool")
        root.configure(bg="black")
        root.minsize(800, 560)
        geom = cfg.get("geometry")
        if geom:
            try:
                root.geometry(geom)
            except tk.TclError:
                geom = None
        if not geom:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            root.geometry(f"{int(sw * 0.85)}x{int(sh * 0.85)}+{int(sw * 0.05)}+{int(sh * 0.04)}")
            try:
                root.state("zoomed")   # maximise to the work area (taskbar excluded)
            except tk.TclError:
                pass
        self.canvas = tk.Canvas(root, bg="black", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.bg_item = self.canvas.create_image(0, 0, anchor="nw")
        self.tabs_item = self.canvas.create_image(0, 0, anchor="nw")
        self.panel_item = self.canvas.create_image(0, 0, anchor="nw")
        self.info_item = self.canvas.create_image(0, 0, anchor="nw")
        self.tip_item = self.canvas.create_image(0, 0, anchor="nw", state="hidden")
        self.sel_hl = self.canvas.create_rectangle(0, 0, 0, 0, outline="", width=1)   # pinned item
        self.hl_item = self.canvas.create_rectangle(0, 0, 0, 0, outline="", width=1)  # hovered item
        self._info_job = None
        self.row_hl = self.canvas.create_rectangle(0, 0, 0, 0, outline="", width=1)
        self.sec_hl = self.canvas.create_rectangle(0, 0, 0, 0, outline="", width=1)
        self._animator = _BiomeAnimator(root, self.canvas, below_item=self.panel_item, above_item=self.bg_item)
        self._info_cache = {}      # (focus key, tab, ui, version) -> PhotoImage
        self._info_version = 0
        self._info_shown = None
        self._motion_pending = None
        self._map_rects = {}       # info cache key -> (x, y, w, h, zoom, item) of its heatmap
        self._info_text = {}       # info cache key -> (flat 1x image, [(x, y, text, font, line_h)])
        self._sel = None           # text selection in the details: [anchor, cursor] as (run, char)
        self._selecting = False
        self._tip_cache = {}
        self._tip_text = None
        self._build_search_bar()

        self.canvas.bind("<Motion>", self.on_motion)
        self.canvas.bind("<Leave>", lambda e: self.set_hover(None))
        self.canvas.bind("<Button-1>", self.on_click)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.canvas.bind("<Double-Button-1>", self.on_double)
        self.canvas.bind("<Button-3>", self.on_right_click)
        root.bind("<Control-c>", lambda e: self._on_copy_key())
        root.bind("<Control-a>", lambda e: self._on_select_all_key())
        root.bind("<Control-f>", lambda e: self.open_search())
        root.bind("<Control-m>", lambda e: self.toggle_missing_only())
        root.bind("<Control-r>", lambda e: self._manual_refresh())
        root.bind("<F5>", lambda e: self._manual_refresh())
        root.bind("<Escape>", lambda e: self._on_escape())
        root.bind("<Key>", self._on_key)
        root.bind("<Up>", lambda e: self._step_missing(-1))
        root.bind("<Down>", lambda e: self._step_missing(1))
        self.canvas.bind("<MouseWheel>", self.on_wheel)
        self.canvas.bind("<Configure>", self._on_configure)
        root.update_idletasks()
        self.reload()
        if self.cat is not None:   # build spawn heatmaps quietly in the background
            self._warm_queue = list(self.cat.spells) + list(self.cat.enemies)
            self.root.after(400, self._warm_heatmaps)

    def _apply_theme_colors(self, theme_key):
        """Apply theme accent colors and UI frames to the live application."""
        self.app_theme = theme_key
        self._wizard_theme = R.set_theme(self.a, theme_key)
        g = self._wizard_theme.gold
        self._hl_hex = f"#{g[0]:02x}{g[1]:02x}{g[2]:02x}"
        base_gold = R._CAVE_COLORS[0]
        self.LABEL_COLORS = {k: (g if v == base_gold else v) for k, v in self._base_label_colors.items()}

    def set_app_theme(self, theme_key):
        """Switch the application's biome theme, update animations, and persist to config."""
        if theme_key == self.app_theme:
            return
        self._apply_theme_colors(theme_key)
        self._bg_cache.clear()
        self._content_cache.clear()
        self._info_cache.clear()
        self._tip_cache.clear()
        self._info_version += 1
        cfg = getattr(self.ctx, "cfg", None)
        if isinstance(cfg, dict):
            cfg["app_theme"] = theme_key
            cfg["app_theme_user_set"] = True
            if hasattr(self.ctx, "save_cfg"):
                self.ctx.save_cfg()
        label = next((lb for k, lb in self._theme_list if k == theme_key), theme_key)
        self.message = f"Theme: {label}"
        self.draw_static()
        self.draw_panel()
        self._place_search_bar()

    def toggle_theme_anim(self):
        self.theme_anim_on = not self.theme_anim_on
        cfg = getattr(self.ctx, "cfg", None)
        if isinstance(cfg, dict):
            cfg["theme_anim"] = self.theme_anim_on
            if hasattr(self.ctx, "save_cfg"):
                self.ctx.save_cfg()
        self._content_cache.clear()
        self._info_cache.clear()
        self._info_version += 1
        self._restart_animator()
        self.draw_static()
        self.draw_panel()

    def _restart_animator(self):
        if hasattr(self, "_animator"):
            self._animator.configure(
                self.app_theme, max(80, self.cw - self.panel_phys), self.ch,
                torches=self._bg_torches, enabled=self.theme_anim_on,
            )

    def _build_search_bar(self):
        """Compact dark search & missing-only overlay bar toggled with Ctrl+F or /."""
        self._search_frame = tk.Frame(self.canvas, bg="#1a1224", highlightbackground="#8a6eb4", highlightthickness=1)
        tk.Label(self._search_frame, text="Filter:", bg="#1a1224", fg="#c9a0ff",
                 font=("Segoe UI", 9, "bold")).pack(side="left", padx=(6, 4))
        self._search_var = tk.StringVar()
        self._search_var.trace_add("write", lambda *_: self._on_search_change())
        self._search_entry = tk.Entry(
            self._search_frame, textvariable=self._search_var, width=22,
            bg="#261a36", fg="#ded6ec", insertbackground="#c9a0ff", relief="flat", font=("Segoe UI", 9),
        )
        self._search_entry.pack(side="left", padx=(0, 6), pady=3)
        self._missing_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            self._search_frame, text="Locked only", variable=self._missing_var,
            command=self._on_search_change, bg="#1a1224", fg="#ded6ec", selectcolor="#3a2a4e",
            activebackground="#1a1224", activeforeground="#c9a0ff", font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 4))
        tk.Button(
            self._search_frame, text="x", command=self.close_search,
            bg="#261a36", fg="#c9a0ff", relief="flat", font=("Segoe UI", 8, "bold"), padx=4,
        ).pack(side="left", padx=(0, 4))
        self._search_win = self.canvas.create_window(0, 0, window=self._search_frame, anchor="ne", state="hidden")

    def _place_search_bar(self):
        if self._search_visible:
            x = max(240, self.cw - self.panel_phys - 10)
            y = self.tabs_origin[1]
            self.canvas.coords(self._search_win, x, y)
            self.canvas.itemconfigure(self._search_win, state="normal")
            self.canvas.tag_raise(self._search_win)
        else:
            self.canvas.itemconfigure(self._search_win, state="hidden")

    def open_search(self):
        self._search_visible = True
        self._place_search_bar()
        self._search_entry.focus_set()
        self._search_entry.select_range(0, "end")

    def close_search(self):
        self._search_visible = False
        self._place_search_bar()
        if self._search_var.get() or self._missing_var.get():
            self._search_var.set("")
            self._missing_var.set(False)
            self._on_search_change()
        self.canvas.focus_set()

    def toggle_missing_only(self):
        self._missing_var.set(not self._missing_var.get())
        if self._missing_var.get() and not self._search_visible:
            self._search_visible = True
            self._place_search_bar()
        self._on_search_change()

    def _on_search_change(self):
        q = self._search_var.get().strip().lower()
        mo = self._missing_var.get()
        if q == self._search_text and mo == self._missing_only:
            return
        self._search_text = q
        self._missing_only = mo
        self._content_cache.clear()
        self._compute_missing()
        self.draw_static()
        self.draw_panel()

    def _matches_item(self, item):
        if self._missing_only and self.progress and self.progress.unlocked(item):
            return False
        q = self._search_text
        if not q:
            return True
        if q in (item.name or "").lower() or q in (item.key or "").lower() or q in (item.group or "").lower():
            return True
        if item.desc and q in item.desc.lower():
            return True
        if self.cat is not None:
            if item.kind == "enemy":
                biomes = self.cat.enemy_biomes.get(item.key, ())
                if any(q in b.lower() for b in biomes):
                    return True
            elif item.kind == "spell":
                off = 0 if item.extra.get("type") == "ACTION_TYPE_PROJECTILE" else 1
                for lv, _p in self.cat._spell_tiers(item):
                    if any(q in b.lower() for b in self.cat.wand_biomes.get(lv - off, ())):
                        return True
        return False

    def _matches_pillar(self, pi, i):
        pname, _c, pieces = PILLARS[pi]
        flag, label, name, how = pieces[i]
        if self._missing_only and flag in self.flags:
            return False
        q = self._search_text
        if not q:
            return True
        return q in name.lower() or q in label.lower() or q in flag.lower() or q in pname.lower() or q in how.lower()

    def _warm_heatmaps(self):
        for _ in range(12):
            if not self._warm_queue:
                return
            self.cat.heat_map(self._warm_queue.pop())
        self.root.after(15, self._warm_heatmaps)

    def _search_focused(self):
        try:
            return self.root.focus_get() is self._search_entry
        except Exception:
            return False

    def _on_copy_key(self):
        if self._search_focused():
            return
        self.copy_selection()

    def _on_select_all_key(self):
        if self._search_focused():
            return
        self.select_all()

    def _on_escape(self):
        if self._search_visible:
            self.close_search()
        elif self.selected is not None:
            self.selected = None
            self.draw_panel()

    def _on_key(self, ev):
        if self._search_focused():
            return
        ch = (ev.char or "").lower()
        if not ch:
            return
        if ch == "/":
            self.open_search()
            return
        if ch in "123456":
            idx = int(ch) - 1
            if idx < len(TABS):
                key = TABS[idx][0]
                if key in ("pillars", "themes") or self.cat is not None:
                    self.switch_tab(key)
            return
        if ch == "w":
            self.open_focused_wiki()

    def _step_missing(self, delta):
        if self._search_focused() or not self.missing or self.tab == "stats":
            return
        if self.selected in self.missing:
            idx = self.missing.index(self.selected) + delta
        else:
            idx = 0 if delta > 0 else len(self.missing) - 1
        idx = max(0, min(len(self.missing) - 1, idx))
        self.selected = self.missing[idx]
        vis = getattr(self, "_visible_rows", 5)
        if idx < self.scroll:
            self.scroll = idx
        elif idx >= self.scroll + vis:
            self.scroll = idx - vis + 1
        self.draw_panel()

    def _manual_refresh(self):
        self.ctx.refresh_from_disk()
        self.message = "Refreshed from save."
        self.reload()

    def persist_state(self):
        """Save window geometry, active tab, and theme to config.json."""
        if hasattr(self, "_animator"):
            self._animator.stop()
        cfg = getattr(self.ctx, "cfg", None)
        if cfg is None:
            return
        cfg["tab"] = self.tab
        cfg["app_theme"] = self.app_theme
        cfg["theme_anim"] = self.theme_anim_on
        try:
            if self.root.state() == "normal":
                cfg["geometry"] = self.root.geometry()
        except tk.TclError:
            pass
        if hasattr(self.ctx, "save_cfg"):
            self.ctx.save_cfg()

    # ------------------------------------------------------------ layout
    def _on_configure(self, _ev):
        if self._resize_job:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(120, self._apply_resize)

    def _apply_resize(self):
        self._resize_job = None
        if self.relayout():
            self.draw_static()
            self.draw_panel()
            self._place_search_bar()

    def relayout(self, force=False):
        """Read the window size and pick the text scale. True if anything changed."""
        cw = max(self.canvas.winfo_width(), 200)
        ch = max(self.canvas.winfo_height(), 200)
        if (cw, ch) == self._size and not force:
            return False
        self._size = (cw, ch)
        self.cw, self.ch = cw, ch
        self.ui = max(1, min(5, int(ch / 650 + 0.45)))
        self.panel_w = max(PANEL_MIN, min(PANEL_MAX, (cw // self.ui) // 5))
        self.panel_phys = (self.panel_w + 12) * self.ui
        self.canvas.configure(scrollregion=(0, 0, cw, ch))
        for it in (self.hl_item, self.sel_hl, self.row_hl, self.sec_hl):
            self.canvas.itemconfigure(it, width=max(1, self.ui))
        self._info_cache.clear()
        return True

    def _pillar_area(self, box, focused):
        """Content area (ix, iy, iw, ih) for the pillars inside its frame box, screen pixels."""
        u = self.ui
        x, y, w, h = box
        title_h = 13 * u
        ix, iy = x + 5 * u, y + title_h + 3 * u
        iw, ih = w - 10 * u, h - title_h - 8 * u
        if focused:
            iy += 34 * u      # the big title over the pillars
            ih -= 34 * u
            if self.app_theme == "giant_tree":
                # lift the pillars so their bases stand on top of the tree, as in game
                ih -= int(ih * TREE_GROUND_FRACTION)
        return ix, iy, iw, ih

    def _pillar_ground(self, box):
        """(centre_x, ground_y, pitch) of the drawn pillars in the focused pillars box."""
        ix, iy, iw, ih = self._pillar_area(box, True)
        content, _rects = self._pillars_content()
        k = _nice_scale(min(iw / content.width, ih / content.height))
        pw, ph = _scaled(content, k).size
        ox = ix + (iw - pw) // 2
        oy = iy + ih - ph
        floor = content.height - 2           # draw_pillars floor_y in _pillars_content
        cx = ox + (10 + R.PILLARS_W / 2) * k
        return cx, oy + floor * k, (R.PIECE + R.COL_GAP) * k

    def section_boxes(self):
        """Screen rectangles (x, y, w, h) for the selected section and the previews."""
        u = self.ui
        top = self.tabs_origin[1] + (BTN_H + 2) * u + 6 * u
        left = 8
        right = self.cw - self.panel_phys - 6
        bottom = self.ch - 8
        W, H = right - left, bottom - top
        if self.tab == "themes":
            return {"themes": (left, top, W, H)}
        others = [k for k, _ in TABS if k != self.tab and k != "themes" and (k == "pillars" or self.cat is not None)]
        if not others:
            return {self.tab: (left, top, W, H)}
        gap = 6 * u
        boxes = {}
        if W >= H * 1.15:     # wide: previews stacked in a column on the right
            mw = int((W - gap) * (0.78 if self.tab == "stats" else MAIN_FRACTION))
            boxes[self.tab] = (left, top, mw, H)
            sx, sw = left + mw + gap, W - mw - gap
            sh = (H - gap * (len(others) - 1)) // len(others)
            for i, k in enumerate(others):
                boxes[k] = (sx, top + i * (sh + gap), sw, sh)
        else:                 # tall: previews side by side along the bottom
            mh = int((H - gap) * (0.78 if self.tab == "stats" else MAIN_FRACTION))
            boxes[self.tab] = (left, top, W, mh)
            sy, sh = top + mh + gap, H - mh - gap
            sw = (W - gap * (len(others) - 1)) // len(others)
            for i, k in enumerate(others):
                boxes[k] = (left + i * (sw + gap), sy, sw, sh)
        return boxes

    # ------------------------------------------------------------ data
    def _load_save_bundle(self, save, flags):
        """Single-pass save load safe to run on a worker thread."""
        snap = self._session_cache.load_snapshot(save) if save else None
        stats = save_stats.aggregate(save, self.a.enemy_name, snapshot=snap) if save else None
        unlocked = sum(1 for _n, _c, ps in PILLARS for p in ps if p[0] in flags)
        progress = statsdata = None
        if self.cat is not None:
            from progress_data import Progress
            import stats_view
            progress = Progress(self.cat, flags, save, snapshot=snap)
            statsdata = stats_view.StatsData(self.cat, save, snapshot=snap)
        return flags, stats, unlocked, progress, statsdata

    def _apply_save_bundle(self, bundle):
        flags, stats, unlocked, progress, statsdata = bundle
        self.flags = flags
        self.stats = stats
        self.unlocked = unlocked
        if self.cat is not None:
            self.progress = progress
            self.statsdata = statsdata
        self._content_cache.clear()
        self._info_cache.clear()
        self._info_version += 1
        self._compute_missing()
        self.relayout(force=True)
        self.draw_static()
        self.draw_panel()
        self._place_search_bar()

    def reload(self):
        flags = set(self.ctx.get_flags())
        save = self.ctx.save_dir()
        self._apply_save_bundle(self._load_save_bundle(save, flags))

    def reload_async(self, message=None):
        """Refresh save data on a background thread so auto-polling never stalls Tk."""
        if self._reload_busy:
            return
        self._reload_busy = True
        done = []
        save = self.ctx.save_dir()   # read on the Tk thread, so a later folder switch is detectable

        def worker():
            try:
                self.ctx.refresh_from_disk()
                flags = set(self.ctx.get_flags())
                done.append((self._load_save_bundle(save, flags), None))
            except Exception as e:
                traceback.print_exc()
                done.append((None, e))

        def poll():
            if not done:
                self.root.after(20, poll)
                return
            self._reload_busy = False
            bundle, err = done[0]
            if self.ctx.save_dir() != save:
                return   # the user picked another save folder meanwhile; that load wins
            if bundle is None:
                self.message = f"Refresh failed: {err}"
                self.draw_panel()
                return
            if message is not None:
                self.message = message
            self._apply_save_bundle(bundle)

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(20, poll)

    def _tab_items(self, tab):
        if self.cat is None:
            return []
        return {"perks": self.cat.perks, "spells": self.cat.spells,
                "enemies": self.cat.enemies}.get(tab, [])

    def _compute_missing(self):
        q = self._search_text
        if self.tab == "stats":
            names = self.statsdata.never if getattr(self, "statsdata", None) else []
            self.missing = [("stats", n) for n in names if (not q or q in n.lower())]
        elif self.tab == "themes":
            self.missing = [("theme", k) for k, lbl in self._theme_list
                            if (not q or q in lbl.lower() or q in k.lower())]
        elif self.tab == "pillars":
            self.missing = [("pillar", pi, i) for pi, (_n, _c, ps) in enumerate(PILLARS)
                            for i, p in enumerate(ps)
                            if p[0] not in self.flags and self._matches_pillar(pi, i)]
        else:
            items = self._tab_items(self.tab)
            self.missing = [(self.tab, n) for n, it in enumerate(items)
                            if not self.progress.unlocked(it) and self._matches_item(it)]
        self.scroll = min(self.scroll, max(0, len(self.missing) - 1))

    def tab_count(self, tab):
        if tab == "pillars":
            return self.unlocked, R.TOTAL
        if tab == "stats":
            sd = getattr(self, "statsdata", None)
            return (sd.s["wins"], sd.s["runs"]) if sd else (0, 0)
        if tab == "themes":
            return len(self._theme_list), len(self._theme_list)
        if self.progress is None:
            return 0, 0
        return self.progress.counts(self._tab_items(tab))

    def item_of(self, key):
        return self._tab_items(key[0])[key[1]]

    # ------------------------------------------------------------ drawing helpers
    def _show(self, item, img, x=0, y=0, scale=1):
        big = _scaled(img, scale) if scale != 1 else img
        photo = ImageTk.PhotoImage(big)
        self.canvas.itemconfigure(item, image=photo)
        self.canvas.coords(item, x, y)
        setattr(self, f"_photo_{item}", photo)  # keep a reference

    def _background(self, light_center, tree_box=None, tree_ground=None):
        """Cavern backdrop at screen size in the active biome theme (drawn in game pixels, then scaled)."""
        cw, ch = self.cw, self.ch
        key = (self.app_theme, cw, ch, light_center, tree_box, tree_ground)
        if key not in self._bg_cache:
            if len(self._bg_cache) > 8:
                self._bg_cache.clear()
            s = max(1.0, _nice_scale(ch / R.SCENE_H))
            W, H = max(1, int(cw / s)), max(1, int(ch / s))
            ground_y = pitch = None
            if self.app_theme == "giant_tree":
                if tree_ground is not None:
                    gx, gy, gp = tree_ground
                    tree_cx, ground_y, pitch = gx / s, gy / s, gp / s
                    tree_span = tree_base_y = None
                elif tree_box is not None:
                    tx0, ty0, tw0, th0 = tree_box
                    tree_cx = (tx0 + tw0 / 2) / s
                    tree_span = tw0 / s
                    tree_base_y = (ty0 + th0) / s
                else:
                    tree_cx = light_center[0] / s
                    tree_span = (cw - self.panel_phys) / s
                    tree_base_y = None
            else:
                tree_cx = tree_span = tree_base_y = None
            img, light_col, torches = PX.backdrop_ex(
                self.a, self.app_theme, W, H, seed=5,
                center_x=tree_cx, span_w=tree_span, base_y=tree_base_y,
                ground_y=ground_y, pillar_pitch=pitch,
            )
            lx, ly = int(light_center[0] / s), int(light_center[1] / s)
            glow_str = 0.18 if self.app_theme == "giant_tree" else 0.45
            vig_str = 0.20 if self.app_theme == "giant_tree" else 0.45
            lights = [(lx, ly, max(300, W // 3), light_col, glow_str)]
            img = R.add_lights(img, lights)
            img = Image.composite(img, Image.new("RGBA", img.size, (0, 0, 0, 255)), R.vignette(W, H, vig_str))
            big = _scaled(img, s)
            if big.size != (cw, ch):
                big = big.resize((cw, ch), Image.NEAREST)
            screen_torches = [(tx * cw / W, ty * ch / H) for tx, ty in torches]
            self._bg_cache[key] = (big, screen_torches)
        big, screen_torches = self._bg_cache[key]
        self._bg_torches = screen_torches
        return big.copy()

    def _themes_content(self, box_w, box_h):
        """Interactive pixel-art gallery of all biome themes + animation toggle."""
        q = self._search_text
        ck = ("themes", self.app_theme, self.theme_anim_on, q, int(box_w // max(1, self.ui)), int(box_h // max(1, self.ui)))
        if ck not in self._content_cache:
            f = self.a.font
            themes = [(k, lbl) for k, lbl in self._theme_list
                      if (not q or q in lbl.lower() or q in k.lower())]
            # Choose grid columns to best fill box_w x box_h
            card_w, card_h, gap = 114, 72, 7
            header_h = 22
            n = max(1, len(themes))
            best = None
            for cols in range(2, min(8, n) + 1):
                rows = (n + cols - 1) // cols
                gw = cols * (card_w + gap) - gap + 14
                gh = header_h + rows * (card_h + gap) - gap + 14
                k = min(box_w / gw, box_h / gh)
                if best is None or k > best[0] + 1e-9:
                    best = (k, cols, gw, gh)
            cols, W, H = best[1], best[2], best[3]
            img = Image.new("RGBA", (W, H))
            d = ImageDraw.Draw(img)
            rects = {}
            # Top bar inside themes panel: hint + Animations ON/OFF toggle button
            cur_label = next((lb for k, lb in self._theme_list if k == self.app_theme), self.app_theme)
            f.draw(img, (7, 5), f"Active: {cur_label}  -  click any biome to switch", R.PALE)
            anim_txt = "Animations: ON" if self.theme_anim_on else "Animations: OFF"
            aw = f.width(anim_txt) + 12
            ax = W - 7 - aw
            aframe = R.nine_slice(self.a.frame_hi if self.theme_anim_on else self.a.frame, aw, 15)
            img.alpha_composite(aframe, (ax, 2))
            f.draw(img, (ax + 6, 5), anim_txt, R.GREEN if self.theme_anim_on else R.DIM)
            rects[("theme_anim_toggle",)] = (ax, 2, aw, 15)

            for i, (tkey, label) in enumerate(themes):
                cx = 7 + (i % cols) * (card_w + gap)
                cy = header_h + 7 + (i // cols) * (card_h + gap)
                active = tkey == self.app_theme
                th = R.make_theme(self.a, tkey)
                frame = R.nine_slice(th.frame_hi if active else th.frame, card_w, card_h)
                img.alpha_composite(frame, (cx, cy))
                thumb = PX.theme_thumbnail(self.a, tkey, w=card_w - 8, h=44)
                img.alpha_composite(thumb, (cx + 4, cy + 4))
                # Animation color swatches in bottom-right of thumbnail
                _kind, acols, _adesc = PX.theme_animation(tkey)
                for si, hx in enumerate(acols[:4]):
                    sx = cx + card_w - 6 - (4 - si) * 5
                    sy = cy + 42
                    d.rectangle((sx, sy, sx + 3, sy + 3), fill=R.hex_rgb(hx) + (255,))
                if active:
                    bw = f.width("ACTIVE") + 6
                    badge = Image.new("RGBA", (bw, 10), (14, 12, 18, 220))
                    f.draw(badge, (3, 1), "ACTIVE", R.GREEN)
                    img.alpha_composite(badge, (cx + 6, cy + 6))
                f.draw(img, (cx + 5, cy + 51), f.fit(label, card_w - 10), th.gold if active else th.pale)
                f.draw(img, (cx + 5, cy + 60), f.fit(_kind.capitalize(), card_w - 10), th.dim)
                rects[("theme", tkey)] = (cx, cy, card_w, card_h)
            self._content_cache[ck] = (img, rects)
        return self._content_cache[ck]

    def _grid_cell(self, item, ok, dimmed=False):
        bg = self.cat.bg(item) if ok else self.cat.bg_dim(item)
        icon = self.cat.icon(item) if ok else self.cat.ghost_icon(item)
        cell = Image.new("RGBA", (CELL, CELL))
        if bg is not None:
            cell.alpha_composite(bg, (0, 0))
        if icon is not None:
            cell.alpha_composite(icon, ((CELL - icon.width) // 2, (CELL - icon.height) // 2))
        if dimmed:
            cell.putalpha(cell.getchannel("A").point(lambda v: v * 28 // 100))
        return cell

    # ------------------------------------------------------------ section content
    def _pillars_content(self):
        """All six pillars on a transparent image (game pixels) plus piece rects."""
        ck = ("pillars", self._search_text, self._missing_only)
        if ck not in self._content_cache:
            w = R.PILLARS_W + 20
            h = (max(len(p[2]) for p in PILLARS) + 1) * R.PIECE + R.LABEL_H + 8
            img = Image.new("RGBA", (w, h))
            boxes = R.draw_pillars(img, self.a, self.art, self.flags, 10, h - 2, theme=self._wizard_theme)
            if self._search_text or self._missing_only:
                dim_overlay = Image.new("RGBA", (R.PIECE, R.PIECE), (10, 6, 16, 175))
                for (pi, i), (bx, by, _bw, _bh) in boxes.items():
                    if not self._matches_pillar(pi, i):
                        img.alpha_composite(dim_overlay, (bx, by))
            self._content_cache[ck] = (img, {("pillar",) + k: v for k, v in boxes.items()})
        return self._content_cache[ck]

    def _stats_content(self, box_w, box_h):
        import stats_view
        max_w = stats_view.best_layout(box_w, box_h)
        key = ("stats", max_w, self._bones_scroll)
        if key not in self._content_cache:
            self._content_cache[key] = stats_view.render_with_rects(
                self.a, self.cat, self.statsdata, max_w, theme=self._wizard_theme,
                bones_scroll=self._bones_scroll,
            )
        return self._content_cache[key]

    def _grid_content(self, tab, per_row):
        filtering = bool(self._search_text or self._missing_only)
        key = (tab, per_row, self._search_text, self._missing_only)
        if key not in self._content_cache:
            f = self.a.font
            items = self._tab_items(tab)
            groups = _groups(items)
            headers = len(groups) > 1
            w, h = _grid_size(groups, per_row)
            img = Image.new("RGBA", (w, h))
            rects = {}
            x0, y = 7, 7
            used = per_row * (CELL + GAP) - GAP
            for name, idxs in groups:
                if headers:
                    got = sum(1 for n in idxs if self.progress.unlocked(items[n]))
                    f.draw(img, (x0, y), f.fit(name, used - 30), GROUP_COLORS.get(name, R.PALE))
                    v = f"{got}/{len(idxs)}"
                    f.draw(img, (x0 + used - f.width(v), y), v, R.GREEN if got == len(idxs) else R.DIM)
                    y += 11
                for k, n in enumerate(idxs):
                    cx = x0 + (k % per_row) * (CELL + GAP)
                    cy = y + (k // per_row) * (CELL + GAP)
                    it = items[n]
                    dimmed = filtering and not self._matches_item(it)
                    img.alpha_composite(self._grid_cell(it, self.progress.unlocked(it), dimmed=dimmed), (cx, cy))
                    rects[(tab, n)] = (cx, cy, CELL, CELL)
                rows = (len(idxs) + per_row - 1) // per_row
                y += rows * (CELL + GAP) + (4 if headers else 0)
            self._content_cache[key] = (img, rects)
        return self._content_cache[key]

    def _fit_grid(self, tab, bw, bh):
        """Icons-per-row that lets the whole grid be drawn biggest inside bw x bh."""
        items = self._tab_items(tab)
        groups = _groups(items)
        n = len(items)
        best = None
        for per_row in range(3, max(4, n) + 1):
            w, h = _grid_size(groups, per_row)
            k = min(bw / w, bh / h)
            if best is None or k > best[0] + 1e-9:
                best = (k, per_row)
            if w > bw * 4:   # far too wide already
                break
        return best[1], best[0]

    # ------------------------------------------------------------ drawing
    def draw_static(self):
        u = self.ui
        f = self.a.font
        boxes = self.section_boxes()
        mx, my, mw, mh = boxes[self.tab]
        tree_box = boxes["pillars"] if self.tab == "pillars" else (mx, my, mw, mh)
        tree_ground = None
        if self.tab == "pillars" and self.app_theme == "giant_tree":
            tree_ground = self._pillar_ground(boxes["pillars"])
        img = self._background((mx + mw // 2, my + mh * 2 // 3), tree_box=tree_box,
                               tree_ground=tree_ground)
        self.sections = {}
        self.boxes = {}
        self._section_boxes = {}
        self._bones_scroll_info = None
        self._bones_under_patch = None
        title_h = 13 * u
        for name, (x, y, w, h) in boxes.items():
            focused = name == self.tab
            frame = R.nine_slice(self.a.frame_hi if focused else self.a.frame,
                                 max(10, w // u), max(10, h // u))
            # see-through panels so the cavern shows: the pillars stand right in the cave,
            # the icon grids get a light tint for readability
            inner = 0 if name == "pillars" else (110 if name == "themes" else 165)
            frame.putalpha(frame.getchannel("A").point(lambda a, i=inner: i if 0 < a < 250 else a))
            img.alpha_composite(_scaled(frame, u), (x, y))
            got, tot = self.tab_count(name)
            label = dict(TABS)[name]
            strip = Image.new("RGBA", (max(10, w // u - 8), 12))
            f.draw(strip, (2, 1), label, R.GOLD if focused else R.PALE)
            if name == "stats":
                v = f"{got} wins / {tot} runs"
            elif name == "themes":
                v = f"{tot} biomes"
            else:
                v = f"{got}/{tot}"
            f.draw(strip, (strip.width - f.width(v) - 2, 1), v,
                   R.GREEN if got == tot and tot and name not in ("stats", "themes") else R.PALE)
            hint = "click to expand"
            hx = (strip.width - f.width(hint)) // 2
            if not focused and hx > f.width(label) + 10 and hx + f.width(hint) + 10 < strip.width - f.width(v):
                f.draw(strip, (hx, 1), hint, R.DIM)
            img.alpha_composite(_scaled(strip, u), (x + 4 * u, y + 3 * u))
            # content area inside the frame
            ix, iy = x + 5 * u, y + title_h + 3 * u
            iw, ih = w - 10 * u, h - title_h - 8 * u
            if name == "pillars":
                ix, iy, iw, ih = self._pillar_area((x, y, w, h), focused)
            if name == "pillars" and focused:
                # the big title over the pillars, as on the original pillar view
                t = Image.new("RGBA", (max(10, w // u), 34))
                R.draw_title(t, self.a, t.width // 2, 2, self.unlocked, theme=self._wizard_theme)
                tb = _scaled(t, u)
                img.alpha_composite(tb, (x, y + title_h))
            if iw < 10 or ih < 10:
                continue
            if name == "pillars":
                content, rects = self._pillars_content()
                k = min(iw / content.width, ih / content.height)
            elif name == "stats":
                content, rects = self._stats_content(iw, ih)
                k = min(iw / content.width, ih / content.height)
            elif name == "themes":
                content, rects = self._themes_content(iw, ih)
                k = min(iw / content.width, ih / content.height)
            else:
                per_row, k = self._fit_grid(name, iw, ih)
                content, rects = self._grid_content(name, per_row)
            k = _nice_scale(k)
            pic = _scaled(content, k)
            ox = ix + (iw - pic.width) // 2
            oy = iy + (ih - pic.height) // 2 if name != "pillars" else iy + ih - pic.height
            bones_info = None
            if name == "stats" and focused:
                area_entry = next(((rk, rv) for rk, rv in rects.items() if rk[0] == "stats_bones_area"), None)
                bar_entry = next(((rk, rv) for rk, rv in rects.items() if rk[0] == "stats_bones_bar"), None)
                if area_entry is not None:
                    (ak, (arx, ary, arw, arh)) = area_entry
                    cx0 = int(round(ox + arx * k))
                    cy0 = int(round(oy + ary * k))
                    cw0 = max(1, int(round(arw * k)))
                    ch0 = max(1, int(round(arh * k)))
                    # Save the exact backdrop patch underneath Ghost Wands for instant flicker-free redraws
                    self._bones_under_patch = img.crop((cx0, cy0, cx0 + cw0, cy0 + ch0)).copy()
                    bar_rect = None
                    thumb_y = thumb_h = 0.0
                    if bar_entry is not None:
                        (bk, (brx, bry, brw, brh)) = bar_entry
                        bar_rect = (ox + brx * k, oy + bry * k, brw * k, brh * k)
                        thumb_y = bk[2] * k
                        thumb_h = bk[3] * k
                    bones_info = {
                        "area": (ox + arx * k, oy + ary * k, arw * k, arh * k),
                        "bar": bar_rect,
                        "max_scroll": ak[1],
                        "thumb_y": thumb_y,
                        "thumb_h": thumb_h,
                        "card_size": (ak[2], ak[3]),
                        "scale": k,
                        "origin": (cx0, cy0),
                        "patch_size": (cw0, ch0),
                    }
                    self._bones_scroll_info = bones_info
            img.alpha_composite(pic, (int(ox), int(oy)))
            self.sections[name] = (x, y, w, h)
            sec_list = []
            for key, (rx, ry, rw, rh) in rects.items():
                if key[0] in ("stats_bones_area", "stats_bones_bar"):
                    continue
                rect = (ox + rx * k, oy + ry * k, rw * k, rh * k)
                self.boxes[key] = rect
                sec_list.append((key, rect))
            self._section_boxes[name] = sec_list
        if not self.ctx.flags_dir() and self.tab != "themes":
            cx, cy = mx + mw // 2, my + mh // 2
            msg = Image.new("RGBA", (260, 34))
            R.draw_text_center(self.a.font_big, msg, 130, 0, "Save not found", R.RED)
            R.draw_text_center(f, msg, 130, 18, "Use 'Save folder' to pick your save00", R.PALE)
            big = _scaled(msg, u)
            img.alpha_composite(big, (cx - big.width // 2, cy - big.height // 2))
        self._draw_tabs(img)
        self._last_bg_rgb = img.convert("RGB")
        self._show(self.bg_item, self._last_bg_rgb)   # opaque: fast for Tk
        self._restart_animator()

    def _draw_tabs(self, img):
        """Tab strip, drawn at the text scale in the top-left corner."""
        f = self.a.font
        self.tabs = {}
        avail = (self.cw - self.panel_phys) // self.ui - 10
        strip = Image.new("RGBA", (max(10, avail), BTN_H + 4))
        x = 0
        for key, label in TABS:
            if key not in ("pillars", "themes") and self.cat is None:
                continue
            got, tot = self.tab_count(key)
            text = label if key in ("stats", "themes") else f"{label} {got}/{tot}"
            w = f.width(text) + 14
            active = key == self.tab
            frame = R.nine_slice(self.a.frame_hi if active else self.a.frame, w, BTN_H + 2)
            strip.alpha_composite(frame, (x, 0))
            col = R.GOLD if active else (R.GREEN if got == tot and tot and key not in ("stats", "themes") else R.PALE)
            f.draw(strip, (x + 7, 4), text, col)
            self.tabs[key] = (x, 0, w, BTN_H + 2)
            x += w + 4
        hint = "Ctrl+F filter  |  1-6 tabs  |  W wiki"
        if x + f.width(hint) + 12 < strip.width:
            f.draw(strip, (x + 8, 4), hint, R.DIM)
        # drawn straight into the background image (no see-through layer of its own)
        img.alpha_composite(_scaled(strip, self.ui), self.tabs_origin)

    def panel_rect(self):
        """Panel position in screen pixels, and its size in text-scale units."""
        x = self.cw - (self.panel_w + 8) * self.ui
        y = self.tabs_origin[1]
        return x, y, self.panel_w, max(200, (self.ch - 8 - y) // self.ui)

    def _focus_key(self):
        if self.selected:          # a clicked (pinned) entry keeps the details until another click
            return self.selected
        if self.hover and self.hover[0] == "piece":
            k = self.hover[1]
            if k[0] in ("stats_death_map", "stats_month", "stats_bones_up", "stats_bones_down"):
                return None
            return k
        if self.hover and self.hover[0] == "row" and self.hover[1] < len(self.missing):
            mk = self.missing[self.hover[1]]
            return None if mk[0] == "stats" else mk
        return self.selected

    def _wiki_url_for(self, key):
        if not key:
            return None
        if key[0] == "pillar":
            flag = PILLARS[key[1]][2][key[2]][0]
            url, _conf = wiki_source(flag)
            return url
        if key[0] in ("perks", "spells", "enemies"):
            return self.cat.wiki_url(self.item_of(key))
        if key[0] == "stats_perk" and self.cat is not None:
            it = self.cat.perk_by_id(key[1])
            return self.cat.wiki_url(it) if it else None
        return None

    def open_focused_wiki(self):
        url = self._wiki_url_for(self._focus_key())
        if url:
            webbrowser.open(url)
            self._flash_tip("Opened Noita Wiki")

    def draw_panel(self):
        px, py, pw, ph = self.panel_rect()
        f = self.a.font
        img = R.panel(self.a, pw, ph, theme=self._wizard_theme)
        self._panel_img = img.copy()          # clean background, used under the details layer
        d = ImageDraw.Draw(img)
        self.buttons, self.rows = {}, []

        labels = [("save", "Save"), ("refresh", "Refresh"), ("filter", "Filter"), ("poster", "Poster")]
        bx = 8
        for key, text in labels:
            bw = f.width(text) + 10
            hot = self.hover == ("btn", key) or (key == "filter" and (self._search_visible or self._search_text or self._missing_only))
            frame = R.nine_slice(self.a.frame_hi if hot else self.a.frame, bw, BTN_H)
            img.alpha_composite(frame, (bx, 8))
            f.draw(img, (bx + 5, 11), text, R.GOLD if hot else R.PALE)
            self.buttons[key] = (bx, 8, bw, BTN_H)
            bx += bw + 3
        y = 8 + BTN_H + 4
        save = self.ctx.save_dir() or "(none)"
        f.draw(img, (10, y), f.fit(save, pw - 20), R.DIM)
        y += 12
        if self.message:
            for ln in f.wrap(self.message, pw - 20)[:2]:
                f.draw(img, (10, y), ln, R.GREEN)
                y += 10
        y += 2
        d.line((8, y, pw - 8, y), fill=(148, 128, 100, 160))
        y += 6

        # details area: as tall as possible while leaving room for a few "missing" rows
        list_need = 40 + max(3, min(len(self.missing), 8)) * ROW_H
        info_h = max(230, min(460, ph - y - list_need))
        self._info_box = (10, y, pw - 20, info_h)
        y += info_h
        d.line((8, y, pw - 8, y), fill=(148, 128, 100, 160))
        y += 6

        title_txt = f"{MISSING_TITLE[self.tab]} ({len(self.missing)})"
        if self._search_text or self._missing_only:
            title_txt += " [filtered]"
        f.draw(img, (10, y), f.fit(title_txt, pw - 70), R.GOLD)
        visible = max(1, (ph - y - 22) // ROW_H)
        self._visible_rows = visible
        self.scroll = max(0, min(self.scroll, len(self.missing) - visible))
        if len(self.missing) > visible:
            hint = "scroll for more"
            f.draw(img, (pw - 10 - f.width(hint), y), hint, R.DIM)
        y += 14
        self._list_rect = (0, y - 2, pw, ph - y)
        if not self.missing:
            empty_msg = "No matching entries." if (self._search_text or self._missing_only) else "Nothing left - all complete!"
            f.draw(img, (10, y), empty_msg, R.DIM if (self._search_text or self._missing_only) else R.GREEN)
        for n in range(self.scroll, min(len(self.missing), self.scroll + visible)):
            mk = self.missing[n]
            if mk[0] == "pillar":
                _pname, color, pieces = PILLARS[mk[1]]
                name, col = pieces[mk[2]][2], R.hex_rgb(color)
            elif mk[0] == "stats":
                name, col = mk[1], (150, 110, 210)
            elif mk[0] == "theme":
                tkey = mk[1]
                name = next((lb for k, lb in self._theme_list if k == tkey), tkey)
                col = R.make_theme(self.a, tkey).gold
            else:
                it = self.item_of(mk)
                name, col = it.name, GROUP_COLORS.get(it.group, R.PALE)
            hot = (self.selected == mk) or (mk[0] == "theme" and mk[1] == self.app_theme)
            if hot:
                d.rectangle((6, y - 1, pw - 7, y + ROW_H - 2), fill=(60, 50, 36, 255))
            d.rectangle((10, y + 2, 13, y + 5), fill=col + (255,))
            f.draw(img, (18, y), f.fit(name, pw - 30), R.GOLD if hot else R.PALE)
            self.rows.append((n, (6, y - 1, pw - 12, ROW_H)))
            y += ROW_H
        self.panel_origin = (px, py)
        self._show(self.panel_item, _flat(img), px, py, scale=self.ui)
        self._info_shown = None
        self.draw_info()
        self._update_highlight()

    def draw_info(self):
        """Details for the hovered/selected entry, in its own cached layer."""
        key = self._focus_key()
        ck = (key, self.tab, self.ui, self._info_version)
        if ck == self._info_shown:
            return
        photo = self._info_cache.get(ck)
        if photo is None:
            _x, _y, w, h = self._info_box
            img = Image.new("RGBA", (w, h))
            self._last_map_rect = None
            runs = []
            fonts = (self.a.font, self.a.font_big)
            self.a.font, self.a.font_big = (_RecFont(fonts[0], runs, img, 10), _RecFont(fonts[1], runs, img, 15))
            try:
                if key and key[0] == "pillar":
                    self._draw_piece_info(img, key[1:], 0, 0, w)
                elif key and key[0] == "stats_wand":
                    self._draw_wand_info(img, key[1], key[2], 0, 0, w, h)
                elif key and key[0] == "stats_perk":
                    self._draw_run_perk_info(img, key[1], 0, 0, w, h)
                elif key and key[0] == "theme":
                    self._draw_theme_info(img, key[1], 0, 0, w)
                elif key and key[0] == "theme_anim_toggle":
                    self._draw_theme_info(img, self.app_theme, 0, 0, w)
                elif key:
                    self._draw_item_info(img, key, 0, 0, w, h)
                elif self.tab == "pillars":
                    self._draw_chronicle(img, 0, 0, w, h)
                elif self.tab == "stats":
                    self._draw_stats_summary(img, 0, 0, w, h)
                elif self.tab == "themes":
                    self._draw_theme_info(img, self.app_theme, 0, 0, w)
                else:
                    self._draw_tab_summary(img, 0, 0, w)
            finally:
                self.a.font, self.a.font_big = fonts
            bbox = img.getbbox()
            if bbox:
                img = img.crop((0, 0, w, min(h, bbox[3] + 2)))   # keep only the used height
            # Tk is very slow with see-through pixels, so flatten onto the panel's own background
            x0, y0 = self._info_box[0], self._info_box[1]
            under = self._panel_img.crop((x0, y0, x0 + img.width, y0 + img.height))
            under.alpha_composite(img)
            flat = _flat(under)
            photo = ImageTk.PhotoImage(_scaled(flat, self.ui) if self.ui != 1 else flat)
            while len(self._info_cache) >= 64:                   # small LRU: drop the oldest
                self._info_cache.pop(next(iter(self._info_cache)))
            self._info_cache[ck] = photo
            self._map_rects[ck] = self._last_map_rect
            runs.sort(key=lambda r: (r[1], r[0]))
            self._info_text[ck] = (flat, runs)
            if len(self._info_text) > 80:
                self._info_text.pop(next(iter(self._info_text)))
        else:
            self._info_cache[ck] = self._info_cache.pop(ck)       # mark as recently used
        x, y, _w, _h = self._info_box
        u = self.ui
        self.canvas.itemconfigure(self.info_item, image=photo)
        self.canvas.coords(self.info_item, self.panel_origin[0] + x * u, self.panel_origin[1] + y * u)
        if self._info_shown != ck:
            self._sel = None            # a different entry: drop any text selection
        self._info_shown = ck

    def _draw_theme_info(self, img, theme_key, x, y, w):
        """Details & preview for a biome theme in the side panel."""
        f = self.a.font
        label = next((lb for k, lb in self._theme_list if k == theme_key), theme_key)
        th = R.make_theme(self.a, theme_key)
        kind, acols, desc = PX.theme_animation(theme_key)
        active = theme_key == self.app_theme
        pw = min(w, 220)
        ph = 96
        thumb = PX.theme_thumbnail(self.a, theme_key, w=pw - 8, h=ph - 8)
        frame = R.nine_slice(th.frame_hi if active else th.frame, pw, ph)
        img.alpha_composite(frame, (x, y))
        img.alpha_composite(thumb, (x + 4, y + 4))
        y += ph + 8
        f.draw(img, (x, y), f.fit(label, w), th.gold)
        y += 12
        f.draw(img, (x, y), "Active application theme" if active else "Click card to apply theme",
               R.GREEN if active else R.DIM)
        y += 14
        f.draw(img, (x, y), "Biome animation:", R.GOLD)
        y += 11
        for ln in f.wrap(desc, w)[:3]:
            f.draw(img, (x, y), ln, R.PALE)
            y += 10
        y += 4
        f.draw(img, (x, y), f"Effect style: {kind.capitalize()}", R.DIM)
        y += 12
        f.draw(img, (x, y), "Palette:", R.GOLD)
        d = ImageDraw.Draw(img)
        sx = x + f.width("Palette:") + 6
        for rgb in (th.gold, th.pale, th.dim):
            d.rectangle((sx, y + 1, sx + 9, y + 8), fill=rgb + (255,), outline=(40, 36, 44, 255))
            sx += 12
        for hx in acols[:4]:
            d.rectangle((sx, y + 1, sx + 9, y + 8), fill=R.hex_rgb(hx) + (255,), outline=(40, 36, 44, 255))
            sx += 12
        y += 16
        f.draw(img, (x, y), f"Live animations: {'ON' if self.theme_anim_on else 'OFF'}",
               R.GREEN if self.theme_anim_on else R.DIM)

    def _draw_wand_info(self, img, source, idx, x, y, w, h):
        """Detailed wand breakdown when hovering/clicking a wand on the Stats tab."""
        f = self.a.font
        sd = self.statsdata
        if not sd:
            return
        wlist = sd.current["wands"] if (source == "current" and sd.current) else sd.bones
        if idx >= len(wlist):
            return
        wand = wlist[idx]
        path, name, spells = wand[0], wand[1], wand[2]
        stats = wand[3] if len(wand) > 3 else {}
        import stats_view
        spr = stats_view._wand_sprite(self.cat, path)
        if spr is not None:
            big = spr.resize((spr.width * 2, spr.height * 2), Image.NEAREST)
            img.alpha_composite(big, (x, y))
            tx = x + big.width + 8
        else:
            tx = x
        f.draw(img, (tx, y), f.fit(name, w - (tx - x)), R.GOLD)
        f.draw(img, (tx, y + 11), "Current run wand" if source == "current" else "Ghost Wand", R.DIM)
        y += max(26, (spr.height * 2 + 6) if spr else 26)
        for ln in X.format_wand_stats(stats):
            lbl, _, val = ln.partition(":")
            end = f.draw(img, (x, y), lbl + ":", R.GOLD)
            f.draw(img, (end, y), val, R.PALE)
            y += 10
        always = stats.get("always_cast", [])
        if always and y < h - 22:
            y += 4
            f.draw(img, (x, y), f"Always cast ({len(always)}):", R.GOLD)
            y += 11
            names = [self.cat.spell_by_id(sid).name if self.cat.spell_by_id(sid) else sid for sid in always]
            for ln in f.wrap(", ".join(names), w)[:3]:
                f.draw(img, (x, y), ln, R.GREEN)
                y += 10
        if y < h - 22:
            y += 4
            f.draw(img, (x, y), f"Spells ({len(spells)}):", R.GOLD)
            y += 11
            if not spells:
                f.draw(img, (x, y), "(empty)", R.DIM)
            else:
                names = [self.cat.spell_by_id(sid).name if self.cat.spell_by_id(sid) else sid for sid in spells]
                max_ln = max(1, (h - y - 4) // 10)
                for ln in f.wrap(", ".join(names), w)[:max_ln]:
                    f.draw(img, (x, y), ln, R.PALE)
                    y += 10

    def _draw_run_perk_info(self, img, pid, x, y, w, h):
        """Show details for a perk hovered/clicked inside the Current Run card."""
        for idx, it in enumerate(self.cat.perks):
            if it.key == pid:
                self._draw_item_info(img, ("perks", idx), x, y, w, h)
                cnt = (self.statsdata.current or {}).get("perk_counts", {}).get(pid, 1) if self.statsdata else 1
                if cnt > 1:
                    self.a.font.draw(img, (x + w - 42, y + 2), f"x{cnt} run", R.GOLD)
                return

    def _draw_piece_info(self, img, piece, x, y, w):
        pi, i = piece
        pname, color, pieces = PILLARS[pi]
        flag, _label, name, how = pieces[i]
        ok = flag in self.flags
        f = self.a.font
        img.alpha_composite(self.art.lit[flag] if ok else self.art.ghost[flag], (x, y))
        tx = x + R.PIECE + 8
        ty = y + 2
        for ln in f.wrap(name, w - R.PIECE - 8)[:3]:
            f.draw(img, (tx, ty), ln, R.GOLD)
            ty += 10
        f.draw(img, (tx, ty + 2), "Unlocked" if ok else "Locked", R.GREEN if ok else R.RED)
        ty += 14
        f.draw(img, (tx, ty), f"{pname}", R.hex_rgb(color))
        f.draw(img, (tx, ty + 10), f"piece {i + 1} of {len(pieces)} (from bottom)", R.DIM)
        y += R.PIECE + 12
        f.draw(img, (x, y), "How it's earned:" if ok else "How to get it:", R.GOLD)
        y += 12
        for ln in f.wrap(how, w)[:16]:
            f.draw(img, (x, y), ln, R.PALE)
            y += 10
        y += 6
        from urllib.parse import unquote
        url, conf = wiki_source(flag)
        if url:
            page = unquote(url.rsplit("/", 1)[-1]).replace("_", " ")
            note = f"Wiki (W): {page}" + (" (details partly unclear)" if conf != "high" else "")
            for ln in f.wrap(note, w)[:2]:
                f.draw(img, (x, y), ln, R.DIM)
                y += 10
        f.draw(img, (x, y), f"save flag: {flag}", R.DIM)

    LABEL_COLORS = {
        "Where to find": R.GOLD, "HP": R.GOLD, "Found in": R.GOLD, "Damage taken": R.GOLD, "Weak to": (140, 210, 120),
        "Resists": (226, 160, 90), "Immune to": (214, 110, 96), "Healed by": (214, 110, 96),
        "Only hurt by": (140, 210, 120), "Badly hurt by touching": (140, 210, 120),
    }

    def _draw_item_info(self, img, key, x, y, w, h=250):
        it = self.item_of(key)
        ok = self.progress.unlocked(it)
        status, how, foot = self.progress.describe(it)
        f = self.a.font
        cell = self._grid_cell(it, ok)
        img.alpha_composite(cell.resize((CELL * 2, CELL * 2), Image.NEAREST), (x, y))
        tx, ty = x + CELL * 2 + 8, y + 2
        for ln in f.wrap(it.name, w - CELL * 2 - 8)[:2]:
            f.draw(img, (tx, ty), ln, R.GOLD)
            ty += 10
        f.draw(img, (tx, ty + 2), status, R.GREEN if ok else R.RED)
        f.draw(img, (tx, ty + 14), it.group, GROUP_COLORS.get(it.group, R.PALE))
        y = max(y + CELL * 2, ty + 24) + 8
        from progress_data import DAMAGE_TABLE_MARK
        lines = []      # (text, label colour for a leading "Label:" or None); damage rows are tuples
        for para in how.split("\n"):
            if not para:
                lines.append(("", None))
                continue
            if para == DAMAGE_TABLE_MARK:
                table = self.progress.damage_table(it)
                if table:
                    lines.append(("Damage taken:", "Damage taken"))
                    lines += [("__dmg__", (dtype, v)) for dtype, v in table]
                else:
                    lines.append(("Damage taken: normal (x1) from every type.", "Damage taken"))
                continue
            label = next((lb for lb in self.LABEL_COLORS if para.startswith(lb + ":")), None)
            for i, ln in enumerate(f.wrap(para, w)):
                lines.append((ln, label if i == 0 else None))
        # spawn heatmap at the bottom of the details area (spells and creatures)
        heat = self.cat.heat_map(it) if it.kind in ("spell", "enemy") else None
        map_block = 0
        if heat is not None:
            k = max(1, min(3, w // heat.width))
            # shrink the map if it would leave too little room for the text
            while k > 1 and h - (y + 16) - (heat.height * k + 30) < 80:
                k -= 1
            map_block = heat.height * k + 30
        max_lines = max(3, (h - (y + 16) - map_block) // 10)
        if len(lines) > max_lines:
            lines = lines[:max_lines - 1] + [("...", None)]
        self._last_map_rect = None
        if heat is not None:
            self._last_map_rect = self._draw_heatmap(img, heat, k, x, h - map_block + 4, w) + (k, it)
        for ln, label in lines:
            if ln == "__dmg__":
                self._draw_damage_row(img, x, y, w, *label)
            elif label and ln.startswith(label + ":"):
                end = f.draw(img, (x, y), label + ":", self.LABEL_COLORS[label])
                f.draw(img, (end, y), ln[len(label) + 1:], R.PALE)
            else:
                f.draw(img, (x, y), ln, R.PALE)
            y += 10
        y += 4
        f.draw(img, (x, y), f.fit(foot + "  (W: wiki)", w), R.DIM)

    def _draw_damage_row(self, img, x, y, w, dtype, v):
        """One line of the damage list: game icon, damage type, multiplier and what it means."""
        f = self.a.font
        icon = self.cat.damage_icon(dtype)
        if icon is not None:
            if icon.width > 9 or icon.height > 9:
                icon = icon.resize((9, 9), Image.LANCZOS)
            img.alpha_composite(icon, (x + 4 + (9 - icon.width) // 2, y + 1 + (9 - icon.height) // 2))
        f.draw(img, (x + 17, y), dtype.capitalize(), R.PALE)
        if dtype == "healing":
            text, col = ("can't be healed", (214, 110, 96)) if v == 0 else (f"x{v:g}", R.PALE)
        elif v < 0:
            text, col = f"heals (x{v:g})", (214, 110, 96)
        elif v == 0:
            text, col = "immune", (214, 110, 96)
        elif v < 1:
            text, col = f"x{v:g}  resists", (226, 160, 90)
        else:
            text, col = f"x{v:g}  weak", (140, 210, 120)
        f.draw(img, (x + w - f.width(text) - 2, y), text, col)

    def _draw_heatmap(self, img, heat, k, x, y, w):
        """World map with a title and a green-to-red legend. Returns the map's (x, y, w, h)."""
        from progress_data import heat_color
        f = self.a.font
        f.draw(img, (x, y), "Spawn map: click an icon, then hover", R.GOLD)
        y += 11
        mw, mh = heat.width * k, heat.height * k
        mx = x + (w - mw) // 2
        d = ImageDraw.Draw(img)
        d.rectangle((mx - 1, y - 1, mx + mw, y + mh), outline=(148, 128, 100, 255))
        img.paste(heat.resize((mw, mh), Image.NEAREST).convert("RGBA"), (mx, y))
        rect = (mx, y, mw, mh)
        y += mh + 4
        bar_w = 60
        f.draw(img, (x, y), "less", R.DIM)
        bx = x + f.width("less") + 4
        for i in range(bar_w):
            d.line((bx + i, y + 3, bx + i, y + 7), fill=heat_color(i / (bar_w - 1)) + (255,))
        f.draw(img, (bx + bar_w + 4, y), "most likely", R.DIM)
        return rect

    def _draw_tab_summary(self, img, x, y, w):
        f = self.a.font
        f.draw(img, (x, y), dict(TABS)[self.tab], R.GOLD)
        hint = "hover an icon for details"
        f.draw(img, (x + w - f.width(hint), y), hint, R.DIM)
        y += 14
        items = self._tab_items(self.tab)
        got, tot = self.progress.counts(items)
        pct = round(100 * got / tot) if tot else 0
        f.draw(img, (x, y), f"{got} / {tot} ({pct}%)", R.GREEN if got == tot else R.PALE)
        y += 14
        groups = {}
        for it in items:
            g = groups.setdefault(it.group, [0, 0])
            g[1] += 1
            g[0] += self.progress.unlocked(it)
        if len(groups) > 1:
            for name, (g, t) in groups.items():
                f.draw(img, (x, y), name, GROUP_COLORS.get(name, R.PALE))
                v = f"{g}/{t}"
                f.draw(img, (x + w - f.width(v), y), v, R.GREEN if g == t else R.PALE)
                y += 11
        if self.tab == "enemies":
            top = sorted(((self.progress.kills.get(it.key, 0), it.name) for it in items), reverse=True)[:8]
            y += 6
            f.draw(img, (x, y), "Most killed", R.GOLD)
            y += 12
            for n, name in top:
                f.draw(img, (x, y), f.fit(name, w - 60), R.PALE)
                v = f"{n:,}"
                f.draw(img, (x + w - f.width(v), y), v, R.DIM)
                y += 11

    def _draw_stats_summary(self, img, x, y, w, h):
        f = self.a.font
        f.draw(img, (x, y), "Your runs", R.GOLD)
        hint = "hover map/bars/wands"
        f.draw(img, (x + w - f.width(hint), y), hint, R.DIM)
        y += 14
        sd = getattr(self, "statsdata", None)
        if not sd:
            return
        for label, value in sd.lines(self.cat)[: (h - 20) // 11]:
            f.draw(img, (x, y), f.fit(label, w - f.width(value) - 8), R.DIM)
            f.draw(img, (x + w - f.width(value), y), value, R.PALE)
            y += 11

    def _draw_chronicle(self, img, x, y, w, h):
        f = self.a.font
        f.draw(img, (x, y), "Chronicle", R.GOLD)
        hint = "hover a piece for details"
        f.draw(img, (x + w - f.width(hint), y), hint, R.DIM)
        y += 14
        rows = save_stats.stat_lines(self.stats, self.unlocked, R.TOTAL)
        for label, value in rows[: (h - 20) // 11]:
            f.draw(img, (x, y), label, R.DIM)
            value = f.fit(value, w - f.width(label) - 8)
            f.draw(img, (x + w - f.width(value), y), value, R.PALE)
            y += 11

    def _box_rect(self, key):
        x, y, w, h = self.boxes[key]
        pad = max(1, self.ui)
        return (x - pad, y - pad, x + w + pad, y + h + pad)

    def _update_highlight(self):
        rect = None
        u = self.ui
        hk = None
        if self.hover and self.hover[0] == "piece":
            hk = self.hover[1]
        elif self.hover and self.hover[0] == "row" and self.hover[1] < len(self.missing):
            hk = self.missing[self.hover[1]]
        # pinned item: its own steady outline that never jumps around
        if self.selected and self.selected in self.boxes:
            self.canvas.coords(self.sel_hl, *self._box_rect(self.selected))
            self.canvas.itemconfigure(self.sel_hl, outline="#8cd278")
            self.canvas.tag_raise(self.sel_hl)
        else:
            self.canvas.itemconfigure(self.sel_hl, outline="")
        if self.hover and self.hover[0] == "tab" and self.hover[1] != self.tab and self.hover[1] in self.tabs:
            x, y, w, h = self.tabs[self.hover[1]]
            ox, oy = self.tabs_origin
            rect = (ox + x * u, oy + y * u, ox + (x + w) * u, oy + (y + h) * u)
        elif hk and hk in self.boxes and hk != self.selected and hk[0] != "stats_death_map":
            rect = self._box_rect(hk)
        if rect:
            self.canvas.coords(self.hl_item, *rect)
            self.canvas.itemconfigure(self.hl_item, outline=self._hl_hex)
            self.canvas.tag_raise(self.hl_item)
        else:
            self.canvas.itemconfigure(self.hl_item, outline="")
        # hovered row in the missing list
        row = None
        if self.hover and self.hover[0] == "row":
            row = dict(self.rows).get(self.hover[1])
        if row:
            x, y, w, h = row
            ox, oy = self.panel_origin
            self.canvas.coords(self.row_hl, ox + x * u, oy + y * u, ox + (x + w) * u, oy + (y + h) * u)
            self.canvas.itemconfigure(self.row_hl, outline=self._hl_hex)
            self.canvas.tag_raise(self.row_hl)
        else:
            self.canvas.itemconfigure(self.row_hl, outline="")
        # hovered preview section
        sec = self.sections.get(self.hover[1]) if self.hover and self.hover[0] == "section" else None
        if sec:
            x, y, w, h = sec
            self.canvas.coords(self.sec_hl, x, y, x + w, y + h)
            self.canvas.itemconfigure(self.sec_hl, outline=self._hl_hex)
            self.canvas.tag_raise(self.sec_hl)
        else:
            self.canvas.itemconfigure(self.sec_hl, outline="")

    # ------------------------------------------------------------ input
    def _hit(self, ev):
        X, Y = self.canvas.canvasx(ev.x), self.canvas.canvasy(ev.y)
        u = self.ui
        if X >= self.panel_origin[0]:
            pp = ((X - self.panel_origin[0]) / u, (Y - self.panel_origin[1]) / u)
            for key, b in self.buttons.items():
                if b[0] <= pp[0] < b[0] + b[2] and b[1] <= pp[1] < b[1] + b[3]:
                    return ("btn", key)
            for n, b in self.rows:
                if b[0] <= pp[0] < b[0] + b[2] and b[1] <= pp[1] < b[1] + b[3]:
                    return ("row", n)
            return None
        tp = ((X - self.tabs_origin[0]) / u, (Y - self.tabs_origin[1]) / u)
        for key, b in self.tabs.items():
            if b[0] <= tp[0] < b[0] + b[2] and b[1] <= tp[1] < b[1] + b[3]:
                return ("tab", key)
        # Check which section contains (X, Y) first (O(5) instead of scanning all ~700 boxes)
        for name, sb in self.sections.items():
            if sb[0] <= X < sb[0] + sb[2] and sb[1] <= Y < sb[1] + sb[3]:
                if name == self.tab or name != "stats":
                    for key, b in self._section_boxes.get(name, ()):
                        if b[0] <= X < b[0] + b[2] and b[1] <= Y < b[1] + b[3]:
                            return ("piece", key)
                if name != self.tab:
                    return ("section", name)
                return None
        return None

    def set_hover(self, h):
        if h == self.hover:
            return
        old = self.hover
        self.hover = h
        self.canvas.configure(cursor="hand2" if h else "")
        if (old and old[0] == "btn") or (h and h[0] == "btn"):
            self.draw_panel()        # button glow is part of the panel image (rare)
        else:
            self._update_highlight()          # outline moves immediately
            self._schedule_info()             # details follow once the mouse settles briefly

    def _schedule_info(self):
        if self._info_job is not None:
            self.root.after_cancel(self._info_job)
        self._info_job = self.root.after(12, self._run_info)

    def _run_info(self):
        self._info_job = None
        self.draw_info()

    def on_motion(self, ev):
        # coalesce bursts of mouse events: only the latest position is processed
        first = self._motion_pending is None
        self._motion_pending = (ev.x, ev.y)
        if first:
            self.root.after_idle(self._process_motion)

    def _stats_tooltip(self, ev, key):
        """Show live hover tooltip for the Stats death map or monthly bar chart."""
        if key[0] == "stats_month":
            _tag, mkey, n, dead, won = key
            wr = (won / n * 100) if n else 0
            text = f"{mkey}: {n} runs, {dead} deaths, {won} wins ({wr:.0f}%)"
            self._show_tip(text, R.GOLD if won else R.PALE, ev)
            self.canvas.configure(cursor="crosshair")
            return True
        if key[0] == "stats_death_map" and self.cat is not None and self.statsdata is not None:
            bx, by, bw, bh = self.boxes[key]
            X, Y = self.canvas.canvasx(ev.x), self.canvas.canvasy(ev.y)
            base, grid = self.cat._world()
            cx = int((X - bx) * base.width / max(1, bw))
            cy = int((Y - by) * base.height / max(1, bh))
            if 0 <= cy < len(grid) and 0 <= cx < len(grid[0]):
                area = self.cat.area_name(grid[cy][cx])
                info = self.statsdata.death_chunks.get((cx, cy))
                if info:
                    cnt, killers = info
                    top_k = killers.most_common(1)[0][0] if killers else ""
                    suffix = f" (top: {top_k})" if top_k else ""
                    text = f"{area}: {cnt} death{'s' if cnt != 1 else ''}{suffix}"
                    col = R.RED if cnt >= 3 else R.GOLD
                else:
                    text, col = f"{area}: 0 deaths", R.DIM
                self._show_tip(text, col, ev)
                self.canvas.configure(cursor="crosshair")
                return True
        return False

    def _process_motion(self):
        pos, self._motion_pending = self._motion_pending, None
        if pos is None:
            return

        class _Ev:
            pass
        ev = _Ev()
        ev.x, ev.y = pos
        h = self._hit(ev)
        if h and h[0] == "piece" and h[1][0] in ("stats_death_map", "stats_month"):
            self.set_hover(h)
            self._stats_tooltip(ev, h[1])
            return
        if self.hover and self.hover[0] == "piece":
            key = self.hover[1]
            if key[0] not in ("stats_death_map", "stats_month", "stats_wand", "stats_perk",
                              "stats_bones_up", "stats_bones_down", "theme", "theme_anim_toggle"):
                name = "pillars" if key[0] == "pillar" else key[0]
                sec = self.sections.get(name) if (h is None or h == ("section", name)) else None
                X, Y = self.canvas.canvasx(ev.x), self.canvas.canvasy(ev.y)
                if sec and sec[0] <= X < sec[0] + sec[2] and sec[1] <= Y < sec[1] + sec[3]:
                    return      # in a gap between icons: keep the current hover, no flicker
        in_info = self._info_local(ev)
        if h is None and in_info is not None:
            # over the details panel: keep showing the same entry, and explain the map under the cursor
            self._map_tooltip(ev, in_info)
            over_map = self.canvas.itemcget(self.tip_item, "state") == "normal"
            self.canvas.configure(cursor="crosshair" if over_map else "xterm")
            return
        self._hide_tip()
        self.set_hover(h)

    def _info_local(self, ev):
        """Cursor position inside the details area (text-scale units), or None if outside it."""
        if not getattr(self, "_info_box", None):
            return None
        X, Y = self.canvas.canvasx(ev.x), self.canvas.canvasy(ev.y)
        u = self.ui
        lx = (X - self.panel_origin[0]) / u - self._info_box[0]
        ly = (Y - self.panel_origin[1]) / u - self._info_box[1]
        if 0 <= lx < self._info_box[2] and 0 <= ly < self._info_box[3]:
            return lx, ly
        return None

    def _map_tooltip(self, ev, local):
        rect = self._map_rects.get(self._info_shown)
        if not rect:
            self._hide_tip()
            return
        mx, my, mw, mh, k, item = rect
        lx, ly = local
        if not (mx <= lx < mx + mw and my <= ly < my + mh):
            self._hide_tip()
            return
        cx, cy = int((lx - mx) // k), int((ly - my) // k)
        _base, grid = self.cat._world()
        script = grid[cy][cx] if 0 <= cy < len(grid) and 0 <= cx < len(grid[0]) else None
        name = self.cat.area_name(script)
        values = self.cat.heat_values(item)
        v = values.get(script, 0) if script else 0
        if v <= 0:
            text, col = f"{name}: not found here", R.DIM
        else:
            rel = v / max(values.values())
            word = "high" if rel >= 0.66 else "medium" if rel >= 0.33 else "low"
            detail = (f"{v * 100:.1f}% of spawn picks" if item.kind == "enemy"
                      else f"{rel * 100:.0f}% of the best area")
            text = f"{name}: {word} ({detail})"
            from progress_data import heat_color
            col = heat_color(rel)
        self._show_tip(text, col, ev)

    def _show_tip(self, text, col, ev):
        if self._flash_job is not None:
            self.root.after_cancel(self._flash_job)
            self._flash_job = None
        f = self.a.font
        key = (text, col, self.ui)
        photo = self._tip_cache.get(key)
        if photo is None:
            w = f.width(text) + 10
            tip = Image.new("RGBA", (w, 15), (20, 18, 15, 255))
            ImageDraw.Draw(tip).rectangle((0, 0, w - 1, 14), outline=(148, 128, 100, 255))
            f.draw(tip, (5, 2), text, col)
            photo = ImageTk.PhotoImage(_scaled(tip.convert("RGB"), self.ui))
            if len(self._tip_cache) > 200:
                self._tip_cache.clear()
            self._tip_cache[key] = photo
        X, Y = self.canvas.canvasx(ev.x), self.canvas.canvasy(ev.y)
        tx = X + 14
        if tx + photo.width() > self.cw - 4:      # keep it on screen: flip to the left of the cursor
            tx = X - 14 - photo.width()
        ty = Y + 16
        if ty + photo.height() > self.ch - 4:
            ty = Y - 16 - photo.height()
        self.canvas.itemconfigure(self.tip_item, image=photo, state="normal")
        self.canvas.coords(self.tip_item, tx, ty)
        self.canvas.tag_raise(self.tip_item)
        self._tip_photo = photo

    def _hide_tip(self):
        if self._flash_job is not None:
            self.root.after_cancel(self._flash_job)
            self._flash_job = None
        self.canvas.itemconfigure(self.tip_item, state="hidden")

    def switch_tab(self, tab, select=None):
        if tab != self.tab:
            self.tab = tab
            self.hover = None
            self.scroll = 0
            self._compute_missing()
            self.draw_static()
            self._place_search_bar()
        self.selected = select
        self.draw_panel()

    def on_click(self, ev):
        # Check Ghost Wands scrollbar track/thumb first for instant drag/jump
        if self.tab == "stats" and self._bones_scroll_info and self._bones_scroll_info.get("bar"):
            bx, by, bw, bh = self._bones_scroll_info["bar"]
            X, Y = self.canvas.canvasx(ev.x), self.canvas.canvasy(ev.y)
            if bx <= X < bx + bw and by <= Y < by + bh:
                info = self._bones_scroll_info
                rel_y = Y - by
                ty, th = info["thumb_y"], info["thumb_h"]
                if ty <= rel_y <= ty + th:
                    self._bones_dragging = True
                    self._bones_drag_grab = rel_y - ty
                    self._redraw_bones_only(dragging=True)
                else:
                    self._bones_dragging = True
                    self._bones_drag_grab = th / 2.0
                    self._drag_bones_to_y(Y)
                return
        h = self._hit(ev)
        local = self._info_local(ev)
        if h is None and local is not None:
            pos = self._text_pos(local)
            self._sel = [pos, pos] if pos else None
            self._selecting = pos is not None
            self._render_selection()
            return
        X = self.canvas.canvasx(ev.x)
        if h is None and X >= self.panel_origin[0]:   # empty part of the side panel: keep the pin
            return
        if not h:
            self.selected = None
        elif h[0] in ("tab", "section"):
            self.switch_tab(h[1])
            return
        elif h[0] == "btn":
            if h[1] == "filter":
                if self._search_visible:
                    self.close_search()
                else:
                    self.open_search()
                self.draw_panel()
                return
            if h[1] == "poster":
                self.export_poster()
                self.draw_panel()
                return
            self.message = ""
            if h[1] == "save":
                self.ctx.choose_save()
            elif h[1] == "refresh":
                self.ctx.refresh_from_disk()
                self.message = "Refreshed from save."
            self.reload()
            return
        elif h[0] == "row":
            mk = self.missing[h[1]]
            if mk[0] == "stats":
                return
            if mk[0] == "theme":
                self.set_app_theme(mk[1])
                return
            self.selected = mk
        else:
            key = h[1]
            if key[0] in ("stats_death_map", "stats_month"):
                return
            if key[0] == "stats_bones_up":
                self._scroll_bones(-3, ev)
                return
            if key[0] == "stats_bones_down":
                self._scroll_bones(3, ev)
                return
            if key[0] == "theme_anim_toggle":
                self.toggle_theme_anim()
                return
            if key[0] == "theme":
                self.set_app_theme(key[1])
                return
            if key[0] in ("stats_wand", "stats_perk"):
                self.selected = None if self.selected == key else key
                self.draw_panel()
                return
            section = "pillars" if key[0] == "pillar" else key[0]
            if section != self.tab:        # clicking inside a preview expands it
                self.switch_tab(section, select=key)
                return
            self.selected = None if self.selected == key else key
        self.draw_panel()

    # ------------------------------------------------------------ selectable details text
    def _runs(self):
        data = self._info_text.get(self._info_shown)
        return data[1] if data else []

    def _text_pos(self, local):
        """(run index, character index) nearest to a point in the details area."""
        runs = self._runs()
        if not runs:
            return None
        lx, ly = local
        on_line = [i for i, r in enumerate(runs) if r[1] - 1 <= ly < r[1] + r[4]]
        if not on_line:   # between lines: use the closest line
            best = min(range(len(runs)), key=lambda i: abs(runs[i][1] + runs[i][4] / 2 - ly))
            on_line = [i for i, r in enumerate(runs) if r[1] == runs[best][1]]

        def dist(j):
            x0 = runs[j][0]
            x1 = x0 + runs[j][3].width(runs[j][2])
            return 0 if x0 <= lx < x1 else min(abs(lx - x0), abs(lx - x1))

        i = min(on_line, key=dist)
        x, _y, text, font, _lh = runs[i]
        c = 0
        while c < len(text) and x + font.width(text[:c + 1]) - font.width(text[c]) / 2 <= lx:
            c += 1
        return (i, c)

    def _sel_range(self):
        if not self._sel or not self._sel[0] or not self._sel[1]:
            return None
        a, b = sorted(self._sel)
        return None if a == b else (a, b)

    def _schedule_selection(self):
        if self._sel_job is None:
            self._sel_job = self.root.after_idle(self._flush_selection)

    def _flush_selection(self):
        self._sel_job = None
        self._render_selection()

    def _render_selection(self):
        """Redraw the details layer with the selected text tinted."""
        data = self._info_text.get(self._info_shown)
        photo = self._info_cache.get(self._info_shown)
        if not data or photo is None:
            return
        rng = self._sel_range()
        if rng is None:
            self.canvas.itemconfigure(self.info_item, image=photo)
            return
        flat, runs = data
        img = flat.convert("RGBA")
        over = Image.new("RGBA", img.size)
        d = ImageDraw.Draw(over)
        (r0, c0), (r1, c1) = rng
        for i in range(r0, r1 + 1):
            x, y, text, font, lh = runs[i]
            a = c0 if i == r0 else 0
            b = c1 if i == r1 else len(text)
            if b <= a:
                continue
            d.rectangle((x + font.width(text[:a]) - 1, y - 1, x + font.width(text[:b]), y + lh - 2),
                        fill=(70, 120, 200, 120))
        img.alpha_composite(over)
        rgb = img.convert("RGB")
        self._sel_photo = ImageTk.PhotoImage(_scaled(rgb, self.ui) if self.ui != 1 else rgb)
        self.canvas.itemconfigure(self.info_item, image=self._sel_photo)

    def _selected_text(self, everything=False):
        runs = self._runs()
        if not runs:
            return ""
        if everything:
            rng = ((0, 0), (len(runs) - 1, len(runs[-1][2])))
        else:
            rng = self._sel_range()
            if rng is None:
                return ""
        (r0, c0), (r1, c1) = rng
        out, last_y, last_end = [], None, None
        for i in range(r0, r1 + 1):
            x, y, text, font, _lh = runs[i]
            a = c0 if i == r0 else 0
            b = c1 if i == r1 else len(text)
            piece = text[a:b]
            if last_y is not None:
                if y != last_y:
                    out.append("\n")
                elif x - last_end > 3 and not piece.startswith(" "):
                    out.append(" ")       # separate columns on one line (e.g. damage rows)
            out.append(piece)
            last_y, last_end = y, x + font.width(text)
        return "".join(out).strip()

    def copy_selection(self, everything=False):
        text = self._selected_text(everything)
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self._flash_tip("Copied to clipboard")

    def _copy_text(self, text, label="Copied to clipboard"):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._flash_tip(label)

    def _flash_tip(self, text):
        """Brief confirmation next to the mouse pointer."""
        px, py = self.root.winfo_pointerxy()

        class _P:
            pass
        ev = _P()
        ev.x, ev.y = px - self.canvas.winfo_rootx(), py - self.canvas.winfo_rooty()
        self._show_tip(text, R.GREEN, ev)
        self._flash_job = self.root.after(1200, self._hide_tip)

    def select_all(self):
        runs = self._runs()
        if runs:
            self._sel = [(0, 0), (len(runs) - 1, len(runs[-1][2]))]
            self._render_selection()

    def on_drag(self, ev):
        if self._bones_dragging:
            self._drag_bones_to_y(self.canvas.canvasy(ev.y))
            return
        if not self._selecting:
            return
        local = self._info_local(ev)
        if local is None:   # keep selecting while the mouse strays outside the details area
            X, Y = self.canvas.canvasx(ev.x), self.canvas.canvasy(ev.y)
            u = self.ui
            bx, by, bw, bh = self._info_box
            lx = min(max((X - self.panel_origin[0]) / u - bx, 0), bw - 1)
            ly = min(max((Y - self.panel_origin[1]) / u - by, 0), bh - 1)
            local = (lx, ly)
        pos = self._text_pos(local)
        if pos and self._sel and pos != self._sel[1]:
            self._sel[1] = pos
            self._schedule_selection()

    def on_double(self, ev):
        """Double-click selects a whole line of the details."""
        local = self._info_local(ev)
        pos = self._text_pos(local) if local else None
        if pos:
            runs = self._runs()
            y = runs[pos[0]][1]
            idx = [i for i, r in enumerate(runs) if r[1] == y]
            self._sel = [(idx[0], 0), (idx[-1], len(runs[idx[-1]][2]))]
            self._render_selection()

    def on_right_click(self, ev):
        if self._info_local(ev) is None:
            return
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="Copy", command=self.copy_selection,
                         state="normal" if self._sel_range() else "disabled")
        menu.add_command(label="Copy all details", command=lambda: self.copy_selection(everything=True))
        menu.add_command(label="Select all", command=self.select_all)
        url = self._wiki_url_for(self._focus_key())
        if url:
            menu.add_separator()
            menu.add_command(label="Open on Noita Wiki", command=lambda u=url: webbrowser.open(u))
        seed = (self.statsdata.current or {}).get("seed") if self.statsdata else ""
        if seed and self.tab == "stats":
            menu.add_separator()
            menu.add_command(label=f"Copy run seed ({seed})",
                             command=lambda s=seed: self._copy_text(s, f"Copied seed {s}"))
            menu.add_command(label="Open seed in Noitool",
                             command=lambda s=seed: webbrowser.open(f"https://www.noitool.com/info?seed={s}"))
        try:
            menu.tk_popup(ev.x_root, ev.y_root)
        finally:
            menu.grab_release()

    def on_release(self, _ev):
        self._selecting = False
        if self._bones_dragging:
            self._bones_dragging = False
            self._redraw_bones_only(dragging=False)

    def _drag_bones_to_y(self, y_screen):
        info = self._bones_scroll_info
        if not info or not info.get("bar"):
            return
        _bx, by, _bw, bh = info["bar"]
        max_scroll = info["max_scroll"]
        if max_scroll <= 0:
            return
        travel = max(1.0, bh - info["thumb_h"])
        thumb_top = max(0.0, min(travel, (y_screen - by) - self._bones_drag_grab))
        new_pos = int(round(thumb_top / travel * max_scroll))
        self._set_bones_scroll(new_pos, dragging=True)

    def _redraw_bones_only(self, dragging=False):
        """Fast flicker-free update of only the Ghost Wands card (keeps animations smooth)."""
        info = self._bones_scroll_info
        if (not info or self._bones_under_patch is None or self._last_bg_rgb is None
                or self.statsdata is None or self.cat is None):
            self.draw_static()
            return
        import stats_view
        bw_card, bh_card = info["card_size"]
        k = info["scale"]
        cx0, cy0 = info["origin"]
        cw0, ch0 = info["patch_size"]
        card_img, card_rects = stats_view.render_bones_card(
            self.a, self.cat, self.statsdata, bw_card, bh_card,
            theme=self._wizard_theme, bones_scroll=self._bones_scroll,
            dragging=dragging,
        )
        scaled_card = _scaled(card_img, k)
        if scaled_card.size != (cw0, ch0):
            scaled_card = scaled_card.resize((cw0, ch0), Image.NEAREST)
        patch = self._bones_under_patch.copy()
        patch.alpha_composite(scaled_card, (0, 0))
        self._last_bg_rgb.paste(patch.convert("RGB"), (cx0, cy0))
        self._show(self.bg_item, self._last_bg_rgb)

        # Update ONLY the Ghost Wands hitboxes in self.boxes & self._section_boxes["stats"]
        def _is_bones_key(rk):
            return (rk[0] == "stats_wand" and rk[1] == "bones") or rk[0] in ("stats_bones_up", "stats_bones_down")

        for old_k in [rk for rk in self.boxes if _is_bones_key(rk)]:
            del self.boxes[old_k]
        sec_list = [pair for pair in self._section_boxes.get("stats", ()) if not _is_bones_key(pair[0])]
        ax, ay = info["area"][0], info["area"][1]
        for rk, (rx, ry, rw, rh) in card_rects.items():
            if rk[0] == "stats_bones_bar":
                info["thumb_y"] = rk[2] * k
                info["thumb_h"] = rk[3] * k
                continue
            if rk[0] == "stats_bones_area":
                info["max_scroll"] = rk[1]
                continue
            rect = (ax + rx * k, ay + ry * k, rw * k, rh * k)
            self.boxes[rk] = rect
            sec_list.append((rk, rect))
        self._section_boxes["stats"] = sec_list
        self._update_highlight()

    def _set_bones_scroll(self, new_pos, dragging=False, ev=None):
        info = self._bones_scroll_info
        if not info:
            return
        max_scroll = info["max_scroll"]
        new_pos = max(0, min(max_scroll, int(new_pos)))
        if new_pos == self._bones_scroll:
            return
        self._bones_scroll = new_pos
        self._redraw_bones_only(dragging=dragging)
        if ev is not None and not dragging:
            self.set_hover(self._hit(ev))

    def _scroll_bones(self, delta_rows, ev=None):
        self._set_bones_scroll(self._bones_scroll + delta_rows, dragging=False, ev=ev)

    def _scroll_missing(self, delta_rows, ev=None):
        limit = max(0, len(self.missing) - getattr(self, "_visible_rows", 5))
        self.scroll = max(0, min(limit, self.scroll + delta_rows))
        if ev is not None:
            self.hover = self._hit(ev)
        self.draw_panel()

    def on_wheel(self, ev):
        step = -1 if ev.delta > 0 else 1
        if self.tab == "stats" and self._bones_scroll_info is not None:
            bx, by, bw, bh = self._bones_scroll_info["area"]
            X, Y = self.canvas.canvasx(ev.x), self.canvas.canvasy(ev.y)
            if bx <= X < bx + bw and by <= Y < by + bh:
                self._scroll_bones(step, ev)
                return
        self._scroll_missing(step * 3, ev)

    # ------------------------------------------------------------ poster
    def _ensure_scene_assets(self):
        with self._scene_lock:
            if self._scene_assets is None:
                self._scene_assets = PX._get_scene_assets(self.a)
            return self._scene_assets

    def _wand_preview_img(self, wand_choice):
        import scene
        sa = self._ensure_scene_assets()
        save = self.ctx.save_dir() or None
        return scene.wand_preview(self.a, sa, wand_choice=wand_choice, flags=self.flags, save_dir=save, scale=2)

    def _scene_drag_info(self, opts):
        """Return (left, top_y, W, H, bottom, noita_spr, (ax, ay)) for dragging the Noita in preview."""
        import scene
        sa = self._ensure_scene_assets()
        left, top_y, W, H, bottom = scene.scene_layout(sa, self.flags, ghosts=opts.get("ghosts", False))
        save = self.ctx.save_dir() or None
        wand = scene.resolve_wand(self.a, sa, wand_choice=opts.get("wand", "auto"), save_dir=save)
        spr, anchor = scene._player_sprite(sa, self.flags, wand)
        return left, top_y, W, H, bottom, spr, anchor

    def _extra_poster_stats(self):
        """Extra progress/dashboard stats for optional poster plaque checkboxes."""
        ex = {}
        if self.cat is not None and self.progress is not None:
            for key, items in (("perks_unlocked", self.cat.perks),
                               ("spells_unlocked", self.cat.spells),
                               ("enemies_unlocked", self.cat.enemies)):
                g, t = self.progress.counts(items)
                ex[key] = f"{g}/{t}"
        sd = getattr(self, "statsdata", None)
        if sd is not None:
            main_n = len(sd.orbs_main)
            par_n = sum(sd.orbs_par.values())
            ex["orbs_collected"] = f"{main_n}/11 (+{par_n} PW)" if par_n else f"{main_n}/11"
            ex["bones_count"] = f"{len(sd.bones):,}"
        return ex

    def render_poster_image(self, opts):
        """The poster at 1x (game pixels) for the given dialog options (thread-safe)."""
        save = self.ctx.save_dir() or ""
        stat_fields = set(opts.get("stat_fields", save_stats.ALL_POSTER_STAT_KEYS))
        stat_secs = stat_fields & save_stats.POSTER_SECTION_KEYS
        if opts["stats"]:
            rows = save_stats.stat_lines(self.stats, self.unlocked, R.TOTAL,
                                         enabled=stat_fields, extra=self._extra_poster_stats())
        else:
            rows = None
        is_scene = opts["style"] == "scene"
        theme = "cave" if is_scene else opts["theme"]
        th = R.make_theme(self.a, theme) if theme != "cave" else self._cave_theme
        if opts["style"] == "stats" and self.cat is not None and self.statsdata is not None:
            import stats_view
            board = stats_view.render(self.a, self.cat, self.statsdata, max_w=840, theme=th, expand_bones=True)
            pad = 24
            bg, light_col = PX.backdrop(self.a, theme, board.width + 2 * pad, board.height + 2 * pad)
            bg = R.add_lights(bg, [(bg.width // 2, bg.height // 2, max(300, bg.width // 2), light_col, 0.4)])
            bg.alpha_composite(board, (pad, pad))
            img = bg
        elif is_scene:
            import scene
            sa = self._ensure_scene_assets()
            img = scene.render_scene(
                self.a, sa, self.flags, save or None,
                opts["time"], ghosts=opts["ghosts"], stat_rows=rows,
                stats=self.stats, scale=1, art=self.art, theme=th,
                wand_choice=opts.get("wand", "auto"), stat_sections=stat_secs,
                player_pos=opts.get("player_pos"),
            )
        else:
            img = R.render_poster(
                self.a, self.flags, rows or [],
                os.path.basename(save.rstrip("\\/")),
                scale=1, stats=self.stats if opts["stats"] else None,
                backdrop=lambda w, h: PX.backdrop(self.a, theme, w, h),
                art=self.art, theme=th, include_plaque=opts["stats"],
                stat_sections=stat_secs,
            )
        panel_keys = set(opts["panels"])
        grid_keys = panel_keys & {"perks", "spells", "enemies"}
        if grid_keys and self.cat is not None:
            panels = PX.render_panels(self.a, self.cat, self.progress, grid_keys,
                                      opts["badges"], img.height, theme, theme_obj=th)
            img = PX.attach(img, panels)
        if "stats" in panel_keys and opts["style"] != "stats" and self.cat is not None and self.statsdata is not None:
            spanel = PX.render_stats_panel(self.a, self.cat, self.statsdata, img.height, theme, theme_obj=th)
            img = PX.attach(img, spanel)
        img = R.draw_watermark(self.a, img, theme=th)
        return img

    def export_poster(self):
        import scene
        cfg = getattr(self.ctx, "cfg", {})
        wands = [(k, lbl) for k, lbl, *_rest in scene.wand_catalog(self.a)]
        dlg = PosterDialog(
            self.root, PX.theme_list(self.a), wands=wands,
            wand_preview=self._wand_preview_img,
            scene_info=self._scene_drag_info,
            has_progress=self.cat is not None,
            has_stats=self.statsdata is not None, preview=self.render_poster_image,
            initial=cfg.get("poster_opts"),
        )
        opts = dlg.result
        if not opts:
            return
        # remember chosen poster options
        if isinstance(cfg, dict):
            saved = dict(opts)
            saved["panels"] = sorted(opts["panels"])
            saved["stat_fields"] = sorted(opts["stat_fields"])
            if saved.get("player_pos") is not None:
                saved["player_pos"] = list(saved["player_pos"])
            cfg["poster_opts"] = saved
            if hasattr(self.ctx, "save_cfg"):
                self.ctx.save_cfg()
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Save achievement poster",
            defaultextension=".png", filetypes=[("PNG image", "*.png")],
            initialfile=f"noita_pillars_{date.today().isoformat()}.png")
        if not path:
            return
        self.root.config(cursor="watch")
        self.root.update()
        try:
            # reuse the already-rendered 1x preview image if options match
            img = dlg.cached_image if dlg.cached_image is not None else self.render_poster_image(opts)
            img = img.resize((img.width * opts["scale"], img.height * opts["scale"]), Image.NEAREST)
            img.convert("RGB").save(path, dpi=(300, 300))
            self.message = f"Poster saved ({img.width}x{img.height}): {os.path.basename(path)}"
        except Exception as e:  # keep the app alive and say what went wrong
            self.message = f"Poster failed: {e}"
        finally:
            self.root.config(cursor="")


class PosterDialog:
    """Resizable options dialog for poster export, with searchable wand picker, per-stat toggles, and live preview."""

    PREVIEW_W, PREVIEW_H = 520, 620

    def __init__(self, parent, themes=(("cave", "Classic cave"),), wands=None, wand_preview=None,
                 scene_info=None, has_progress=True, has_stats=False, preview=None, initial=None):
        self.result = None
        self.cached_image = None
        self._cached_key = None
        self._render_seq = 0
        self.themes = list(themes)
        self.wands = list(wands) if wands else [("auto", "Current save wand"), ("none", "No wand (empty hand)")]
        self._wand_labels = [lb for _k, lb in self.wands]
        self._wand_by_label = {lb: k for k, lb in self.wands}
        self._wand_preview_fn = wand_preview
        self._scene_info_fn = scene_info
        self._preview_fn = preview
        self._preview_job = None
        self._pv_resize_job = None
        self._pv_transform = None     # (ox, oy, k) of preview image on pcanvas
        self._zoom = None             # None = fit to preview canvas, else float scale (px per 1x game px)
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._pan_drag = None
        self._drag_state = None
        self._suppress_trace = False
        init = initial or {}
        raw_pos = init.get("player_pos")
        self._player_pos = (int(raw_pos[0]), int(raw_pos[1])) if (isinstance(raw_pos, (list, tuple)) and len(raw_pos) == 2) else None
        top = self.top = tk.Toplevel(parent)
        top.title("Export poster")
        top.configure(bg="#120c18", padx=14, pady=10)
        top.transient(parent)
        top.resizable(True, True)
        top.minsize(780, 620)
        top.rowconfigure(0, weight=1)
        top.columnconfigure(0, weight=0)
        top.columnconfigure(1, weight=1)

        # Dark styling for ttk.Combobox (including clearly greyed-out disabled state)
        cb_style = ttk.Style(top)
        try:
            cb_style.theme_use("clam")
        except tk.TclError:
            pass
        cb_style.configure(
            "Noita.TCombobox",
            fieldbackground="#261a36", background="#2a1c3a", foreground="#dcd6c8",
            arrowcolor="#c9a0ff", bordercolor="#4a3860", lightcolor="#3a2a4e", darkcolor="#1a1224",
            selectbackground="#3a2a4e", selectforeground="#ffffff",
        )
        cb_style.map(
            "Noita.TCombobox",
            fieldbackground=[("disabled", "#17111f"), ("readonly", "#261a36")],
            foreground=[("disabled", "#5e566b"), ("readonly", "#dcd6c8")],
            background=[("disabled", "#1b1424")],
            arrowcolor=[("disabled", "#4a4058")],
            bordercolor=[("disabled", "#2a2236")],
        )
        top.option_add("*TCombobox*Listbox.background", "#1c1426")
        top.option_add("*TCombobox*Listbox.foreground", "#dcd6c8")
        top.option_add("*TCombobox*Listbox.selectBackground", "#4a3268")
        top.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

        lab = dict(bg="#120c18", fg="#c9a0ff", font=("Segoe UI", 9, "bold"), anchor="w")
        opt = dict(bg="#120c18", fg="#dcd6c8", selectcolor="#3a2a4e", activebackground="#120c18",
                   activeforeground="#c9a0ff", font=("Segoe UI", 9), anchor="w")
        sm_opt = dict(bg="#1a1224", fg="#dcd6c8", selectcolor="#3a2a4e", activebackground="#1a1224",
                      activeforeground="#c9a0ff", font=("Segoe UI", 8), anchor="w", pady=0)

        init_style = init.get("style", "scene")
        if init_style == "stats" and not has_stats:
            init_style = "scene"
        self.style = tk.StringVar(value=init_style)
        self.time = tk.StringVar(value=init.get("time", "Day"))
        self.ghosts = tk.BooleanVar(value=bool(init.get("ghosts", False)))
        self.stats = tk.BooleanVar(value=bool(init.get("stats", True)))
        self.scale = tk.IntVar(value=int(init.get("scale", 4)))
        init_theme_key = init.get("theme", self.themes[0][0])
        init_theme_label = next((lb for k, lb in self.themes if k == init_theme_key), self.themes[0][1])
        self.theme = tk.StringVar(value=init_theme_label)

        init_wand_key = init.get("wand", "auto")
        init_wand_label = next((lb for k, lb in self.wands if k == init_wand_key), self.wands[0][1])
        self._selected_wand_key = next((k for k, _lb in self.wands if k == init_wand_key), self.wands[0][0])
        self.wand_var = tk.StringVar(value=init_wand_label)

        init_stat_fields = set(init.get("stat_fields", save_stats.ALL_POSTER_STAT_KEYS))
        self.stat_vars = {k: tk.BooleanVar(value=(k in init_stat_fields)) for k, _lbl in save_stats.POSTER_STAT_ITEMS}

        init_panels = set(init.get("panels", ()))
        panel_choices = ["perks", "spells", "enemies"] + (["stats"] if has_stats else [])
        self.show = {k: tk.BooleanVar(value=(k in init_panels)) for k in panel_choices}
        self.badges = tk.BooleanVar(value=bool(init.get("badges", True)))

        ctrl = tk.Frame(top, bg="#120c18")
        ctrl.grid(row=0, column=0, sticky="nw")

        r = 0
        tk.Label(ctrl, text="Style", **lab).grid(row=r, column=0, columnspan=4, sticky="w"); r += 1
        tk.Radiobutton(ctrl, text="In-game scene: the pillars on the Giant Tree, with your character",
                       variable=self.style, value="scene", **opt).grid(row=r, column=0, columnspan=4, sticky="w"); r += 1
        tk.Radiobutton(ctrl, text="Cavern chart: every piece in its slot, missing ones as ghosts",
                       variable=self.style, value="chart", **opt).grid(row=r, column=0, columnspan=4, sticky="w"); r += 1
        if has_stats:
            tk.Radiobutton(ctrl, text="Stats dashboard: runs, death map, orbs and current run",
                           variable=self.style, value="stats", **opt).grid(row=r, column=0, columnspan=4, sticky="w"); r += 1

        tk.Label(ctrl, text="Time of day (scene)", **lab).grid(row=r, column=0, columnspan=4, sticky="w", pady=(6, 0)); r += 1
        for k, t in enumerate(("Day", "Sunset", "Night", "Dawn")):
            tk.Radiobutton(ctrl, text=t, variable=self.time, value=t, **opt).grid(row=r, column=k, sticky="w")
        r += 1

        # Wand selector (searchable dropdown + live Noita sprite preview)
        tk.Label(ctrl, text="Noita's wand (scene — type to search all 1,000+ wands)", **lab).grid(
            row=r, column=0, columnspan=4, sticky="w", pady=(6, 0)); r += 1
        wf = tk.Frame(ctrl, bg="#120c18")
        wf.grid(row=r, column=0, columnspan=4, sticky="we", pady=(2, 0))
        self.wand_cb = ttk.Combobox(wf, textvariable=self.wand_var, values=self._wand_labels,
                                    width=34, style="Noita.TCombobox", font=("Segoe UI", 9))
        self.wand_cb.pack(side="left", padx=(0, 8))
        self.wand_cb.bind("<<ComboboxSelected>>", self._on_wand_selected)
        self.wand_cb.bind("<KeyRelease>", self._on_wand_search)
        self.wand_cb.bind("<FocusOut>", self._on_wand_focus_out)
        self.wcanvas = tk.Canvas(wf, width=96, height=44, bg="#1a1224",
                                 highlightthickness=1, highlightbackground="#4a3860")
        self.wcanvas.pack(side="left")
        r += 1

        tk.Checkbutton(ctrl, text="Show missing pieces as ghosts (the game only shows earned ones)",
                       variable=self.ghosts, **opt).grid(row=r, column=0, columnspan=4, sticky="w", pady=(6, 0)); r += 1

        # Stats plaque master toggle + Select all / None + individual stat checkboxes
        sf_hdr = tk.Frame(ctrl, bg="#120c18")
        sf_hdr.grid(row=r, column=0, columnspan=4, sticky="we", pady=(4, 0))
        tk.Checkbutton(sf_hdr, text="Include stats plaque", variable=self.stats, **opt).pack(side="left")
        tk.Button(sf_hdr, text="All", command=lambda: self._set_all_stats(True),
                  bg="#2a1c3a", fg="#dcd6c8", relief="flat", font=("Segoe UI", 8), padx=6).pack(side="right", padx=(4, 0))
        tk.Button(sf_hdr, text="None", command=lambda: self._set_all_stats(False),
                  bg="#2a1c3a", fg="#dcd6c8", relief="flat", font=("Segoe UI", 8), padx=6).pack(side="right")
        r += 1

        sg = tk.Frame(ctrl, bg="#1a1224", highlightbackground="#3a2a4e", highlightthickness=1, padx=5, pady=4)
        sg.grid(row=r, column=0, columnspan=4, sticky="we", pady=(2, 0))
        self._stat_checks = []
        cols = 3
        per_col = (len(save_stats.POSTER_STAT_ITEMS) + cols - 1) // cols
        for idx, (skey, slabel) in enumerate(save_stats.POSTER_STAT_ITEMS):
            col_i = idx // per_col
            row_i = idx % per_col
            cb = tk.Checkbutton(sg, text=slabel, variable=self.stat_vars[skey], **sm_opt)
            cb.grid(row=row_i, column=col_i, sticky="w", padx=(0, 8))
            self._stat_checks.append(cb)
        r += 1

        self.theme_lbl = tk.Label(ctrl, text="Theme (Cavern chart & Stats dashboard)", **lab)
        self.theme_lbl.grid(row=r, column=0, columnspan=4, sticky="w", pady=(6, 0)); r += 1
        self.theme_cb = ttk.Combobox(ctrl, textvariable=self.theme, values=[label for _k, label in self.themes],
                                     state="readonly", width=34, style="Noita.TCombobox", font=("Segoe UI", 9))
        self.theme_cb.grid(row=r, column=0, columnspan=4, sticky="w", pady=(2, 0)); r += 1

        if has_progress or has_stats:
            tk.Label(ctrl, text="Add progress panels", **lab).grid(row=r, column=0, columnspan=4, sticky="w", pady=(6, 0)); r += 1
            pf = tk.Frame(ctrl, bg="#120c18")
            pf.grid(row=r, column=0, columnspan=4, sticky="w")
            panel_defs = []
            if has_progress:
                panel_defs += [("perks", "Perks"), ("spells", "Spells"), ("enemies", "Creatures")]
            if has_stats:
                panel_defs += [("stats", "Stats dashboard")]
            for key, text in panel_defs:
                tk.Checkbutton(pf, text=text, variable=self.show[key], **opt).pack(side="left", padx=(0, 8))
            r += 1
            if has_progress:
                tk.Checkbutton(ctrl, text="Kill counts on creature icons", variable=self.badges, **opt).grid(
                    row=r, column=0, columnspan=4, sticky="w"); r += 1

        tk.Label(ctrl, text="Size (game pixels are scaled up by)", **lab).grid(row=r, column=0, columnspan=4, sticky="w", pady=(6, 0)); r += 1
        for k, s in enumerate((2, 4, 6, 8)):
            tk.Radiobutton(ctrl, text=f"{s}x", variable=self.scale, value=s, **opt).grid(row=r, column=k, sticky="w")
        r += 1

        bf = tk.Frame(ctrl, bg="#120c18")
        bf.grid(row=r, column=0, columnspan=4, sticky="e", pady=(10, 0))
        tk.Button(bf, text="Cancel", command=top.destroy, width=10).pack(side="right", padx=(6, 0))
        tk.Button(bf, text="Export...", command=self._ok, width=10).pack(side="right", padx=(6, 0))
        if preview is not None:
            tk.Button(bf, text="Copy image", command=self._copy_clipboard, width=11).pack(side="right")

        if preview is not None:
            pv = tk.Frame(top, bg="#120c18")
            pv.grid(row=0, column=1, sticky="nsew", padx=(16, 0))
            pvh = tk.Frame(pv, bg="#120c18")
            pvh.pack(fill="x", pady=(0, 2))
            tk.Label(pvh, text="Preview (wheel zoom • right-drag pan • drag Noita)", **lab).pack(side="left")
            zbtn = dict(bg="#2a1c3a", fg="#dcd6c8", disabledforeground="#5e566b",
                        relief="flat", font=("Segoe UI", 8), padx=5)
            self.reset_noita_btn = tk.Button(pvh, text="Reset Noita", command=self._reset_noita_pos, **zbtn)
            self.reset_noita_btn.pack(side="right", padx=(6, 0))
            tk.Button(pvh, text="Fit", command=self._zoom_fit, **zbtn).pack(side="right", padx=(2, 0))
            tk.Button(pvh, text="+", command=lambda: self._zoom_step(1.25), width=2, **zbtn).pack(side="right", padx=(2, 0))
            self.zoom_lbl = tk.Label(pvh, text="Fit", bg="#120c18", fg="#dcd6c8", font=("Segoe UI", 8), width=5)
            self.zoom_lbl.pack(side="right")
            tk.Button(pvh, text="-", command=lambda: self._zoom_step(1 / 1.25), width=2, **zbtn).pack(side="right")
            self.pcanvas = tk.Canvas(pv, width=self.PREVIEW_W, height=self.PREVIEW_H, bg="#0a0710",
                                     highlightthickness=1, highlightbackground="#3a2a4e")
            self.pcanvas.pack(fill="both", expand=True)
            self.pcanvas.bind("<Configure>", self._on_preview_resize)
            self.pcanvas.bind("<Motion>", self._on_preview_motion)
            self.pcanvas.bind("<MouseWheel>", self._on_preview_wheel)
            self.pcanvas.bind("<Button-1>", self._on_preview_press)
            self.pcanvas.bind("<B1-Motion>", self._on_preview_drag)
            self.pcanvas.bind("<ButtonRelease-1>", self._on_preview_release)
            self.pcanvas.bind("<Button-3>", self._on_pan_start)
            self.pcanvas.bind("<B3-Motion>", self._on_pan_drag)
            self.pcanvas.bind("<ButtonRelease-3>", self._on_pan_end)
            self.pcanvas.bind("<Button-2>", self._on_pan_start)
            self.pcanvas.bind("<B2-Motion>", self._on_pan_drag)
            self.pcanvas.bind("<ButtonRelease-2>", self._on_pan_end)
            self.pinfo = tk.Label(pv, text="", bg="#120c18", fg="#8a7ca0", font=("Segoe UI", 9), anchor="w")
            self.pinfo.pack(anchor="w", fill="x")
            for var in [self.style, self.time, self.ghosts, self.stats, self.theme,
                        self.badges, *self.show.values(), *self.stat_vars.values()]:
                var.trace_add("write", lambda *a: self._on_opt_change())
            # scale change only updates the final size label — no need to re-render!
            self.scale.trace_add("write", lambda *a: self._update_size_label())
            top.after(50, self._update_preview)

        self._sync_controls()
        self._update_wand_preview()

        top.bind("<Escape>", lambda e: top.destroy())
        top.grab_set()
        parent.wait_window(top)

    def _preview_box_size(self):
        if not hasattr(self, "pcanvas"):
            return self.PREVIEW_W, self.PREVIEW_H
        w = self.pcanvas.winfo_width()
        h = self.pcanvas.winfo_height()
        if w < 60 or h < 60:
            return self.PREVIEW_W, self.PREVIEW_H
        return w, h

    def _fit_scale(self):
        if self.cached_image is None:
            return 1.0
        pw, ph = self._preview_box_size()
        return min((pw - 4) / max(1, self.cached_image.width), (ph - 4) / max(1, self.cached_image.height))

    def _clamp_pan(self, pw, ph, tw, th):
        if tw <= pw:
            self._pan_x = (pw - tw) / 2.0
        else:
            self._pan_x = max(pw - tw - 12.0, min(12.0, self._pan_x))
        if th <= ph:
            self._pan_y = (ph - th) / 2.0
        else:
            self._pan_y = max(ph - th - 12.0, min(12.0, self._pan_y))

    def _update_zoom_label(self):
        if not hasattr(self, "zoom_lbl"):
            return
        if self._zoom is None:
            self.zoom_lbl.configure(text="Fit")
        else:
            self.zoom_lbl.configure(text=f"{int(round(self._zoom * 100))}%")

    def _zoom_fit(self):
        self._zoom = None
        self._pan_x = self._pan_y = 0.0
        self._update_zoom_label()
        self._redraw_preview_canvas()

    def _zoom_step(self, factor, anchor=None):
        if self.cached_image is None:
            return
        pw, ph = self._preview_box_size()
        fit_k = self._fit_scale()
        cur_k = fit_k if self._zoom is None else self._zoom
        ax, ay = anchor if anchor is not None else (pw / 2.0, ph / 2.0)
        ox, oy, _k = self._pv_transform if self._pv_transform else ((pw - self.cached_image.width * cur_k) / 2.0, (ph - self.cached_image.height * cur_k) / 2.0, cur_k)
        # Image pixel under cursor before zoom
        img_x = (ax - ox) / max(1e-6, cur_k)
        img_y = (ay - oy) / max(1e-6, cur_k)
        new_k = max(fit_k * 0.5, min(6.0, cur_k * factor))
        if factor < 1.0 and new_k <= fit_k * 1.03:
            self._zoom_fit()
            return
        self._zoom = new_k
        self._pan_x = ax - img_x * new_k
        self._pan_y = ay - img_y * new_k
        self._update_zoom_label()
        self._redraw_preview_canvas()

    def _on_preview_wheel(self, ev):
        if self.cached_image is None:
            return
        factor = 1.25 if ev.delta > 0 else (1.0 / 1.25)
        self._zoom_step(factor, anchor=(ev.x, ev.y))

    def _on_pan_start(self, ev):
        if self.cached_image is None or self._zoom is None:
            return
        self._pan_drag = (ev.x, ev.y, self._pan_x, self._pan_y)
        self.pcanvas.configure(cursor="fleur")

    def _on_pan_drag(self, ev):
        if self._pan_drag is None:
            return
        sx, sy, px0, py0 = self._pan_drag
        self._pan_x = px0 + (ev.x - sx)
        self._pan_y = py0 + (ev.y - sy)
        self._redraw_preview_canvas()

    def _on_pan_end(self, _ev=None):
        self._pan_drag = None
        self.pcanvas.configure(cursor="")

    def _on_preview_resize(self, _ev=None):
        if self.cached_image is None:
            return
        if self._pv_resize_job is not None:
            self.top.after_cancel(self._pv_resize_job)
        self._pv_resize_job = self.top.after(40, self._redraw_preview_canvas)

    def _redraw_preview_canvas(self):
        self._pv_resize_job = None
        if self.cached_image is None or not hasattr(self, "pcanvas"):
            return
        try:
            if not self.top.winfo_exists():
                return
        except tk.TclError:
            return
        pw, ph = self._preview_box_size()
        img = self.cached_image
        fit_k = self._fit_scale()
        k = fit_k if self._zoom is None else self._zoom
        tw, th = img.width * k, img.height * k
        if self._zoom is None:
            ox = (pw - tw) / 2.0
            oy = (ph - th) / 2.0
        else:
            self._clamp_pan(pw, ph, tw, th)
            ox, oy = self._pan_x, self._pan_y
        self._pv_transform = (ox, oy, k)
        # Viewport-cropped slice so even 600% zoom renders instantaneously
        vx0 = max(0.0, ox)
        vy0 = max(0.0, oy)
        vx1 = min(float(pw), ox + tw)
        vy1 = min(float(ph), oy + th)
        self.pcanvas.delete("all")
        if vx1 <= vx0 or vy1 <= vy0:
            return
        sx0 = max(0, int(math.floor((vx0 - ox) / k)))
        sy0 = max(0, int(math.floor((vy0 - oy) / k)))
        sx1 = min(img.width, int(math.ceil((vx1 - ox) / k)))
        sy1 = min(img.height, int(math.ceil((vy1 - oy) / k)))
        if sx1 <= sx0 or sy1 <= sy0:
            return
        crop = img.crop((sx0, sy0, sx1, sy1)).convert("RGB")
        cw_px = max(1, int(round((sx1 - sx0) * k)))
        ch_px = max(1, int(round((sy1 - sy0) * k)))
        resample = Image.NEAREST if k >= 1.0 else Image.LANCZOS
        self._thumb = ImageTk.PhotoImage(crop.resize((cw_px, ch_px), resample))
        self.pcanvas.create_image(ox + sx0 * k, oy + sy0 * k, anchor="nw", image=self._thumb)

    def _in_scene_area(self, cx, cy, info=None):
        if self.style.get() != "scene" or self._pv_transform is None or self._scene_info_fn is None:
            return False
        ox, oy, k = self._pv_transform
        if info is None:
            info = self._scene_info_fn(self._options())
        _left, _top_y, W, H, _bottom, _spr, _anc = info
        return ox <= cx <= ox + W * k and oy <= cy <= oy + H * k

    def _on_preview_motion(self, ev):
        if self._drag_state is not None or self._pan_drag is not None:
            return
        if self.style.get() == "scene" and self._pv_transform is not None and self._scene_info_fn is not None:
            try:
                inside = self._in_scene_area(ev.x, ev.y)
            except Exception:
                inside = False
            self.pcanvas.configure(cursor="fleur" if (inside or self._zoom is not None) else "")
        elif self._zoom is not None:
            self.pcanvas.configure(cursor="fleur")
        else:
            self.pcanvas.configure(cursor="")

    def _on_preview_press(self, ev):
        if self._pv_transform is None:
            return
        if self.style.get() == "scene" and self._scene_info_fn is not None:
            info = self._scene_info_fn(self._options())
            if self._in_scene_area(ev.x, ev.y, info=info):
                left, top_y, W, H, bottom, spr, (ax, ay) = info
                ox, oy, k = self._pv_transform
                sw = max(8, int(round(spr.width * max(k, 0.75))))
                sh = max(8, int(round(spr.height * max(k, 0.75))))
                scale_ratio = sw / max(1, spr.width)
                drag_img = spr.resize((sw, sh), Image.NEAREST)
                self._drag_photo = ImageTk.PhotoImage(drag_img)
                dx = ax * scale_ratio
                dy = ay * scale_ratio
                x, y = self._clamp_canvas_xy(ev.x, ev.y, ox, oy, W, H, k)
                ring = self.pcanvas.create_oval(x - 10, y - 16, x + 10, y + 4, outline="#c9a0ff", width=1, dash=(3, 2))
                spr_item = self.pcanvas.create_image(x - dx, y - dy, anchor="nw", image=self._drag_photo)
                self._drag_state = (left, top_y, W, H, bottom, ox, oy, k, dx, dy, ring, spr_item)
                self.pcanvas.configure(cursor="fleur")
                self.pinfo.configure(text="Drag to place Noita anywhere in the scene...")
                return
        # Outside the scene (or in chart/stats style), left-drag pans when zoomed in
        if self._zoom is not None:
            self._on_pan_start(ev)

    @staticmethod
    def _clamp_canvas_xy(cx, cy, ox, oy, W, H, k):
        x = max(ox + 8 * k, min(ox + (W - 8) * k, cx))
        y = max(oy + 20 * k, min(oy + (H - 2) * k, cy))
        return x, y

    def _on_preview_drag(self, ev):
        if self._pan_drag is not None:
            self._on_pan_drag(ev)
            return
        if self._drag_state is None:
            return
        left, top_y, W, H, _bottom, ox, oy, k, dx, dy, ring, spr_item = self._drag_state
        x, y = self._clamp_canvas_xy(ev.x, ev.y, ox, oy, W, H, k)
        self.pcanvas.coords(ring, x - 10, y - 16, x + 10, y + 4)
        self.pcanvas.coords(spr_item, x - dx, y - dy)

    def _on_preview_release(self, ev):
        if self._pan_drag is not None:
            self._on_pan_end(ev)
            return
        if self._drag_state is None:
            return
        left, top_y, W, H, bottom, ox, oy, k, _dx, _dy, ring, spr_item = self._drag_state
        self._drag_state = None
        self.pcanvas.delete(ring)
        self.pcanvas.delete(spr_item)
        x, y = self._clamp_canvas_xy(ev.x, ev.y, ox, oy, W, H, k)
        tx = int(round(left + (x - ox) / max(1e-6, k)))
        ty = int(round(top_y + (y - oy) / max(1e-6, k)))
        tx = max(left + 8, min(left + W - 8, tx))
        ty = max(top_y + 20, min(bottom - 2, ty))
        self._player_pos = (tx, ty)
        self._sync_controls()
        self._update_preview()

    def _reset_noita_pos(self):
        if self._player_pos is None:
            return
        self._player_pos = None
        self._sync_controls()
        self._update_preview()

    def _on_opt_change(self):
        if self._suppress_trace:
            return
        self._sync_controls()
        if hasattr(self, "pinfo"):
            self._queue_preview()

    def _sync_controls(self):
        state = "normal" if self.stats.get() else "disabled"
        for cb in self._stat_checks:
            cb.configure(state=state)
        is_scene = self.style.get() == "scene"
        self.theme_cb.configure(state="disabled" if is_scene else "readonly")
        self.theme_lbl.configure(fg="#5e566b" if is_scene else "#c9a0ff")
        if hasattr(self, "reset_noita_btn"):
            self.reset_noita_btn.configure(state="normal" if (is_scene and self._player_pos is not None) else "disabled")

    def _set_all_stats(self, val):
        self._suppress_trace = True
        try:
            if val and not self.stats.get():
                self.stats.set(True)
            for v in self.stat_vars.values():
                v.set(val)
        finally:
            self._suppress_trace = False
        self._on_opt_change()

    def _on_wand_search(self, ev):
        if ev.keysym in ("Up", "Down", "Left", "Right", "Return", "Escape", "Tab"):
            return
        q = self.wand_var.get().strip().lower()
        if not q:
            self.wand_cb["values"] = self._wand_labels
            return
        matches = [lb for lb in self._wand_labels if q in lb.lower()]
        self.wand_cb["values"] = matches if matches else self._wand_labels
        exact = self._wand_by_label.get(self.wand_var.get())
        if exact is not None and exact != self._selected_wand_key:
            self._selected_wand_key = exact
            self._update_wand_preview()
            self._on_opt_change()

    def _on_wand_selected(self, _ev=None):
        lbl = self.wand_var.get()
        key = self._wand_by_label.get(lbl)
        if key is not None:
            self._selected_wand_key = key
            self.wand_cb["values"] = self._wand_labels
            self._update_wand_preview()
            self._on_opt_change()

    def _on_wand_focus_out(self, _ev=None):
        lbl = self.wand_var.get()
        key = self._wand_by_label.get(lbl)
        if key is None:
            # Snap back to the active wand label if user typed a partial filter without picking
            cur_lbl = next((lb for k, lb in self.wands if k == self._selected_wand_key), self.wands[0][1])
            self.wand_var.set(cur_lbl)
            self.wand_cb["values"] = self._wand_labels
        elif key != self._selected_wand_key:
            self._selected_wand_key = key
            self._update_wand_preview()
            self._on_opt_change()

    def _update_wand_preview(self):
        if self._wand_preview_fn is None or not hasattr(self, "wcanvas"):
            return
        try:
            img = self._wand_preview_fn(self._selected_wand_key)
            if img is None:
                return
            w, h = int(self.wcanvas["width"]), int(self.wcanvas["height"])
            if img.width > w - 4 or img.height > h - 4:
                k = min((w - 4) / img.width, (h - 4) / img.height)
                img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.NEAREST)
            self._wand_photo = ImageTk.PhotoImage(img)
            self.wcanvas.delete("all")
            self.wcanvas.create_image(w // 2, h // 2, image=self._wand_photo)
        except Exception:
            pass

    def _options(self):
        label = self.theme.get()
        theme = next((k for k, lb in self.themes if lb == label), "cave")
        return {
            "style": self.style.get(), "time": self.time.get(), "ghosts": self.ghosts.get(),
            "stats": self.stats.get(), "scale": self.scale.get(), "theme": theme,
            "wand": self._selected_wand_key,
            "player_pos": self._player_pos,
            "stat_fields": {k for k, v in self.stat_vars.items() if v.get()},
            "panels": {k for k, v in self.show.items() if v.get()}, "badges": self.badges.get(),
        }

    @staticmethod
    def _render_key(opts):
        return (opts["style"], opts["time"], opts["ghosts"], opts["stats"], opts["theme"],
                opts.get("wand", "auto"), opts.get("player_pos"),
                frozenset(opts.get("stat_fields", ())),
                frozenset(opts["panels"]), opts["badges"])

    def _update_size_label(self):
        if self.cached_image is None or not hasattr(self, "pinfo"):
            return
        img = self.cached_image
        s = self.scale.get()
        self.pinfo.configure(text=f"Final size: {img.width * s} x {img.height * s} px "
                                  f"({img.width * s / 300:.1f} x {img.height * s / 300:.1f} in at 300 dpi)")

    def _queue_preview(self):
        if self._preview_job is not None:
            self.top.after_cancel(self._preview_job)
        self.pinfo.configure(text="Updating preview...")
        self._preview_job = self.top.after(180, self._update_preview)

    def _update_preview(self):
        """Render the 1x poster on a background thread and show it scaled to fit the preview box."""
        self._preview_job = None
        opts = self._options()
        rkey = self._render_key(opts)
        if rkey == self._cached_key and self.cached_image is not None:
            self._redraw_preview_canvas()
            self._update_size_label()
            return
        self._render_seq += 1
        seq = self._render_seq
        done = []

        def worker():
            try:
                img = self._preview_fn(opts)
                done.append((img, None))
            except Exception as e:
                done.append((None, e))

        def poll():
            if seq != self._render_seq or not self.top.winfo_exists():
                return
            if not done:
                self.top.after(20, poll)
                return
            img, err = done[0]
            if err is not None:
                self.pinfo.configure(text=f"Preview failed: {err}")
                return
            self.cached_image = img
            self._cached_key = rkey
            self._redraw_preview_canvas()
            self._update_size_label()

        threading.Thread(target=worker, daemon=True).start()
        self.top.after(20, poll)

    def _copy_clipboard(self):
        opts = self._options()
        img = self.cached_image if self._render_key(opts) == self._cached_key else self._preview_fn(opts)
        scaled = img.resize((img.width * opts["scale"], img.height * opts["scale"]), Image.NEAREST)
        ok, err = _copy_image_to_clipboard(scaled)
        if hasattr(self, "pinfo"):
            self.pinfo.configure(text="Copied poster to clipboard!" if ok else f"Copy failed: {err}")

    def _ok(self):
        opts = self._options()
        if self._render_key(opts) != self._cached_key:
            self.cached_image = None
        self.result = opts
        self.top.destroy()
