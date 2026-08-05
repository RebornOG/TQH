"""Standalone entry point for packaging (PyInstaller target).

Kept outside the tarkov_helper package because a frozen __main__ script
can't use the package's internal relative imports (`from . import ...`)
directly -- this just forwards to tarkov_helper.main.main() as a normal
absolute import instead.
"""

from tarkov_helper.main import main

if __name__ == "__main__":
    main()
