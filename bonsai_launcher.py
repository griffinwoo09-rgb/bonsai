"""Entry script for the packaged Bonsai.exe (PyInstaller)."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from bonsai.gui.app import main

    sys.exit(main())
