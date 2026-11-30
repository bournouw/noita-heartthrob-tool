# Noita Heartthrob Tool

A companion app for [Noita](https://noitagame.com/) that reads your save and shows your progress: the
achievement pillars, every perk, spell and creature, and an interactive stats dashboard of your runs. It can
also export shareable posters of your pillars and stats.

Everything is drawn with the art from **your own Noita install**. The repository and the pre-built `.exe`
contain **no game files** — graphics, fonts and game data are read from your install's `data/data.wak` each
time the app starts. The app is strictly **read-only** on your save and game files.

---

## Install & Run

### Option 1: Download the Windows `.exe` (recommended)

No Python installation required. A fresh single-file `.exe` is built automatically on every push to `main`:

1. Download **[NoitaHeartthrobTool.exe](https://github.com/bournouw/noita-heartthrob-tool/releases/latest/download/NoitaHeartthrobTool.exe)** (or browse [Releases](https://github.com/bournouw/noita-heartthrob-tool/releases/latest) for checksums).
2. Double-click `NoitaHeartthrobTool.exe` to launch.
   - Because the `.exe` is unsigned, Windows SmartScreen may show a warning — click **More info → Run anyway**.

### Option 2: Run from source (Windows, Linux / Steam Deck)

Requires **Python 3.10+** (with Tkinter included) and [Pillow](https://python-pillow.org/).

**Windows (PowerShell):**
```powershell
git clone https://github.com/bournouw/noita-heartthrob-tool.git
cd noita-heartthrob-tool
pip install -r requirements.txt
python noita_pillars.py
```

**Linux / Steam Deck:**
```bash
git clone https://github.com/bournouw/noita-heartthrob-tool.git
cd noita-heartthrob-tool
python3 -m pip install -r requirements.txt
python3 noita_pillars.py
```
*(On Debian/Ubuntu/SteamOS, make sure Tk is installed, e.g. `sudo apt install python3-tk`.)*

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
  - wand ghosts' wands and **current run** overview: HP, gold, world seed, Fungal Shifts, NG+/gods status,
    transformation & Halo progress, perks, and full wand stats (hover/click wands or perks to inspect).
- **Search, filtering & shortcuts:**
  - `Ctrl+F` or `/` to filter by name, ID, description, or biome; `Ctrl+M` for missing-only;
  - `1`–`5` switch tabs, `F5`/`Ctrl+R` refresh, `↑`/`↓` step through missing items, `Esc` clears search/pin;
  - `W` or right-click details to open the entry on **noita.wiki.gg** (or open your active seed in **Noitool**).
- **Selectable text:** pin an entry, then drag, double-click or right-click its details to copy them.
- **Poster export** with background live preview & clipboard copy:
  - styles: **in-game scene** (pillars on the Giant Tree with your character & wand), **cavern chart**, or
    **stats dashboard**;
  - 21 backdrop themes taken from the game's biomes;
  - optional perk, spell and creature panels, with kill counts on creatures;
  - sizes up to 8x at 300 dpi, or one-click **Copy image** to clipboard.
- **Auto-refresh:** watches your save in the background and updates automatically when progress or your active
  run changes.

## Requirements & Save Detection

- **Noita installed:** Steam libraries (Windows, Linux, Steam Deck) and common GOG paths are detected
  automatically. Without an install, the app falls back to the `--simple` text view.
- **Save folder:** auto-detected at `%USERPROFILE%\AppData\LocalLow\Nolla_Games_Noita\save00` on Windows, or
  the Steam Proton prefix (`compatdata/881100/.../save00`) on Linux/Steam Deck. You can pick any save folder
  inside the app.

## How it reads progress

| What | Source in the save / game data |
|---|---|
| Pillar pieces | `persistent/flags/<flag>` (order from `data/scripts/biomes/mountain_tree.lua`) |
| Spells seen | `persistent/flags/action_<id>` (list from `data/scripts/gun/gun_actions.lua`) |
| Perks picked | `persistent/flags/perk_picked_<id>` (list from `data/scripts/perks/perk_list.lua`) |
| Creatures killed | `stats/stats_<creature>.xml` and `stats/sessions/*_kills.xml` (`data/ui_gfx/animal_icons/_list.txt`) |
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
