# 言語辞書のキーと GUI の言語切替を確認する。

from __future__ import annotations

import json
import sys
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from holder_gui import HolderGui, available_languages, load_locale  # noqa: E402


def _keys(data):
    return set(data)


def test_locale_files_exist_and_share_keys():
    assert "ja" in available_languages()
    assert "en" in available_languages()
    ja = json.loads((ROOT / "locales" / "ja.json").read_text(encoding="utf-8"))
    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    assert _keys(ja) == _keys(en)
    assert all(str(value).strip() for value in ja.values())
    assert all(str(value).strip() for value in en.values())


def test_gui_module_imports_and_switches_language():
    root = tk.Tk()
    root.withdraw()
    try:
        gui = HolderGui(root, language="ja")
        assert root.title() == load_locale("ja")["window_title"]
        gui.set_language("en")
        assert gui.language == "en"
        assert root.title() == load_locale("en")["window_title"]
        assert gui.run_button.cget("text") == load_locale("en")["run"]
        gui.set_language("ja")
        assert gui.run_button.cget("text") == load_locale("ja")["run"]
    finally:
        root.destroy()
