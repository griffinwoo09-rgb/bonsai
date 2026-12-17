# Bonsai — Minecraft world editor & pruner

Bonsai shrinks and edits Minecraft: Java Edition worlds. It works with **Java Edition 1.2.1 – 26.4.1**.

Download `Bonsai.exe` from the [latest release](../../releases/latest) and run it. Nothing to install.
Windows SmartScreen may warn about an unsigned app the first time; choose **More info → Run anyway**.

## Using it

Pick a world on the left. Your Minecraft installations are found automatically, or use **+** to add any
folder.

| Tab | What it's for |
|---|---|
| **Map** | See the world and delete chunks. Click or drag to select (zoom out to select bigger areas), then **Delete selected**, or let **Prune** find chunks nobody used and preview them in red before deleting. |
| **NBT** | Edit any value in the world's files. |
| **Players** | Game mode, health, position, inventory and ender chest. |
| **World settings** | Name, difficulty, seed, spawn, time, weather and game rules. |
| **Tools** | Remove entities, count blocks, change biomes, replace blocks. |
| **Backups** | Every backup of the world, with one-click restore. |
| **Info** | World details and how much space each dimension uses. |

## Backups

* When you open a world, Bonsai offers to back it up.
* Before every change, the whole world is zipped automatically.
* Automatic backups are deleted after 30 days (you can change this). Backups you make yourself, and the
  newest backup of each world, are never deleted.
* Nothing is written while Minecraft has the world open.

Backups are saved in `Documents\Bonsai Backups`.

## Building from source

```
python -m bonsai                                    # run from source (Python 3.13, requirements.txt)
python -m pytest tests                              # tests; set BONSAI_TEST_WORLDS to also test real worlds
powershell -ExecutionPolicy Bypass -File build.ps1  # build dist\Bonsai.exe
```
