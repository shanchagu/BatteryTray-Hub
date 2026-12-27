"""Allow ``python -m tray_hub.main`` as well as the entry script."""

from .app import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
