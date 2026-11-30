<p align="center">
  <img src="docs/banner.png" alt="Noita Heartthrob Tool" width="880" />
</p>

<h1 align="center">Noita Heartthrob Tool</h1>

<p align="center">
  A Windows companion app for <a href="https://noitagame.com/">Noita</a> that reads your save and tracks your
  achievement pillars, perks, spells, creatures, and run stats — with 24 animated biome themes and shareable poster exports.
</p>

Everything in the app is drawn with the art from **your own Noita install**. The repository and pre-built `.exe`
contain **no game files** — graphics, fonts and game data are read from your install's `data/data.wak` each
time the app starts. The app is strictly **read-only** on your save and game files.

---

## Screenshots

### Pillars & Progress Dashboard
![Pillars Dashboard](docs/screenshots/pillars-dashboard.png)

### Interactive Stats Dashboard & Scrollable Ghost Wands
![Stats Dashboard](docs/screenshots/stats-dashboard.png)

### 24 Animated Biome Themes
![Animated Biome Themes](docs/screenshots/themes-gallery.png)

### In-Game Giant Tree Poster Export
<p align="center">
  <img src="docs/screenshots/poster-scene.png" alt="In-Game Giant Tree Poster Export" width="760" />
</p>

---

## Install & Run

### Option 1: Download the Windows `.exe` (recommended)

No Python installation required. A fresh single-file `.exe` is built automatically on every push to `main`:

1. Download **[NoitaHeartthrobTool.exe](https://github.com/bournouw/noita-heartthrob-tool/releases/latest/download/NoitaHeartthrobTool.exe)** (or browse [Releases](https://github.com/bournouw/noita-heartthrob-tool/releases/latest) for checksums).
2. Double-click `NoitaHeartthrobTool.exe` to launch.
   - Because the `.exe` is unsigned, Windows SmartScreen may show a warning — click **More info → Run anyway**.

### Option 2: Run from source (Windows)

Requires **Python 3.10+** (with Tkinter included) and [Pillow](https://python-pillow.org/).

```powershell
git clone https://github.com/bournouw/noita-heartthrob-tool.git
cd noita-heartthrob-tool
pip install -r requirements.txt
python noita_pillars.py
```

**CLI options:**
- Pass a save folder as the first argument: `python noita_pillars.py "C:\path\to\save00"`
- Use `--simple` for a plain, text-based view without loading Noita game art.

### Build your own `.exe` locally (optional)

If you want to build the `.exe` yourself (or embed the Haavoittajamestari icon from your own Noita install):

```powershell
python -m pip install -r requirements.txt pyinstaller
python make_icon.py
python -m PyInstaller --noconfirm --onefile --windowed --name NoitaHeartthrobTool --icon app_icon.ico noita_pillars.py
```

Output: `dist\NoitaHeartthrobTool.exe`.

---

## Features

- **Pillars:** all 76 achievement-pillar pieces, lit or ghosted. Click any piece for step-by-step unlock
  instructions adapted from the Noita Wiki.
- **Perks, Spells, Creatures:** the game's own icons, in the game's own list order. Missing entries are greyed out.
  - **Spells:** spawn tiers, biomes whose wands carry them, and specific "how to get it" notes for boss drops,
    chests, puzzles, Kantele/Huilu notes and secrets.
  - **Perks:** where they're offered and whether they stack.
  - **Creatures:** HP, spawn biomes, and a damage table with the game's damage-type icons (weak, resists,
    immune, heals).
  - **Spawn heatmap:** world map for every spell and creature — hover any area to see its name and odds.
- **Interactive Stats dashboard:**
  - wins (including Mountain Altar endings), win rate, fastest win, and streaks;
  - runs, deaths and wins per month (hover bars for exact totals);
  - world death map (hover chunks for biome, death count, and top killer);
  - biomes reached and never reached;
  - creature records and polymorph deaths;
  - orbs collected per world;
  - scrollable **Ghost Wands** (scroll or drag through every wand in `persistent/bones_new`, expanded in full on posters)
    and **current run** overview: HP, gold, world seed, Fungal Shifts, NG+/gods status, transformation & Halo
    progress, perks, and full wand stats (hover/click wands or perks to inspect).
- **Animated Biome Themes (`Themes` tab):**
  - 24 themes built from Noita's own biomes (Wizards' Den with flickering ghostly torches, Snowy Depths, Fungal
    Caverns, Underground Jungle, The Vault, Volcanic Lake, Magical Temple, Pyramid, Cloudscape, and more);
  - matching tinted UI frames, accent palettes, and toggleable live biome particle animations.
- **Search, filtering & shortcuts:**
  - `Ctrl+F` or `/` to filter by name, ID, description, or biome; `Ctrl+M` for locked-only;
  - `1`–`6` switch tabs, `F5`/`Ctrl+R` refresh, `↑`/`↓` step through locked items, `Esc` clears search/pin;
  - `W` or right-click details to open the entry on **noita.wiki.gg** (or open your active seed in **Noitool**).
- **Selectable text:** pin an entry, then drag, double-click or right-click its details to copy them.
- **Poster export** with resizable live preview & clipboard copy:
  - styles: **in-game scene** (faithful Giant Tree crown with `tree_background`, stone hand & Music Machine,
    explosive spores, bird's nest eggs, Day/Sunset/Night/Dawn skies, and your Noita), **cavern chart**, or
    **stats dashboard**;
  - **wand picker** with live sprite preview across all 1,000+ game wands (current save wand, no wand, unique/special
    wands, and procedural wands) plus **click-and-drag Noita placement** directly in the preview;
  - **per-stat checkboxes** for every plaque stat and section, plus optional **Perks**, **Spells**, **Creatures**
    (with kill counts), and **Stats dashboard** panels;
  - 24 biome backdrop themes (for Cavern chart & Stats dashboard), Heart Mage bottom-left watermark, sizes up to
    8x at 300 dpi, or one-click **Copy image** to clipboard.
- **Auto-refresh:** watches your save in the background and updates automatically when progress or your active
  run changes.

## Requirements & Save Detection

- **Windows & Noita installed:** Steam libraries and common GOG paths are detected automatically. Without an
  install, the app falls back to the `--simple` text view.
- **Save folder:** auto-detected at `%USERPROFILE%\AppData\LocalLow\Nolla_Games_Noita\save00`. You can pick any
  save folder inside the app.

## How it reads progress

| What | Source in the save / game data |
|---|---|
| Pillar pieces | `persistent/flags/<flag>` (order from `data/scripts/biomes/mountain_tree.lua`) |
| Spells unlocked | `persistent/flags/action_<id>` (list from `data/scripts/gun/gun_actions.lua`) |
| Perks unlocked | `persistent/flags/perk_picked_<id>` (list from `data/scripts/perks/perk_list.lua`) |
| Creatures unlocked | `stats/stats_<creature>.xml` and `stats/sessions/*_kills.xml` (`data/ui_gfx/animal_icons/_list.txt`) |
| Run history | `stats/sessions/*_stats.xml` (Victory Room and Mountain Altar/Midas endings count as wins) |
| Orbs, wand ghosts, current run | `persistent/orbs_new`, `persistent/bones_new`, `player.xml`, `world_state.xml`, `world/.stream_info` |

Lifetime totals in the encrypted `_stats.salakieli` are not read. Some kill counts, such as Houre's, can
therefore differ slightly from the in-game progress screen.

## Credits

- **Noita** is made by [Nolla Games](https://nollagames.com/). All game art, data and names belong to them,
  and this is an unofficial fan tool.
- Unlock instructions in `pillar_wiki.py` and `spell_wiki.py` are adapted from the
  [Noita Wiki](https://noita.wiki.gg) under its Creative Commons Attribution-ShareAlike license, and each entry
  names the wiki page it came from.

## License

Source code: MIT (see [LICENSE](LICENSE)). The wiki-derived text keeps the wiki's license.
