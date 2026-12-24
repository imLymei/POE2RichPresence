"""Entry point for `python -m poe2richpresence`; `--tray` runs the tray UI."""

from . import main

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
