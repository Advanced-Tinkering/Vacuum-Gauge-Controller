"""Undo only the per-user autostart and menu entries made by the installer."""
from pathlib import Path
from install_kiosk_autostart import AUTOSTART_NAME, APPLICATION_NAME, IDENTIFIER


def remove(home: Path | None = None) -> list[Path]:
    home = (home or Path.home()).resolve()
    paths = (
        home / ".config" / "autostart" / AUTOSTART_NAME,
        home / ".local" / "share" / "applications" / APPLICATION_NAME,
    )
    removed = []
    for path in paths:
        if path.exists() and IDENTIFIER in path.read_text(encoding="utf-8"):
            path.unlink()
            removed.append(path)
    return removed


if __name__ == "__main__":
    for entry in remove():
        print(f"Removed: {entry}")
    print("The software and its settings were not changed.")
