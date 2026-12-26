# Third-party notices

Bonsai's own code is under the [MIT licence](LICENSE). The Windows builds also contain:

| Component | Licence | Source |
|---|---|---|
| Qt 6 and PySide6 (Qt for Python) | GNU LGPL v3 | https://code.qt.io/cgit/pyside/pyside-setup.git and https://download.qt.io/official_releases/qt/ |
| Python | PSF License | https://www.python.org/downloads/source/ |
| NumPy | BSD 3-Clause (its Windows build includes OpenBLAS and other libraries under their own licences) | https://github.com/numpy/numpy |
| python-lz4 | BSD 3-Clause | https://github.com/python-lz4/python-lz4 |
| PyInstaller bootloader | GPL v2 with an exception that allows distributing the built app under any licence | https://github.com/pyinstaller/pyinstaller |

**Qt and PySide6** are used unmodified. You may replace them with your own build: install Bonsai with the
installer and swap the files in its `_internal\PySide6` folder, or rebuild Bonsai from source with the version you
want (see [README](README.md#building-from-source)). The LGPL text is at https://www.gnu.org/licenses/lgpl-3.0.html.

Minecraft is a trademark of Mojang. Bonsai includes average block colours and item names, but no game textures or
code. Not an official Minecraft product. Not approved by or associated with Mojang or Microsoft.

The website also uses two fonts, Archivo and Jersey 10, both under the SIL Open Font License 1.1
(https://openfontlicense.org), from https://github.com/google/fonts.
