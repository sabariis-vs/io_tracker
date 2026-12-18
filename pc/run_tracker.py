"""Start the IO tracker GUI:  python run_tracker.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from iotracker.app import main  # noqa: E402

if __name__ == "__main__":
    main()
