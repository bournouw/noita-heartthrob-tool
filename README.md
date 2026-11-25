# Noita Heartthrob Tool

A Windows companion app for [Noita](https://noitagame.com/) that reads your save and shows your progress:
the achievement pillars, every perk, spell and creature, and a stats dashboard of your runs. It can also
export shareable posters of your pillars.

Everything is drawn with the art from **your own Noita install**. The repository and the app contain no
game files. Graphics, fonts and game data are read from your install's `data/data.wak` each time the app
starts.

## Features

- **Pillars:** all 76 achievement-pillar pieces, lit or ghosted. Click any piece for step-by-step unlock
  instructions, adapted from the Noita Wiki.
- **Perks, Spells, Creatures:** the game's own icons, in the game's own list order. Missing entries are greyed out.
  - Spells: where to find them (spawn tiers and the biomes whose wands carry them). Special spells, such as
    boss drops, chests, puzzles, the Kantele and Huilu notes and secrets, get specific "how to get it" notes.
  - Perks: where they're offered, and whether they stack.
  - Creatures: HP, the biomes that spawn them, and a damage table with the game's damage-type icons (weak,
    resists, immune, heals).
  - A **spawn heatmap** of the world for every spell and creature. Hover it to see each area's name and odds.
- **Stats dashboard:**
  - wins, win rate and fastest win;
  - runs, deaths and wins per month;
  - a map of where you died;
  - biomes reached;
  - creature records;
  - orbs collected per world;
  - your wand ghosts' wands;
  - the current run's wands, perks, HP and gold.
- **Everything on screen at once:** the selected section is large and the others shrink into previews. The
  window scales to any resolution, keeping the pixel art crisp.
- **Selectable text:** pin an entry, then drag, double-click or right-click its details to copy them.
- **Poster export** with a live preview:
  - styles: an in-game scene (the pillars on the Giant Tree, with your character and wand), or a cavern chart;
  - 21 backdrop themes taken from the game's biomes;
  - optional perk, spell and creature panels, with kill counts on creatures;
  - sizes up to 8x, saved at 300 dpi.
- The app updates on its own when your save changes.

## Requirements

- Windows 10 or 11.
- Noita installed. Steam is found automatically, including extra Steam libraries, and common GOG paths are
  checked. Without an install the app falls back to a plain, text-based view.
- Your save is read from `%USERPROFILE%\AppData\LocalLow\Nolla_Games_Noita\save00`. You can pick another
  folder in the app.

The app only **reads** your save and game files. It never writes to them.

## Run from source

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python noita_pillars.py
```

Options: pass a save folder as the first argument, or use `--simple` for the plain view.

## Build the single-file .exe

```powershell
.venv\Scripts\python make_icon.py
.venv\Scripts\python -m PyInstaller --noconfirm --onefile --windowed --name NoitaHeartthrobTool --icon app_icon.ico noita_pillars.py
```

`make_icon.py` builds the app icon (Haavoittajamestari) from your own install. The result is
`dist\NoitaHeartthrobTool.exe`.

## How it reads progress

| What | Source in the save / game data |
|---|---|
| Pillar pieces | `persistent/flags/<flag>`. The flags and their order come from `data/scripts/biomes/mountain_tree.lua` |
| Spells seen | `persistent/flags/action_<id>`; list from `data/scripts/gun/gun_actions.lua` |
| Perks picked | `persistent/flags/perk_picked_<id>`; list from `data/scripts/perks/perk_list.lua` |
| Creatures killed | `stats/stats_<creature>.xml` and `stats/sessions/*_kills.xml`; list from `data/ui_gfx/animal_icons/_list.txt` |
| Run history | `stats/sessions/*_stats.xml` (a run that visited The Work (End) counts as a win) |
| Orbs, wand ghosts, current run | `persistent/orbs_new`, `persistent/bones_new`, `player.xml`, `world_state.xml` |

Lifetime totals in the encrypted `_stats.salakieli` are not read. Some kill counts, such as Houre's, can
therefore differ a little from the in-game progress screen.

## Credits

- **Noita** is made by [Nolla Games](https://nollagames.com/). All game art, data and names belong to them,
  and this is an unofficial fan tool.
- Unlock instructions in `pillar_wiki.py` and `spell_wiki.py` are adapted from the
  [Noita Wiki](https://noita.wiki.gg). They are used under its Creative Commons Attribution-ShareAlike content
  license, and each entry names the wiki page it came from.

## License

Source code: MIT (see [LICENSE](LICENSE)). The wiki-derived text keeps the wiki's license.
