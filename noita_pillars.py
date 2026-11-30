"""Noita Heartthrob Tool: achievement pillars, perks, spells and enemies from a Noita save."""
import json
import os
import sys
import tkinter as tk
from tkinter import filedialog, ttk

from pillar_data import PILLARS
from noita_assets import find_proton_save_dir, load_assets
from cavern_app import CavernApp
from save_cache import save_signature

APP_NAME = "Noita Heartthrob Tool"
TOTAL = sum(len(p[2]) for p in PILLARS)
if os.name == "nt":
    _CFG_BASE = os.environ.get("APPDATA", os.path.expanduser("~"))
else:
    _CFG_BASE = os.environ.get("XDG_CONFIG_HOME", os.path.join(os.path.expanduser("~"), ".config"))
CONFIG_DIR = os.path.join(_CFG_BASE, "NoitaHeartthrobTool")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
OLD_CONFIG_PATH = os.path.join(_CFG_BASE, "NoitaPillarTracker", "config.json")   # before the rename

LOCKED_FILL = "#3a3a3a"
LOCKED_TEXT = "#8a8a8a"
BG = "#1e1e1e"
PANEL = "#262626"
FG = "#e6e6e6"


def default_save_dir():
    if os.name != "nt":
        proton = find_proton_save_dir()
        if proton:
            return proton
    return os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")),
                        "AppData", "LocalLow", "Nolla_Games_Noita", "save00")


def resolve_flags_dir(path):
    """Accept save00, save00/persistent, or save00/persistent/flags."""
    if not path:
        return None
    path = os.path.normpath(path)
    for cand in (os.path.join(path, "persistent", "flags"),
                 os.path.join(path, "flags"),
                 path):
        if os.path.isdir(cand) and os.path.basename(cand).lower() == "flags":
            return cand
    return None


def read_flags(flags_dir):
    try:
        return set(os.listdir(flags_dir))
    except OSError:
        return set()


def load_config():
    for path in (CONFIG_PATH, OLD_CONFIG_PATH):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return {}


def save_config(cfg):
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    except OSError:
        pass


def mix(hex_color, factor):
    """Lighten (factor>0) a #rrggbb colour toward white."""
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    r, g, b = (int(c + (255 - c) * factor) for c in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


class App(tk.Tk):
    TILE_W = 150
    TILE_H = 26
    GAP = 3
    COL_GAP = 14

    def __init__(self, initial_path=None):
        super().__init__()
        self.title(APP_NAME)
        self.configure(bg=BG)
        self.minsize(900, 600)
        self.cfg = load_config()
        self.flags = set()
        self.flags_dir = None
        self.selected = None
        self.tile_items = {}  # canvas item id -> (pillar idx, piece idx)

        self._build_ui()
        path = initial_path or self.cfg.get("save_dir") or default_save_dir()
        self.set_save_dir(path, remember=False)

    # ---------- UI ----------
    def _build_ui(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("TCheckbutton", background=BG, foreground=FG)
        style.configure("TButton", padding=4)

        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="Save folder:").pack(side="left")
        self.path_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.path_var, width=70).pack(side="left", padx=6, fill="x", expand=True)
        ttk.Button(top, text="Browse…", command=self.browse).pack(side="left")
        ttk.Button(top, text="Use path", command=lambda: self.set_save_dir(self.path_var.get())).pack(side="left", padx=4)
        ttk.Button(top, text="Auto-detect", command=lambda: self.set_save_dir(default_save_dir())).pack(side="left")
        ttk.Button(top, text="Refresh", command=self.refresh).pack(side="left", padx=4)

        self.status = tk.Label(self, text="", bg=BG, fg=FG, anchor="w",
                               font=("Segoe UI", 11, "bold"), padx=10)
        self.status.pack(fill="x")

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, padx=10, pady=6)

        # Pillars canvas (scrollable)
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True)
        self.canvas = tk.Canvas(left, bg=BG, highlightthickness=0)
        vs = ttk.Scrollbar(left, orient="vertical", command=self.canvas.yview)
        hs = ttk.Scrollbar(left, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        vs.pack(side="right", fill="y")
        hs.pack(side="bottom", fill="x")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.canvas.bind("<Button-4>", lambda e: self.canvas.yview_scroll(-1, "units"))
        self.canvas.bind("<Button-5>", lambda e: self.canvas.yview_scroll(1, "units"))

        # Right side: details + missing list
        right = tk.Frame(body, bg=PANEL, width=360)
        right.pack(side="right", fill="y", padx=(10, 0))
        right.pack_propagate(False)

        tk.Label(right, text="Details", bg=PANEL, fg=FG, font=("Segoe UI", 11, "bold"),
                 anchor="w").pack(fill="x", padx=8, pady=(8, 2))
        self.detail = tk.Text(right, height=11, wrap="word", bg="#2e2e2e", fg=FG,
                              relief="flat", font=("Segoe UI", 10), padx=6, pady=6)
        self.detail.pack(fill="x", padx=8)
        self.detail.tag_configure("title", font=("Segoe UI", 11, "bold"))
        self.detail.tag_configure("ok", foreground="#7fd67f", font=("Segoe UI", 10, "bold"))
        self.detail.tag_configure("no", foreground="#e08a8a", font=("Segoe UI", 10, "bold"))
        self.detail.tag_configure("dim", foreground="#9a9a9a")
        self.detail.configure(state="disabled")

        tk.Label(right, text="Missing pieces (click for how-to)", bg=PANEL, fg=FG,
                 font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x", padx=8, pady=(10, 2))
        lf = tk.Frame(right, bg=PANEL)
        lf.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.missing_list = tk.Listbox(lf, bg="#2e2e2e", fg=FG, relief="flat",
                                       selectbackground="#555", font=("Segoe UI", 10),
                                       activestyle="none")
        ms = ttk.Scrollbar(lf, orient="vertical", command=self.missing_list.yview)
        self.missing_list.configure(yscrollcommand=ms.set)
        ms.pack(side="right", fill="y")
        self.missing_list.pack(fill="both", expand=True)
        self.missing_list.bind("<<ListboxSelect>>", self.on_list_select)
        self.missing_index = []

        foot = tk.Label(self, bg=BG, fg="#888", anchor="w", padx=10, font=("Segoe UI", 9),
                        text="Pieces appear on the in-game pillars (above the Giant Tree) from your next new run. "
                             "Flag data read from <save>/persistent/flags. Hints paraphrased from the Noita wiki.")
        foot.pack(fill="x", pady=(0, 6))

    # ---------- data ----------
    def browse(self):
        start = self.path_var.get() if os.path.isdir(self.path_var.get()) else os.path.expanduser("~")
        d = filedialog.askdirectory(title="Select your Noita save folder (e.g. save00)", initialdir=start)
        if d:
            self.set_save_dir(d)

    def set_save_dir(self, path, remember=True):
        self.path_var.set(os.path.normpath(path) if path else "")
        self.flags_dir = resolve_flags_dir(path)
        if self.flags_dir and remember:
            self.cfg["save_dir"] = os.path.normpath(path)
            save_config(self.cfg)
        self.refresh()

    def refresh(self):
        if self.flags_dir:
            self.flags = read_flags(self.flags_dir)
        else:
            self.flags = set()
        self.draw()
        self.fill_missing()
        if self.selected:
            self.show_detail(*self.selected)
        else:
            self.show_intro()

    def is_unlocked(self, flag):
        return flag in self.flags

    # ---------- drawing ----------
    def draw(self):
        c = self.canvas
        c.delete("all")
        self.tile_items.clear()
        got_total = 0
        max_len = max(len(p[2]) for p in PILLARS)
        header_h = 46
        base_y = header_h + max_len * (self.TILE_H + self.GAP) + 10

        for pi, (pname, color, pieces) in enumerate(PILLARS):
            x0 = 10 + pi * (self.TILE_W + self.COL_GAP)
            got = sum(1 for p in pieces if self.is_unlocked(p[0]))
            got_total += got
            c.create_text(x0 + self.TILE_W / 2, 14, text=pname, fill=color,
                          font=("Segoe UI", 10, "bold"), width=self.TILE_W)
            c.create_text(x0 + self.TILE_W / 2, 34, text=f"{got} / {len(pieces)}",
                          fill=FG if got < len(pieces) else "#7fd67f", font=("Segoe UI", 9))
            # base of the pillar
            c.create_rectangle(x0 - 4, base_y, x0 + self.TILE_W + 4, base_y + 10,
                               fill="#555", outline="")
            for i, (flag, label, _name, _how) in enumerate(pieces):
                y1 = base_y - i * (self.TILE_H + self.GAP)  # bottom to top
                y0 = y1 - self.TILE_H
                ok = self.is_unlocked(flag)
                fill = color if ok else LOCKED_FILL
                outline = mix(color, 0.4) if ok else "#4a4a4a"
                tfill = "#ffffff" if ok else LOCKED_TEXT
                rect = c.create_rectangle(x0, y0, x0 + self.TILE_W, y1, fill=fill,
                                          outline=outline, width=1)
                mark = "✓ " if ok else "· "
                txt = c.create_text(x0 + 6, (y0 + y1) / 2, text=mark + label, anchor="w",
                                    fill=tfill, font=("Segoe UI", 9, "bold" if ok else "normal"))
                for item in (rect, txt):
                    self.tile_items[item] = (pi, i)
                    c.tag_bind(item, "<Button-1>", lambda e, a=pi, b=i: self.select(a, b))
                    c.tag_bind(item, "<Enter>", lambda e: c.configure(cursor="hand2"))
                    c.tag_bind(item, "<Leave>", lambda e: c.configure(cursor=""))
                if self.selected == (pi, i):
                    c.create_rectangle(x0 - 2, y0 - 2, x0 + self.TILE_W + 2, y1 + 2,
                                       outline="#ffffff", width=2)

        width = 10 + len(PILLARS) * (self.TILE_W + self.COL_GAP)
        c.configure(scrollregion=(0, 0, width, base_y + 20))

        if not self.flags_dir:
            self.status.configure(
                text="Save folder not found. Use Browse… to pick your Noita save folder "
                     "(…\\Nolla_Games_Noita\\save00).", fg="#e0b060")
        else:
            self.status.configure(text=f"{got_total} / {TOTAL} pillar pieces unlocked   "
                                       f"({TOTAL - got_total} missing)", fg=FG)

    def fill_missing(self):
        self.missing_list.delete(0, "end")
        self.missing_index = []
        for pi, (pname, _c, pieces) in enumerate(PILLARS):
            for i, (flag, _label, name, _how) in enumerate(pieces):
                if not self.is_unlocked(flag):
                    self.missing_list.insert("end", f"{pname}: {name}")
                    self.missing_index.append((pi, i))

    def on_list_select(self, _e):
        sel = self.missing_list.curselection()
        if sel:
            self.select(*self.missing_index[sel[0]], from_list=True)

    def select(self, pi, i, from_list=False):
        self.selected = (pi, i)
        self.draw()
        self.show_detail(pi, i)

    def _write_detail(self, chunks):
        d = self.detail
        d.configure(state="normal")
        d.delete("1.0", "end")
        for text, tag in chunks:
            d.insert("end", text, tag)
        d.configure(state="disabled")

    def show_intro(self):
        self._write_detail([
            ("Click any piece to see what it is and how to unlock it.\n\n", "title"),
            ("Coloured pieces are unlocked. Grey pieces are still missing.", "dim"),
        ])

    def show_detail(self, pi, i):
        pname, _c, pieces = PILLARS[pi]
        flag, _label, name, how = pieces[i]
        ok = self.is_unlocked(flag)
        self._write_detail([
            (name + "\n", "title"),
            (f"Pillar: {pname}  (piece {i + 1} from the bottom)\n", "dim"),
            ("UNLOCKED\n\n" if ok else "MISSING\n\n", "ok" if ok else "no"),
            ("How to get it: " if not ok else "How it's earned: ", "title"),
            (how + "\n\n", None),
            (f"Save flag: {flag}", "dim"),
        ])


class SaveContext:
    """Save-folder state shared with the cavern view."""

    def __init__(self, root, cfg, initial_path):
        self.root = root
        self.cfg = cfg
        self._save = None
        self._flags_dir = None
        self.flags = set()
        self.set_path(initial_path or cfg.get("save_dir") or default_save_dir(), remember=False)

    def set_path(self, path, remember=True):
        self._save = os.path.normpath(path) if path else None
        self._flags_dir = resolve_flags_dir(path)
        if self._flags_dir and remember:
            self.cfg["save_dir"] = self._save
            save_config(self.cfg)
        self.refresh_from_disk()

    def refresh_from_disk(self):
        self.flags = read_flags(self._flags_dir) if self._flags_dir else set()

    def signature(self):
        return save_signature(self.save_dir(), self._flags_dir)

    def save_cfg(self):
        save_config(self.cfg)

    def cache_path(self):
        return os.path.join(CONFIG_DIR, "session_cache.json")

    def get_flags(self):
        return self.flags

    def flags_dir(self):
        return self._flags_dir

    def save_dir(self):
        if not self._flags_dir:
            return None
        # save root = parent of persistent/flags
        return os.path.dirname(os.path.dirname(self._flags_dir))

    def choose_save(self):
        start = self._save if self._save and os.path.isdir(self._save) else os.path.expanduser("~")
        d = filedialog.askdirectory(parent=self.root, title="Select your Noita save folder (e.g. save00)",
                                    initialdir=start)
        if d:
            self.set_path(d)


def _set_window_icon(root, assets):
    """Title-bar / taskbar icon: Haavoittajamestari (wizard_hearty) from the Noita install."""
    try:
        from PIL import Image, ImageTk
        ic = assets.wak.image("data/ui_gfx/animal_icons/wizard_hearty.png")
        ic = ic.crop(ic.getbbox())
        side = max(ic.size) + 2
        sq = Image.new("RGBA", (side, side))
        sq.alpha_composite(ic, ((side - ic.width) // 2, (side - ic.height) // 2))
        photos = [ImageTk.PhotoImage(sq.resize((s, s), Image.NEAREST)) for s in (64, 32, 16)]
        root.iconphoto(True, *photos)
        root._icon_photos = photos      # keep references alive
    except Exception:
        pass


def _enable_dpi_awareness():
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def main():
    _enable_dpi_awareness()
    initial = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else None
    simple = "--simple" in sys.argv
    cfg = load_config()
    assets, err = (None, "simple view requested") if simple else load_assets(cfg.get("noita_install"))
    if assets is None:
        app = App(initial)
        app.title(f"{APP_NAME} (simple view: {err})")
        app.mainloop()
        return

    root = tk.Tk()
    _set_window_icon(root, assets)
    ctx = SaveContext(root, cfg, initial)
    try:
        from progress_data import Catalog
        catalog = Catalog(assets.install, wak=assets.wak, translations=assets.translations)
    except Exception:  # perks/spells/enemies tabs are optional; the pillars still work
        catalog = None
    view = CavernApp(root, assets, ctx, catalog)
    last = [ctx.signature()]

    def poll():
        sig = ctx.signature()
        if sig != last[0]:
            last[0] = sig
            view.reload_async(message="Save changed - updated.")
        root.after(4000, poll)

    def on_close():
        view.persist_state()
        assets.close()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(4000, poll)
    root.mainloop()


if __name__ == "__main__":
    main()
