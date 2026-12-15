"""LocalScribe desktop entry point."""
from __future__ import annotations

from pathlib import Path
import argparse
import os
import sys

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from .main_window import MainWindow, PROJECT_ROOT
from .runner import sweep_abandoned_jobs
from .theme import stylesheet


def default_data_dir() -> Path:
    """Keep source checkouts portable and installed packages per-user/writable."""
    override = os.environ.get("LOCALSCRIBE_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if (PROJECT_ROOT / "pyproject.toml").is_file():
        return PROJECT_ROOT / "data"
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        return base / "LocalScribe"
    base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
    return base / "LocalScribe"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Private local Whisper transcription with Excel comparison")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    parser.add_argument("--demo", action="store_true", help="Open the bundled completed-transcript demonstration")
    parser.add_argument("--theme", choices=["light", "dark"], help="Preview a theme without changing saved settings")
    parser.add_argument("--view", choices=["home", "transcript", "library", "compare", "settings"], default="home")
    parser.add_argument("--screenshot", type=Path, help="Save a window screenshot after the UI has rendered")
    parser.add_argument("--quit-after", type=int, default=0, help="Quit after N milliseconds (useful for smoke tests)")
    return parser


def acquire_data_dir_lock(data_dir: Path) -> QLockFile | None:
    """One LocalScribe instance per data folder, so jobs/checkpoints/saves never race.

    A lock left by a crashed instance is detected as stale (dead PID) and reclaimed.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(data_dir / "localscribe.lock"))
    lock.setStaleLockTime(0)
    return lock if lock.tryLock(200) else None


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("LocalScribe")
    app.setOrganizationName("LocalScribe")
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    data_dir = args.data_dir.resolve()
    lock = acquire_data_dir_lock(data_dir)
    if lock is None:
        QMessageBox.warning(
            None, "LocalScribe is already running",
            f"Another LocalScribe window is already using this data folder:\n\n{data_dir}\n\n"
            "Switch to that window, or close it first.",
        )
        return 1
    # Safe only while holding the lock: no other instance can own these jobs.
    sweep_abandoned_jobs(data_dir)
    window = MainWindow(data_dir)
    if args.theme:
        window.settings.theme = args.theme
        window.settings_page.set_settings(window.settings)
    app.setStyleSheet(stylesheet(window.settings.theme))
    window.show()

    def initialize_view() -> None:
        if args.demo:
            window.load_demo()
        if args.view != "transcript" or not args.demo:
            window.navigate(args.view)

    QTimer.singleShot(0, initialize_view)
    if args.screenshot:
        def capture() -> None:
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            if not window.grab().save(str(args.screenshot)):
                print(f"Could not save screenshot to {args.screenshot}", file=sys.stderr)
            else:
                print(f"Screenshot saved: {args.screenshot}", flush=True)
            if not args.quit_after:
                window.close()
        QTimer.singleShot(2200, capture)
    if args.quit_after:
        QTimer.singleShot(args.quit_after, window.close)
    try:
        return app.exec()
    finally:
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
