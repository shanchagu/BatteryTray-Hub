from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tray_hub.icons import save_app_ico, save_preview  # noqa: E402


def main() -> int:
    save_app_ico(ROOT / "assets" / "app_icon.ico")
    save_preview(ROOT / "docs" / "tray-icons-preview.png")
    print("assets generated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
