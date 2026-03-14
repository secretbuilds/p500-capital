"""Allow `python -m p500` to launch the application."""
import sys

from p500.main import main

main(tui="--tui" in sys.argv)
