"""Cavern-themed tracker window, drawn with the player's own Noita graphics.

Dashboard layout: all four sections (pillars, perks, spells, enemies) are on
screen at once. The selected section gets the large area; the other three shrink
into previews beside it. Everything is scaled to fit the window, so nothing ever
needs scrolling. Pixel art uses whole-number scaling when close, otherwise a
sharp-pixel fractional scale.
"""
import os
import tkinter as tk
from datetime import date
from tkinter import filedialog

from PIL import Image, ImageDraw, ImageEnhance, ImageTk

import render as R
import save_stats
from pillar_data import PILLARS

PANEL_MIN, PANEL_MAX = 256, 320
ROW_H = 11
BTN_H = 17
CELL = 20
GAP = 2
MAIN_FRACTION = 0.68      # share of the content area given to the selected section
TABS = [("pillars", "Pillars"), ("perks", "Perks"), ("spells", "Spells"), ("enemies", "Enemies"),
        ("stats", "Stats")]
MISSING_TITLE = {"pillars": "Still to raise", "perks": "Never picked",
                 "spells": "Not seen yet", "enemies": "Not killed yet", "stats": "Biomes never reached"}
GROUP_COLORS = {
    "Projectile": (214, 110, 96), "Static projectile": (226, 160, 90), "Projectile modifier": (110, 160, 220),
    "Multicast": (190, 190, 120), "Material": (120, 200, 140), "Other": (170, 150, 200),
    "Utility": (140, 200, 210), "Passive": (200, 140, 180), "Perks": (233, 196, 106), "Creatures": (200, 120, 110),
}


def _ghost_icon(img):
    g = ImageEnhance.Brightness(img.convert("LA").convert("RGBA")).enhance(0.45)
    g.putalpha(img.getchannel("A").point(lambda v: v * 55 // 100))
    return g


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


class CavernApp:
    def __init__(self, root, assets, ctx, catalog=None):
        """ctx supplies: get_flags(), flags_dir(), save_dir(), choose_save(), refresh_from_disk()."""
        self.root = root
        self.a = assets
        self.ctx = ctx
        self.cat = catalog
        self.art = R.PieceArt(assets)
        old_gold = R.GOLD
        R.set_theme(assets, "wizard")
        self.LABEL_COLORS = {k: (R.GOLD if v == old_gold else v) for k, v in self.LABEL_COLORS.items()}
        self.ui = 1
        self.cw, self.ch = 1000, 800
        self.panel_w = PANEL_MIN
        self.panel_phys = 300
        self.panel_origin = (0, 0)
        self.tabs_origin = (8, 6)
        self._list_rect = (0, 0, 0, 0)
        self.tab = "pillars"
        self.hover = None        # ("piece", key) | ("row", n) | ("btn", name) | ("tab", name) | ("section", name)
        self.selected = None     # key of the pinned item
        self.scroll = 0
        self.message = ""
        self.boxes = {}          # key -> rect in screen pixels
        self.sections = {}       # section name -> rect in screen pixels
        self.buttons, self.tabs, self.rows = {}, {}, []
        self.missing = []
        self.progress = None
        self._scene_assets = None
        self._bg_cache = {}
        self._content_cache = {}
        self._ghost_cache = {}
        self._size = None
        self._resize_job = None

        root.title("Noita Heartthrob Tool")
        root.configure(bg="black")
        root.minsize(800, 560)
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
        self.canvas.bind("<Motion>", self.on_motion)
        self.canvas.bind("<Leave>", lambda e: self.set_hover(None))
        self.canvas.bind("<Button-1>", self.on_click)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", lambda e: setattr(self, "_selecting", False))
        self.canvas.bind("<Double-Button-1>", self.on_double)
        self.canvas.bind("<Button-3>", self.on_right_click)
        root.bind("<Control-c>", lambda e: self.copy_selection())
        root.bind("<Control-a>", lambda e: self.select_all())
        self.canvas.bind("<MouseWheel>", self.on_wheel)
        self.canvas.bind("<Configure>", self._on_configure)
        root.update_idletasks()
        self.reload()
        if self.cat is not None:   # build spawn heatmaps quietly in the background
            self._warm_queue = list(self.cat.spells) + list(self.cat.enemies)
            self.root.after(400, self._warm_heatmaps)

    def _warm_heatmaps(self):
        for _ in range(12):
            if not self._warm_queue:
                return
            self.cat.heat_map(self._warm_queue.pop())
        self.root.after(15, self._warm_heatmaps)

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

    def section_boxes(self):
        """Screen rectangles (x, y, w, h) for the selected section and the three previews."""
        u = self.ui
        top = self.tabs_origin[1] + (BTN_H + 2) * u + 6 * u
        left = 8
        right = self.cw - self.panel_phys - 6
        bottom = self.ch - 8
        W, H = right - left, bottom - top
        others = [k for k, _ in TABS if k != self.tab and (k == "pillars" or self.cat is not None)]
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
    def reload(self):
        self.flags = self.ctx.get_flags()
        save = self.ctx.save_dir()
        self.stats = save_stats.aggregate(save, self.a.enemy_name) if save else None
        self.unlocked = sum(1 for _n, _c, ps in PILLARS for p in ps if p[0] in self.flags)
        if self.cat is not None:
            from progress_data import Progress
            self.progress = Progress(self.cat, self.flags, save)
            import stats_view
            self.statsdata = stats_view.StatsData(self.cat, save)
        self._content_cache.clear()
        self._info_cache.clear()
        self._info_version += 1
        self._compute_missing()
        self.relayout(force=True)
        self.draw_static()
        self.draw_panel()

    def _tab_items(self, tab):
        if self.cat is None:
            return []
        return {"perks": self.cat.perks, "spells": self.cat.spells,
                "enemies": self.cat.enemies}.get(tab, [])

    def _compute_missing(self):
        if self.tab == "stats":
            names = self.statsdata.never if getattr(self, "statsdata", None) else []
            self.missing = [("stats", n) for n in names]
        elif self.tab == "pillars":
            self.missing = [("pillar", pi, i) for pi, (_n, _c, ps) in enumerate(PILLARS)
                            for i, p in enumerate(ps) if p[0] not in self.flags]
        else:
            items = self._tab_items(self.tab)
            self.missing = [(self.tab, n) for n, it in enumerate(items) if not self.progress.unlocked(it)]
        self.scroll = min(self.scroll, max(0, len(self.missing) - 1))

    def tab_count(self, tab):
        if tab == "pillars":
            return self.unlocked, R.TOTAL
        if tab == "stats":
            sd = getattr(self, "statsdata", None)
            return (sd.s["wins"], sd.s["runs"]) if sd else (0, 0)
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

    def _background(self, light_center):
        """Cavern backdrop at screen size (drawn in game pixels, then scaled)."""
        cw, ch = self.cw, self.ch
        key = (cw, ch, light_center)
        if key not in self._bg_cache:
            if len(self._bg_cache) > 8:
                self._bg_cache.clear()
            s = max(1.0, _nice_scale(ch / R.SCENE_H))
            W, H = max(1, int(cw / s)), max(1, int(ch / s))
            img, torches = R.draw_wizard_den(self.a, W, H)
            lx, ly = int(light_center[0] / s), int(light_center[1] / s)
            light = R.radial_light(W, H, lx, ly, max(300, W // 3), R.WIZARD_LIGHT, 0.45)
            img = R.add_light(img, light)
            for tx, ty in torches:      # soft glow around each ghostly torch
                img = R.add_light(img, R.radial_light(W, H, tx, ty, 70, R.GHOST_FLAME, 0.35))
            img = Image.composite(img, Image.new("RGBA", img.size, (0, 0, 0, 255)), R.vignette(W, H, 0.45))
            big = _scaled(img, s)
            if big.size != (cw, ch):
                big = big.resize((cw, ch), Image.NEAREST)
            self._bg_cache[key] = big
        return self._bg_cache[key].copy()

    def _grid_cell(self, item, ok):
        bg = self.cat.bg(item)
        icon = self.cat.icon(item)
        cell = Image.new("RGBA", (CELL, CELL))
        if bg is not None:
            cell.alpha_composite(bg if ok else ImageEnhance.Brightness(bg).enhance(0.35), (0, 0))
        if icon is not None:
            if not ok:
                g = self._ghost_cache.get(item.icon)
                if g is None:
                    g = self._ghost_cache[item.icon] = _ghost_icon(icon)
                icon = g
            cell.alpha_composite(icon, ((CELL - icon.width) // 2, (CELL - icon.height) // 2))
        return cell

    # ------------------------------------------------------------ section content
    def _pillars_content(self):
        """All six pillars on a transparent image (game pixels) plus piece rects."""
        if "pillars" not in self._content_cache:
            w = R.PILLARS_W + 20
            h = (max(len(p[2]) for p in PILLARS) + 1) * R.PIECE + R.LABEL_H + 8
            img = Image.new("RGBA", (w, h))
            boxes = R.draw_pillars(img, self.a, self.art, self.flags, 10, h - 2)
            self._content_cache["pillars"] = (img, {("pillar",) + k: v for k, v in boxes.items()})
        return self._content_cache["pillars"]

    def _stats_content(self, box_w, box_h):
        import stats_view
        max_w = stats_view.best_layout(box_w, box_h)
        key = ("stats", max_w)
        if key not in self._content_cache:
            self._content_cache[key] = (stats_view.render(self.a, self.cat, self.statsdata, max_w), {})
        return self._content_cache[key]

    def _grid_content(self, tab, per_row):
        key = (tab, per_row)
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
                    img.alpha_composite(self._grid_cell(items[n], self.progress.unlocked(items[n])), (cx, cy))
                    rects[(tab, n)] = (cx, cy, CELL, CELL)
                rows = (len(idxs) + per_row - 1) // per_row
                y += rows * (CELL + GAP) + (4 if headers else 0)
            self._content_cache[key] = (img, rects)
        return self._content_cache[key]

    def _fit_grid(self, tab, bw, bh):
        """Icons-per-row that lets the whole grid be drawn biggest inside bw x bh."""
        groups = _groups(self._tab_items(tab))
        n = len(self._tab_items(tab))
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
        img = self._background((mx + mw // 2, my + mh * 2 // 3))
        self.sections = {}
        self.boxes = {}
        title_h = 13 * u
        for name, (x, y, w, h) in boxes.items():
            focused = name == self.tab
            hot = False
            frame = R.nine_slice(self.a.frame_hi if (focused or hot) else self.a.frame,
                                 max(10, w // u), max(10, h // u))
            # see-through panels so the cavern shows: the pillars stand right in the cave,
            # the icon grids get a light tint for readability
            inner = 0 if name == "pillars" else 165
            frame.putalpha(frame.getchannel("A").point(lambda a, i=inner: i if 0 < a < 250 else a))
            img.alpha_composite(_scaled(frame, u), (x, y))
            got, tot = self.tab_count(name)
            label = dict(TABS)[name]
            strip = Image.new("RGBA", (max(10, w // u - 8), 12))
            f.draw(strip, (2, 1), label, R.GOLD if focused else R.PALE)
            v = f"{got} wins / {tot} runs" if name == "stats" else f"{got}/{tot}"
            f.draw(strip, (strip.width - f.width(v) - 2, 1), v,
                   R.GREEN if got == tot and tot and name != "stats" else R.PALE)
            hint = "click to expand"
            hx = (strip.width - f.width(hint)) // 2
            if not focused and hx > f.width(label) + 10 and hx + f.width(hint) + 10 < strip.width - f.width(v):
                f.draw(strip, (hx, 1), hint, R.DIM)
            img.alpha_composite(_scaled(strip, u), (x + 4 * u, y + 3 * u))
            # content area inside the frame
            ix, iy = x + 5 * u, y + title_h + 3 * u
            iw, ih = w - 10 * u, h - title_h - 8 * u
            if name == "pillars" and focused:
                # the big title over the pillars, as on the original pillar view
                t = Image.new("RGBA", (max(10, w // u), 34))
                R.draw_title(t, self.a, t.width // 2, 2, self.unlocked)
                tb = _scaled(t, u)
                img.alpha_composite(tb, (x, y + title_h))
                iy += tb.height
                ih -= tb.height
            if iw < 10 or ih < 10:
                continue
            if name == "pillars":
                content, rects = self._pillars_content()
                k = min(iw / content.width, ih / content.height)
            elif name == "stats":
                content, rects = self._stats_content(iw, ih)
                k = min(iw / content.width, ih / content.height)
            else:
                per_row, k = self._fit_grid(name, iw, ih)
                content, rects = self._grid_content(name, per_row)
            k = _nice_scale(k)
            pic = _scaled(content, k)
            ox = ix + (iw - pic.width) // 2
            oy = iy + (ih - pic.height) // 2 if name != "pillars" else iy + ih - pic.height
            img.alpha_composite(pic, (int(ox), int(oy)))
            self.sections[name] = (x, y, w, h)
            for key, (rx, ry, rw, rh) in rects.items():
                self.boxes[key] = (ox + rx * k, oy + ry * k, rw * k, rh * k)
        if not self.ctx.flags_dir():
            cx, cy = mx + mw // 2, my + mh // 2
            msg = Image.new("RGBA", (260, 34))
            R.draw_text_center(self.a.font_big, msg, 130, 0, "Save not found", R.RED)
            R.draw_text_center(f, msg, 130, 18, "Use 'Save folder' to pick your save00", R.PALE)
            big = _scaled(msg, u)
            img.alpha_composite(big, (cx - big.width // 2, cy - big.height // 2))
        self._draw_tabs(img)
        self._show(self.bg_item, img.convert("RGB"))   # opaque: fast for Tk

    def _draw_tabs(self, img):
        """Tab strip, drawn at the text scale in the top-left corner."""
        f = self.a.font
        self.tabs = {}
        avail = (self.cw - self.panel_phys) // self.ui - 10
        strip = Image.new("RGBA", (max(10, avail), BTN_H + 4))
        x = 0
        for key, label in TABS:
            if key != "pillars" and self.cat is None:
                continue
            got, tot = self.tab_count(key)
            text = label if key == "stats" else f"{label} {got}/{tot}"
            w = f.width(text) + 14
            active = key == self.tab
            frame = R.nine_slice(self.a.frame_hi if active else self.a.frame, w, BTN_H + 2)
            strip.alpha_composite(frame, (x, 0))
            col = R.GOLD if active else (R.GREEN if got == tot and tot and key != "stats" else R.PALE)
            f.draw(strip, (x + 7, 4), text, col)
            self.tabs[key] = (x, 0, w, BTN_H + 2)
            x += w + 4
        hint = "click a tab or a preview to expand it"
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
            return self.hover[1]
        if self.hover and self.hover[0] == "row" and self.hover[1] < len(self.missing):
            mk = self.missing[self.hover[1]]
            return None if mk[0] == "stats" else mk
        return self.selected

    def draw_panel(self):
        px, py, pw, ph = self.panel_rect()
        f = self.a.font
        img = R.panel(self.a, pw, ph)
        self._panel_img = img.copy()          # clean background, used under the details layer
        d = ImageDraw.Draw(img)
        self.buttons, self.rows = {}, []

        labels = [("save", "Save folder"), ("refresh", "Refresh"), ("poster", "Export poster")]
        bx = 8
        for key, text in labels:
            bw = f.width(text) + 12
            hot = self.hover == ("btn", key)
            frame = R.nine_slice(self.a.frame_hi if hot else self.a.frame, bw, BTN_H)
            img.alpha_composite(frame, (bx, 8))
            f.draw(img, (bx + 6, 11), text, R.GOLD if hot else R.PALE)
            self.buttons[key] = (bx, 8, bw, BTN_H)
            bx += bw + 4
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

        f.draw(img, (10, y), f"{MISSING_TITLE[self.tab]} ({len(self.missing)})", R.GOLD)
        visible = max(1, (ph - y - 22) // ROW_H)
        self._visible_rows = visible
        self.scroll = max(0, min(self.scroll, len(self.missing) - visible))
        if len(self.missing) > visible:
            hint = "scroll for more"
            f.draw(img, (pw - 10 - f.width(hint), y), hint, R.DIM)
        y += 14
        self._list_rect = (0, y - 2, pw, ph - y)
        if not self.missing:
            f.draw(img, (10, y), "Nothing left - all complete!", R.GREEN)
        for n in range(self.scroll, min(len(self.missing), self.scroll + visible)):
            mk = self.missing[n]
            if mk[0] == "pillar":
                _pname, color, pieces = PILLARS[mk[1]]
                name, col = pieces[mk[2]][2], R.hex_rgb(color)
            elif mk[0] == "stats":
                name, col = mk[1], (150, 110, 210)
            else:
                it = self.item_of(mk)
                name, col = it.name, GROUP_COLORS.get(it.group, R.PALE)
            hot = self.selected == mk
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
                elif key:
                    self._draw_item_info(img, key, 0, 0, w, h)
                elif self.tab == "pillars":
                    self._draw_chronicle(img, 0, 0, w, h)
                elif self.tab == "stats":
                    self._draw_stats_summary(img, 0, 0, w, h)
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
        f.draw(img, (tx, ty + 2), "Unlocked" if ok else "Missing", R.GREEN if ok else R.RED)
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
        from pillar_data import wiki_source
        from urllib.parse import unquote
        url, conf = wiki_source(flag)
        if url:
            page = unquote(url.rsplit("/", 1)[-1]).replace("_", " ")
            note = f"Source: wiki - {page}" + (" (details partly unclear)" if conf != "high" else "")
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
        f.draw(img, (x, y), f.fit(foot, w), R.DIM)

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
        y += 14
        sd = getattr(self, "statsdata", None)
        if not sd:
            return
        for label, value in sd.lines()[: (h - 20) // 11]:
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
        elif hk and hk in self.boxes and hk != self.selected:
            rect = self._box_rect(hk)
        if rect:
            self.canvas.coords(self.hl_item, *rect)
            self.canvas.itemconfigure(self.hl_item, outline="#c9a0ff")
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
            self.canvas.itemconfigure(self.row_hl, outline="#c9a0ff")
            self.canvas.tag_raise(self.row_hl)
        else:
            self.canvas.itemconfigure(self.row_hl, outline="")
        # hovered preview section
        sec = self.sections.get(self.hover[1]) if self.hover and self.hover[0] == "section" else None
        if sec:
            x, y, w, h = sec
            self.canvas.coords(self.sec_hl, x, y, x + w, y + h)
            self.canvas.itemconfigure(self.sec_hl, outline="#c9a0ff")
            self.canvas.tag_raise(self.sec_hl)
        else:
            self.canvas.itemconfigure(self.sec_hl, outline="")

    # ------------------------------------------------------------ input
    def _hit(self, ev):
        X, Y = self.canvas.canvasx(ev.x), self.canvas.canvasy(ev.y)
        inside = lambda p, b: b[0] <= p[0] < b[0] + b[2] and b[1] <= p[1] < b[1] + b[3]
        u = self.ui
        pp = ((X - self.panel_origin[0]) / u, (Y - self.panel_origin[1]) / u)
        for key, b in self.buttons.items():
            if inside(pp, b):
                return ("btn", key)
        for n, b in self.rows:
            if inside(pp, b):
                return ("row", n)
        tp = ((X - self.tabs_origin[0]) / u, (Y - self.tabs_origin[1]) / u)
        for key, b in self.tabs.items():
            if inside(tp, b):
                return ("tab", key)
        for key, b in self.boxes.items():
            if inside((X, Y), b):
                return ("piece", key)
        for name, b in self.sections.items():
            if name != self.tab and inside((X, Y), b):
                return ("section", name)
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

    def _process_motion(self):
        pos, self._motion_pending = self._motion_pending, None
        if pos is None:
            return

        class _Ev:
            pass
        ev = _Ev()
        ev.x, ev.y = pos
        h = self._hit(ev)
        if self.hover and self.hover[0] == "piece":
            key = self.hover[1]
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
        self.canvas.itemconfigure(self.tip_item, state="hidden")

    def switch_tab(self, tab, select=None):
        if tab != self.tab:
            self.tab = tab
            self.hover = None
            self.scroll = 0
            self._compute_missing()
            self.draw_static()
        self.selected = select
        self.draw_panel()

    def on_click(self, ev):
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
            self.message = ""
            if h[1] == "save":
                self.ctx.choose_save()
            elif h[1] == "refresh":
                self.ctx.refresh_from_disk()
                self.message = "Refreshed from save."
            elif h[1] == "poster":
                self.export_poster()
            self.reload()
            return
        elif h[0] == "row":
            if self.missing[h[1]][0] == "stats":
                return
            self.selected = self.missing[h[1]]
        else:
            key = h[1]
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

    def _flash_tip(self, text):
        """Brief confirmation next to the mouse pointer."""
        px, py = self.root.winfo_pointerxy()

        class _P:
            pass
        ev = _P()
        ev.x, ev.y = px - self.canvas.winfo_rootx(), py - self.canvas.winfo_rooty()
        self._show_tip(text, R.GREEN, ev)
        self.root.after(1200, self._hide_tip)

    def select_all(self):
        runs = self._runs()
        if runs:
            self._sel = [(0, 0), (len(runs) - 1, len(runs[-1][2]))]
            self._render_selection()

    def on_drag(self, ev):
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
            self._render_selection()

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
        try:
            menu.tk_popup(ev.x_root, ev.y_root)
        finally:
            menu.grab_release()

    def on_wheel(self, ev):
        step = -1 if ev.delta > 0 else 1
        limit = max(0, len(self.missing) - getattr(self, "_visible_rows", 5))
        self.scroll = max(0, min(limit, self.scroll + step * 3))
        self.hover = self._hit(ev)
        self.draw_panel()

    # ------------------------------------------------------------ poster
    def render_poster_image(self, opts):
        """The poster at 1x (game pixels) for the given dialog options."""
        import poster_extras as PX
        save = self.ctx.save_dir() or ""
        rows = save_stats.stat_lines(self.stats, self.unlocked, R.TOTAL) if opts["stats"] else None
        R.set_theme(self.a, "cave")
        try:
            theme = opts["theme"]
            if opts["style"] == "scene":
                import scene
                if self._scene_assets is None:
                    self._scene_assets = scene.SceneAssets(self.a)
                img = scene.render_scene(self.a, self._scene_assets, self.flags, save or None,
                                         opts["time"], ghosts=opts["ghosts"], stat_rows=rows,
                                         stats=self.stats, scale=1)
            else:
                img = R.render_poster(self.a, self.flags, rows or [],
                                      os.path.basename(save.rstrip("\\/")),
                                      scale=1, stats=self.stats if rows else None,
                                      backdrop=lambda w, h: PX.backdrop(self.a, theme, w, h))
            if opts["panels"] and self.cat is not None:
                panels = PX.render_panels(self.a, self.cat, self.progress, opts["panels"],
                                          opts["badges"], img.height, theme)
                img = PX.attach(img, panels)
            return img
        finally:
            R.set_theme(self.a, "wizard")

    def export_poster(self):
        import poster_extras as PX
        opts = PosterDialog(self.root, PX.theme_list(self.a), has_progress=self.cat is not None,
                            preview=self.render_poster_image).result
        if not opts:
            return
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Save achievement poster",
            defaultextension=".png", filetypes=[("PNG image", "*.png")],
            initialfile=f"noita_pillars_{date.today().isoformat()}.png")
        if not path:
            return
        self.root.config(cursor="watch")
        self.root.update()
        try:
            img = self.render_poster_image(opts)
            img = img.resize((img.width * opts["scale"], img.height * opts["scale"]), Image.NEAREST)
            img.convert("RGB").save(path, dpi=(300, 300))
            self.message = f"Poster saved ({img.width}x{img.height}): {os.path.basename(path)}"
        except Exception as e:  # keep the app alive and say what went wrong
            self.message = f"Poster failed: {e}"
        finally:
            self.root.config(cursor="")


class PosterDialog:
    """Small options dialog for the poster export."""

    PREVIEW_W, PREVIEW_H = 520, 560

    def __init__(self, parent, themes=(("cave", "Classic cave"),), has_progress=True, preview=None):
        self.result = None
        self.themes = list(themes)
        self._preview_fn = preview
        self._preview_job = None
        top = self.top = tk.Toplevel(parent)
        top.title("Export poster")
        top.configure(bg="#120c18", padx=16, pady=12)
        top.transient(parent)
        top.resizable(False, False)
        lab = dict(bg="#120c18", fg="#c9a0ff", font=("Segoe UI", 10, "bold"), anchor="w")
        opt = dict(bg="#120c18", fg="#dcd6c8", selectcolor="#3a2a4e", activebackground="#120c18",
                   activeforeground="#c9a0ff", font=("Segoe UI", 10), anchor="w")
        self.style = tk.StringVar(value="scene")
        self.time = tk.StringVar(value="Sunset")
        self.ghosts = tk.BooleanVar(value=False)
        self.stats = tk.BooleanVar(value=True)
        self.scale = tk.IntVar(value=4)
        self.theme = tk.StringVar(value=self.themes[0][1])
        self.show = {k: tk.BooleanVar(value=False) for k in ("perks", "spells", "enemies")}
        self.badges = tk.BooleanVar(value=True)
        r = 0
        tk.Label(top, text="Style", **lab).grid(row=r, column=0, sticky="w"); r += 1
        tk.Radiobutton(top, text="In-game scene: the pillars on the Giant Tree, with your character",
                       variable=self.style, value="scene", **opt).grid(row=r, column=0, columnspan=4, sticky="w"); r += 1
        tk.Radiobutton(top, text="Cavern chart: every piece in its slot, missing ones as ghosts",
                       variable=self.style, value="chart", **opt).grid(row=r, column=0, columnspan=4, sticky="w"); r += 1
        tk.Label(top, text="Time of day (scene)", **lab).grid(row=r, column=0, sticky="w", pady=(8, 0)); r += 1
        for k, t in enumerate(("Day", "Sunset", "Night", "Dawn")):
            tk.Radiobutton(top, text=t, variable=self.time, value=t, **opt).grid(row=r, column=k, sticky="w")
        r += 1
        tk.Checkbutton(top, text="Show missing pieces as ghosts (the game only shows earned ones)",
                       variable=self.ghosts, **opt).grid(row=r, column=0, columnspan=4, sticky="w", pady=(8, 0)); r += 1
        tk.Checkbutton(top, text="Include stats plaque", variable=self.stats, **opt).grid(
            row=r, column=0, columnspan=4, sticky="w"); r += 1
        tk.Label(top, text="Theme (backdrop and panels; the scene keeps its sky)", **lab).grid(
            row=r, column=0, columnspan=4, sticky="w", pady=(8, 0)); r += 1
        om = tk.OptionMenu(top, self.theme, *[label for _k, label in self.themes])
        om.configure(bg="#2a1c3a", fg="#dcd6c8", activebackground="#3a2a4e", activeforeground="#c9a0ff",
                     highlightthickness=0, font=("Segoe UI", 10), width=30, anchor="w")
        om["menu"].configure(bg="#1c1426", fg="#dcd6c8", activebackground="#3a2a4e", font=("Segoe UI", 10))
        om.grid(row=r, column=0, columnspan=4, sticky="w"); r += 1
        if has_progress:
            tk.Label(top, text="Add progress panels", **lab).grid(row=r, column=0, sticky="w", pady=(8, 0)); r += 1
            for k, (key, text) in enumerate((("perks", "Perks"), ("spells", "Spells"), ("enemies", "Creatures"))):
                tk.Checkbutton(top, text=text, variable=self.show[key], **opt).grid(row=r, column=k, sticky="w")
            r += 1
            tk.Checkbutton(top, text="Kill counts on creature icons", variable=self.badges, **opt).grid(
                row=r, column=0, columnspan=4, sticky="w"); r += 1
        tk.Label(top, text="Size (game pixels are scaled up by)", **lab).grid(row=r, column=0, sticky="w", pady=(8, 0)); r += 1
        for k, s in enumerate((2, 4, 6, 8)):
            tk.Radiobutton(top, text=f"{s}x", variable=self.scale, value=s, **opt).grid(row=r, column=k, sticky="w")
        r += 1
        if preview is not None:
            pv = tk.Frame(top, bg="#120c18")
            pv.grid(row=0, column=5, rowspan=r + 1, sticky="n", padx=(16, 0))
            tk.Label(pv, text="Preview", **lab).pack(anchor="w")
            self.pcanvas = tk.Canvas(pv, width=self.PREVIEW_W, height=self.PREVIEW_H, bg="#0a0710",
                                     highlightthickness=1, highlightbackground="#3a2a4e")
            self.pcanvas.pack()
            self.pinfo = tk.Label(pv, text="", bg="#120c18", fg="#8a7ca0", font=("Segoe UI", 9), anchor="w")
            self.pinfo.pack(anchor="w", fill="x")
            for var in [self.style, self.time, self.ghosts, self.stats, self.scale, self.theme,
                        self.badges, *self.show.values()]:
                var.trace_add("write", lambda *a: self._queue_preview())
            top.after(50, self._update_preview)
        bf = tk.Frame(top, bg="#120c18")
        bf.grid(row=r, column=0, columnspan=4, sticky="e", pady=(12, 0))
        tk.Button(bf, text="Cancel", command=top.destroy, width=10).pack(side="right", padx=(6, 0))
        tk.Button(bf, text="Export...", command=self._ok, width=10).pack(side="right")
        top.bind("<Escape>", lambda e: top.destroy())
        top.grab_set()
        parent.wait_window(top)

    def _options(self):
        label = self.theme.get()
        theme = next((k for k, lb in self.themes if lb == label), "cave")
        return {"style": self.style.get(), "time": self.time.get(), "ghosts": self.ghosts.get(),
                "stats": self.stats.get(), "scale": self.scale.get(), "theme": theme,
                "panels": {k for k, v in self.show.items() if v.get()}, "badges": self.badges.get()}

    def _queue_preview(self):
        if self._preview_job is not None:
            self.top.after_cancel(self._preview_job)
        self.pinfo.configure(text="Updating preview...")
        self._preview_job = self.top.after(250, self._update_preview)

    def _update_preview(self):
        """Render the poster with the current options and show it scaled to fit the preview box."""
        from PIL import ImageTk
        self._preview_job = None
        opts = self._options()
        try:
            img = self._preview_fn(opts)
        except Exception as e:   # show the problem instead of closing the dialog
            self.pinfo.configure(text=f"Preview failed: {e}")
            return
        k = min(self.PREVIEW_W / img.width, self.PREVIEW_H / img.height)
        thumb = img.convert("RGB").resize((max(1, int(img.width * k)), max(1, int(img.height * k))),
                                          Image.LANCZOS)
        self._thumb = ImageTk.PhotoImage(thumb)
        self.pcanvas.delete("all")
        self.pcanvas.create_image(self.PREVIEW_W // 2, self.PREVIEW_H // 2, image=self._thumb)
        s = opts["scale"]
        self.pinfo.configure(text=f"Final size: {img.width * s} x {img.height * s} px "
                                  f"({img.width * s / 300:.1f} x {img.height * s / 300:.1f} in at 300 dpi)")

    def _ok(self):
        label = self.theme.get()
        theme = next((k for k, lb in self.themes if lb == label), "cave")
        self.result = {"style": self.style.get(), "time": self.time.get(), "ghosts": self.ghosts.get(),
                       "stats": self.stats.get(), "scale": self.scale.get(), "theme": theme,
                       "panels": {k for k, v in self.show.items() if v.get()}, "badges": self.badges.get()}
        self.top.destroy()
