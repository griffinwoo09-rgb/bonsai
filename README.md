# Bonsai

Bonsai shrinks and edits Minecraft: Java Edition worlds. It finds the land nobody used, shows it to you in red, and
deletes it once you agree. It works with **Java Edition 1.2.1 – 26.4.1** on Windows, and it's free.

![The map with unused chunks in red](site/img/app-preview.webp)

## Download

Get one of these from the [latest release](../../releases/latest):

* **Bonsai-…-Setup.exe** installs Bonsai for you, without administrator rights.
* **Bonsai.exe** is the portable version. Nothing to install, but it starts a little slower.

Windows SmartScreen may warn about an app it doesn't know yet. Choose **More info → Run anyway**.

## Using it

**Worlds** lists every world Bonsai finds on your computer, with its size. Use **Add folder** for worlds kept
somewhere else. Open a world, and its pages appear on the left:

| Page | What it's for |
|---|---|
| **Map** | See the world. **Prune** finds chunks nobody used and previews them in red. **Selection** deletes chunks you pick, or copies them to another world. The picture button saves the map as a PNG. |
| **Health** | Find unreadable chunks, leftover data, empty files and overcrowded chunks, with a next step for each. |
| **Players** | Game mode, health, position, inventory and ender chest. |
| **World settings** | Name, difficulty, seed, spawn, time, weather and game rules. |
| **NBT** | Edit any value in the world's files. |
| **Tools** | Remove entities, count blocks, replace blocks, change biomes. |
| **Backups** | Every backup of the world, with one-click restore. |
| **Details** | World details and how much space each dimension uses. |

### Copying chunks to another world

Select an area on the map, choose **Copy chunks**, open the other world and choose **Paste here**. Terrain, entities
and points of interest replace what was there, at the same coordinates and in the same dimension.

* The other world must be from the same Minecraft version or a newer one.
* Copy at least one spare chunk on every side of a build. The ground may not line up at the edges, and Minecraft can
  add trees and ores to the outermost chunks when it generates the land around them.
* If the area uses mods or data packs, the other world needs them too.
* Filled maps are not copied.

## Backups

* When you open a world, Bonsai offers to back it up.
* Before every change, the whole world is zipped automatically, unless you turn this off.
* Automatic backups are deleted after 30 days (you can change this). Backups you make yourself, and the
  newest backup of each world, are never deleted.
* Nothing is written while Minecraft has the world open.

Backups are saved in `Documents\Bonsai Backups`.

## Privacy

Your worlds stay on your computer. Once a day Bonsai asks GitHub for the newest version number and shows a link if
there is one. Turn this off with **Help › Check for updates daily**.

## Building from source

```
python -m pip install -r requirements.txt           # Python 3.13
python -m bonsai                                    # run from source
python -m pytest tests                              # tests; set BONSAI_TEST_WORLDS to also test real worlds
powershell -ExecutionPolicy Bypass -File build.ps1  # build into dist\; the installer needs Inno Setup 6
```

The website is the static page in `site`. After committing a change to it, publish it with
`git subtree push --prefix site origin gh-pages`.

## Licence

[MIT](LICENSE). The Windows builds include other open-source software; see the
[third-party notices](THIRD_PARTY_NOTICES.md).

Not an official Minecraft product. Not approved by or associated with Mojang or Microsoft.
