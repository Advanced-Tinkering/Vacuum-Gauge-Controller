"""Register the Gauge Controller for per-user desktop autostart.

No sudo or system-wide modifications. Run once after creating .venv in the
permanent controller directory. The .desktop entries are deliberately not
respawned so that "Exit to Desktop" leaves the application closed.
"""
from pathlib import Path
import os
import stat

AUTOSTART_NAME = "gauge-controller-kiosk.desktop"
APPLICATION_NAME = "gauge-controller-windowed.desktop"
IDENTIFIER = "X-GaugeController-Managed=true"


def desktop_entry(launcher: Path, *, windowed: bool) -> str:
    executable = str(launcher.resolve())
    if any(c in executable for c in ('"', "\n", "\r", "\\")):
        raise ValueError("The installation directory must not contain quotes, backslashes or newlines.")
    argument = " --windowed" if windowed else ""
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        + f"Name=Gauge Controller{' (Desktop mode)' if windowed else ' Kiosk'}\n"
        + "Comment=Advanced Tinkering vacuum gauge controller\n"
        + f'Exec="{executable}"{argument}\n'
        + "Terminal=false\n"
        + "Categories=Science;Utility;\n"
        + "X-GNOME-Autostart-enabled=true\n"
        + f"{IDENTIFIER}\n"
    )


def install(root: Path | None = None, home: Path | None = None) -> tuple[Path, Path]:
    root = (root or Path(__file__).resolve().parent).resolve()
    home = (home or Path.home()).resolve()
    launcher = root / "start_controller.sh"
    venv_python = root / ".venv" / "bin" / "python"
    if not venv_python.exists():
        raise FileNotFoundError(f"Missing {venv_python}. Create .venv in this folder first.")
    if not launcher.is_file():
        raise FileNotFoundError(f"Missing launcher: {launcher}")
    launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    entries = (
        (home / ".config" / "autostart" / AUTOSTART_NAME, False),
        (home / ".local" / "share" / "applications" / APPLICATION_NAME, True),
    )
    # Check all paths before creating anything, so an unrelated desktop
    # shortcut cannot leave a half-installed autostart entry behind.
    for path, _ in entries:
        if path.exists() and IDENTIFIER not in path.read_text(encoding="utf-8"):
            raise FileExistsError(f"Existing unrelated launcher will not be overwritten: {path}")
    for path, windowed in entries:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(desktop_entry(launcher, windowed=windowed), encoding="utf-8")
        os.replace(temporary, path)
    return tuple(path for path, _ in entries)


if __name__ == "__main__":
    try:
        autostart, shortcut = install()
    except (OSError, ValueError) as exc:
        raise SystemExit(f"Kiosk installation failed: {exc}")
    print(f"Autostart installed: {autostart}")
    print(f"Desktop application shortcut installed: {shortcut}")
    print("Set Raspberry Pi OS to boot to the desktop with automatic login.")
    print("Then reboot. Choose Power > Exit to Desktop to stop the app without relaunching it.")
