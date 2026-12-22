# ホルダー生成 GUI のアイコンと AppUserModelID を確認する。

from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from holder_gui import (  # noqa: E402
    APP_USER_MODEL_ID,
    ICON_PATH,
    ICON_PNG_PATH,
    apply_window_icon,
    set_windows_app_id,
)


def test_app_id_is_set_before_tk():
    source = (ROOT / "holder_gui.py").read_text(encoding="utf-8")
    assert "SetCurrentProcessExplicitAppUserModelID" in source
    assert APP_USER_MODEL_ID in source
    assert source.index("set_windows_app_id()") < source.index("root = tk.Tk()")


def test_icon_files_exist():
    assert ICON_PATH.is_file()
    assert ICON_PNG_PATH.is_file()


def test_window_icon_sets_bitmap_and_photo():
    if sys.platform == "win32":
        assert set_windows_app_id()
    root = tk.Tk()
    root.withdraw()
    try:
        assert apply_window_icon(root)
        assert getattr(root, "_icon_photo", None) is not None
    finally:
        root.destroy()
