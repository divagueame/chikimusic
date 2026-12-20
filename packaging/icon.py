import sys
from pathlib import Path

from megam.gui.install import _make_icon

_make_icon(Path(sys.argv[1]))
