# Bonsai — Minecraft world editor & pruner

Bonsai is a world editor and pruner for Minecraft: Java Edition. It is built and tested for **26.3**
(data version 5023) and still opens older worlds, back to before 1.13.

Run `dist/Bonsai.exe`. It needs no installation and no Python. Windows SmartScreen may warn about an
unsigned app the first time; choose **More info → Run anyway**.

## Layout

* **Worlds panel (left).** A switcher lists every Minecraft installation found, one entry per game
  version, with the most recently played selected by default. Below it is a filter and the worlds of
  that installation. Click a world to open it. Use **+** to add any folder: a saves folder, a game
  folder, an instance, a server folder, or a single world.
* **Tabs.**

  | Tab | What it does |
  |---|---|
  | **Map** | The workspace. It shows the world in four views: terrain, time spent (InhabitedTime), generation status, or last saved. **Y ≤** gives a cave or Nether view. On the right are **Selection** (click or drag chunks, select by rule, delete, keep only) and **Prune**. Prune results are drawn in red on the map before anything is deleted, and its "only inside / protect the selection" options work on what you see. |
  | **NBT** | Edits every tag of level.dat, data files, players and any chunk, or any `.dat` / `.nbt` / `.mca` file. Supports every tag type, type-checked editing, add / rename / delete / duplicate / reorder, changing a tag's type, SNBT copy and paste, editing a subtree as SNBT text, search, and undo / redo. |
  | **Players** | Game mode, health, food, XP, position, abilities, inventory, armour, off-hand and ender chest. |
  | **World settings** | Name, game mode, difficulty, hardcore, cheats, seed, spawn, day clocks, weather and every game rule. |
  | **Tools** | Entity cleaner, block statistics, biome set / replace, block replace, and removal of empty region files. Each works on a whole dimension or on the map selection. |
  | **Backups** | Lists the world's backups, with Restore, Delete, Back up now and retention settings. |
  | **Info** | World details and storage per dimension. |

## Backups

Before **every** change (pruning, deleting chunks, saving an NBT file, player, settings or any tool),
Bonsai zips the whole world into `Documents\Bonsai Backups\<world> [id]\`. Region files are stored
uncompressed inside the zip, so a backup takes about as long as copying the folder. By default the
newest 10 automatic backups per world are kept; manual ones are never deleted. Restoring zips the
current state first, checks the backup, then swaps the files. Nothing is ever left in your saves folder.

## Formats

* 26.1+ folder layout (`dimensions/`, `players/`, namespaced `data/minecraft/*.dat`) and the older
  layout (`region/`, `DIM-1`, `DIM1`, `playerdata/`).
* The 26.3 block-state palette (data version 5009+) and the older one. Edits keep each chunk's format.
* Chunks from 1.18+, 1.13–1.17 (including the pre-1.16 packing) and pre-1.13 (numeric ids) all render on
  the map and count in block statistics. The entity cleaner also finds entities still stored in
  pre-1.17 chunks. Block and biome replacement change 1.18+ chunks only, and report any older chunks
  they skip.
* Region files with GZip, Zlib, uncompressed or LZ4 chunks, plus oversized `.mcc` chunks.
* Installations: the official launcher (including custom game folders set in its profiles, and the
  Microsoft Store copy), Prism, MultiMC, PolyMC, CurseForge, Modrinth, ATLauncher, GDLauncher, and
  launchers that share `.minecraft` (TLauncher, SKLauncher, Lunar).

## Safety

* Nothing is written while Minecraft has the world open (detected through `session.lock`).
* Prune plans are refused if the world changed after the analysis.
* Only one change runs at a time.
* Files are written to a temporary file and then swapped in.
* Unchanged chunks are copied byte-for-byte.
* Background workers stop when Bonsai closes, even if it crashes.

## Building from source

```
python -m bonsai                                    # run from source (Python 3.13, requirements.txt)
python -m pytest tests                              # tests; set BONSAI_TEST_WORLDS to also test real worlds
powershell -ExecutionPolicy Bypass -File build.ps1  # build dist\Bonsai.exe
```
