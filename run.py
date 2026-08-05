"""Standalone entry point for packaging (PyInstaller target).

Kept outside the tarkov_helper package because a frozen __main__ script
can't use the package's internal relative imports (`from . import ...`)
directly -- this just forwards to tarkov_helper.main.main() as a normal
absolute import instead.
"""

import os
import sys

# In a windowed (console=False) PyInstaller build there's no console handle,
# so sys.stdout/stderr are None -- any print() call anywhere in the app (or
# a library it uses) would crash with AttributeError the first time it
# runs. Redirect to a null sink before anything else executes.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

from tarkov_helper.main import main

if __name__ == "__main__":
    main()
