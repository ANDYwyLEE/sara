"""`python -m sara X` is `sara X`."""
import sys

from .cams import main

sys.exit(main() or 0)
