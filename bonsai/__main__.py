"""Launch Bonsai.  Worker processes (map rendering, analysis) start here too, so keep imports light."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from bonsai.gui.app import main

    sys.exit(main())
