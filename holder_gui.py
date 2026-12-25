# STEP 変換と JSON マージを、コマンド入力なしで実行する GUI。

from __future__ import annotations

import json
import locale
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from gauge_db import load_gauge_dbs  # noqa: E402

APP_USER_MODEL_ID = "ManufacturingFoundations.FusionMillHolderGenerator"
ICON_PATH = ROOT / "assets" / "holder_generator_icon.ico"
ICON_PNG_PATH = ROOT / "assets" / "holder_generator_icon.png"
LOCALES_DIR = ROOT / "locales"
FALLBACK_LANGUAGE = "en"


def set_windows_app_id(app_id=APP_USER_MODEL_ID):
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
        return True
    except Exception:
        return False


def apply_window_icon(root, icon_path=None, png_path=None):
    path = Path(icon_path) if icon_path else ICON_PATH
    png = Path(png_path) if png_path else ICON_PNG_PATH
    applied = False
    if path.is_file():
        try:
            root.iconbitmap(str(path))
            applied = True
        except tk.TclError:
            pass
    photo = None
    for candidate in (png, path):
        if candidate is None or not Path(candidate).is_file():
            continue
        try:
            photo = tk.PhotoImage(file=str(candidate))
            break
        except tk.TclError:
            photo = None
        except Exception:
            photo = None
    if photo is not None:
        try:
            root.iconphoto(True, photo)
            root._icon_photo = photo
            applied = True
        except tk.TclError:
            pass
    return applied

PROGRESS_RE = re.compile(r"^\[(\d+)/(\d+)\]")
FILES_RE = re.compile(r"^files\s+(\d+)\b")


def python_executable():
    return sys.executable


def default_output_folder(input_folder):
    name = Path(input_folder).name or "holders"
    return str(ROOT / "output" / name)


def available_languages(locales_dir=None):
    folder = Path(locales_dir or LOCALES_DIR)
    if not folder.is_dir():
        return []
    return sorted(path.stem for path in folder.glob("*.json") if path.is_file())


def detect_language(locales_dir=None):
    available = available_languages(locales_dir)
    candidates = []
    if sys.platform == "win32":
        try:
            import ctypes
            lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            if (lang_id & 0x3FF) == 0x11:
                candidates.append("ja")
        except Exception:
            pass
    for value in (
        os.environ.get("HOLDER_GUI_LANG"),
        os.environ.get("LANG"),
        os.environ.get("LC_ALL"),
        os.environ.get("LC_MESSAGES"),
    ):
        if value:
            candidates.append(str(value))
    try:
        current = locale.getlocale()[0]
        if current:
            candidates.append(current)
    except Exception:
        pass
    for item in candidates:
        lowered = str(item).strip().lower().replace("-", "_")
        code = lowered.split("_")[0].split(".")[0]
        if code == "ja" or "japan" in lowered:
            if "ja" in available:
                return "ja"
        if code in available:
            return code
    if FALLBACK_LANGUAGE in available:
        return FALLBACK_LANGUAGE
    if "ja" in available:
        return "ja"
    return available[0] if available else FALLBACK_LANGUAGE


def load_locale(language, locales_dir=None):
    folder = Path(locales_dir or LOCALES_DIR)
    path = folder / "{}.json".format(language)
    if not path.is_file():
        path = folder / "{}.json".format(FALLBACK_LANGUAGE)
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def build_generate_command(
    input_folder,
    output_folder,
    per_subdir=False,
    vendor="",
    tolerance="0.02",
    max_segments="60",
    workers="",
    timeout="60",
    plots=False,
    exclude_low_confidence=True,
    gauge_dbs=None,
    cut_categories=None,
):
    command = [
        python_executable(),
        "-u",
        str(ROOT / "generate_holders.py"),
        "--input",
        str(input_folder),
        "--output",
        str(output_folder),
        "--tol",
        str(tolerance),
        "--max-segments",
        str(max_segments),
        "--timeout",
        str(timeout),
    ]
    if str(workers).strip():
        command.extend(["--workers", str(workers).strip()])
    if str(vendor).strip():
        command.extend(["--vendor", str(vendor).strip()])
    if per_subdir:
        command.append("--per-subdir")
    if plots:
        command.append("--plots")
    if exclude_low_confidence:
        command.append("--exclude-low-confidence")
    for path in gauge_dbs or []:
        command.extend(["--gauge-db", str(path)])
    categories = [str(item).strip() for item in (cut_categories or []) if str(item).strip()]
    if categories:
        command.extend(["--cut-categories", ",".join(categories)])
    return command


def build_merge_command(inputs, output_file):
    command = [
        python_executable(),
        "-u",
        str(ROOT / "merge_holder_json.py"),
        "--input",
    ]
    command.extend(str(path) for path in inputs)
    command.extend(["--output", str(output_file)])
    return command


def parse_progress(line):
    text = line.strip()
    matched = PROGRESS_RE.match(text)
    if matched:
        return int(matched.group(1)), int(matched.group(2))
    matched = FILES_RE.match(text)
    if matched:
        return 0, int(matched.group(1))
    return None


def stop_process_tree(process):
    if process is None or process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    else:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


class HolderGui:
    def __init__(self, root, language=None):
        self.root = root
        self.language = language or detect_language()
        self.strings = load_locale(self.language)
        self.root.title(self.t("window_title"))
        self.root.geometry("980x900")
        self.root.minsize(820, 740)
        self.process = None
        self.log_queue = queue.Queue()
        self.running = False
        self.status_key = "status_idle"
        self.status_kwargs = {}
        self._i18n_widgets = []

        top = ttk.Frame(root)
        top.pack(fill="x", padx=8, pady=(8, 0))
        self.language_label = ttk.Label(top, text=self.t("language_label"))
        self.language_label.pack(side="left")
        self._i18n_widgets.append((self.language_label, "language_label", "text"))
        self.language_var = tk.StringVar()
        self.language_box = ttk.Combobox(top, textvariable=self.language_var, state="readonly", width=16)
        self.language_box.pack(side="left", padx=8)
        self.language_box.bind("<<ComboboxSelected>>", self._on_language_selected)
        self._refresh_language_choices()

        notebook = ttk.Notebook(root)
        notebook.pack(fill="both", expand=True, padx=8, pady=8)
        self.notebook = notebook
        self.convert_tab = ttk.Frame(notebook)
        self.merge_tab = ttk.Frame(notebook)
        notebook.add(self.convert_tab, text=self.t("tab_convert"))
        notebook.add(self.merge_tab, text=self.t("tab_merge"))
        self._build_convert_tab()
        self._build_merge_tab()
        self.root.after(100, self._drain_log)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def t(self, key, **kwargs):
        text = self.strings.get(key) or load_locale(FALLBACK_LANGUAGE).get(key) or key
        if kwargs:
            try:
                return str(text).format(**kwargs)
            except (KeyError, IndexError, ValueError):
                return str(text)
        return str(text)

    def _bind_text(self, widget, key, option="text"):
        widget.configure(**{option: self.t(key)})
        self._i18n_widgets.append((widget, key, option))
        return widget

    def _refresh_language_choices(self):
        codes = available_languages() or [self.language]
        labels = []
        self._language_codes = []
        for code in codes:
            labels.append(load_locale(code).get("language_name") or code)
            self._language_codes.append(code)
        self.language_box.configure(values=labels)
        if self.language in self._language_codes:
            self.language_box.current(self._language_codes.index(self.language))
        elif labels:
            self.language_box.current(0)

    def _on_language_selected(self, _event=None):
        index = self.language_box.current()
        if index < 0 or index >= len(self._language_codes):
            return
        self.set_language(self._language_codes[index])

    def set_language(self, language):
        if language not in available_languages() and language != self.language:
            language = detect_language()
        self.language = language
        self.strings = load_locale(language)
        self.root.title(self.t("window_title"))
        for widget, key, option in self._i18n_widgets:
            try:
                widget.configure(**{option: self.t(key)})
            except tk.TclError:
                pass
        self.notebook.tab(self.convert_tab, text=self.t("tab_convert"))
        self.notebook.tab(self.merge_tab, text=self.t("tab_merge"))
        if self.status_key == "status_progress":
            self.status_var.set(self.status_var.get())
        else:
            self.status_var.set(self.t(self.status_key, **self.status_kwargs))
        self._refresh_language_choices()
        self._reload_categories()

    def _set_status(self, key, **kwargs):
        self.status_key = key
        self.status_kwargs = kwargs
        self.status_var.set(self.t(key, **kwargs))

    def _build_convert_tab(self):
        frame = self.convert_tab
        frame.columnconfigure(1, weight=1)

        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="single")
        self.vendor_var = tk.StringVar()
        self.tol_var = tk.StringVar(value="0.02")
        self.max_segments_var = tk.StringVar(value="60")
        self.workers_var = tk.StringVar()
        self.timeout_var = tk.StringVar(value="60")
        self.plots_var = tk.BooleanVar(value=False)
        self.exclude_var = tk.BooleanVar(value=True)
        self.status_var = tk.StringVar(value=self.t("status_idle"))
        self.gauge_paths = []
        self.category_vars = {}

        self._path_row(frame, 0, "input_folder", self.input_var, self._browse_input)
        self._path_row(frame, 1, "output_folder", self.output_var, self._browse_output)

        gauge = ttk.LabelFrame(frame, text=self.t("gauge_csv"))
        self._bind_text(gauge, "gauge_csv")
        gauge.grid(row=2, column=0, columnspan=3, sticky="ew", padx=8, pady=6)
        gauge.columnconfigure(0, weight=1)
        self.gauge_list = tk.Listbox(gauge, height=3, selectmode="extended")
        self.gauge_list.grid(row=0, column=0, sticky="ew", padx=6, pady=4)
        gauge_buttons = ttk.Frame(gauge)
        gauge_buttons.grid(row=0, column=1, sticky="ns", padx=4, pady=4)
        self._bind_text(ttk.Button(gauge_buttons, command=self._add_gauge_db), "browse").pack(fill="x", pady=2)
        self._bind_text(ttk.Button(gauge_buttons, command=self._clear_gauge_db), "clear").pack(fill="x", pady=2)

        self.category_frame = ttk.LabelFrame(frame, text=self.t("cut_categories"))
        self._bind_text(self.category_frame, "cut_categories")
        self.category_frame.grid(row=3, column=0, columnspan=3, sticky="ew", padx=8, pady=6)
        category_buttons = ttk.Frame(self.category_frame)
        category_buttons.pack(fill="x", padx=6, pady=4)
        self._bind_text(ttk.Button(category_buttons, command=self._select_all_categories), "select_all").pack(side="left", padx=4)
        self._bind_text(ttk.Button(category_buttons, command=self._clear_all_categories), "clear_all").pack(side="left", padx=4)
        self.category_box = ttk.Frame(self.category_frame)
        self.category_box.pack(fill="x", padx=6, pady=4)
        self.category_hint = ttk.Label(self.category_box, text=self.t("category_hint"))
        self.category_hint.pack(anchor="w")

        mode = ttk.LabelFrame(frame, text=self.t("mode_frame"))
        self._bind_text(mode, "mode_frame")
        mode.grid(row=4, column=0, columnspan=3, sticky="ew", padx=8, pady=6)
        self._bind_text(ttk.Radiobutton(mode, variable=self.mode_var, value="single"), "mode_single").pack(side="left", padx=8, pady=4)
        self._bind_text(ttk.Radiobutton(mode, variable=self.mode_var, value="per-subdir"), "mode_per_subdir").pack(side="left", padx=8, pady=4)

        options = ttk.LabelFrame(frame, text=self.t("options"))
        self._bind_text(options, "options")
        options.grid(row=5, column=0, columnspan=3, sticky="ew", padx=8, pady=6)
        for column in range(4):
            options.columnconfigure(column, weight=1)
        self._option_entry(options, 0, 0, "vendor", self.vendor_var)
        self._option_entry(options, 0, 2, "tolerance", self.tol_var)
        self._option_entry(options, 1, 0, "max_segments", self.max_segments_var)
        self._option_entry(options, 1, 2, "workers", self.workers_var)
        self._option_entry(options, 2, 0, "timeout", self.timeout_var)
        self._bind_text(ttk.Checkbutton(options, variable=self.plots_var), "plots").grid(row=2, column=2, columnspan=2, sticky="w", padx=8, pady=4)
        self._bind_text(ttk.Checkbutton(options, variable=self.exclude_var), "exclude_low").grid(row=3, column=0, columnspan=2, sticky="w", padx=8, pady=4)

        buttons = ttk.Frame(frame)
        buttons.grid(row=6, column=0, columnspan=3, sticky="ew", padx=8, pady=4)
        self.run_button = self._bind_text(ttk.Button(buttons, command=self._start_convert), "run")
        self.stop_button = self._bind_text(ttk.Button(buttons, command=self._stop_process, state="disabled"), "stop")
        self.open_button = self._bind_text(ttk.Button(buttons, command=self._open_convert_output), "open_output")
        self.run_button.pack(side="left", padx=4)
        self.stop_button.pack(side="left", padx=4)
        self.open_button.pack(side="left", padx=4)

        self.progress = ttk.Progressbar(frame, mode="determinate")
        self.progress.grid(row=7, column=0, columnspan=3, sticky="ew", padx=8, pady=4)
        ttk.Label(frame, textvariable=self.status_var).grid(row=8, column=0, columnspan=3, sticky="w", padx=8)

        self.convert_log = self._log_box(frame, 9)

    def _build_merge_tab(self):
        frame = self.merge_tab
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        self._bind_text(ttk.Label(frame), "merge_inputs").grid(row=0, column=0, sticky="w", padx=8, pady=(8, 0))
        list_frame = ttk.Frame(frame)
        list_frame.grid(row=1, column=0, sticky="nsew", padx=8, pady=4)
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        self.merge_list = tk.Listbox(list_frame, selectmode="extended")
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.merge_list.yview)
        self.merge_list.configure(yscrollcommand=scroll.set)
        self.merge_list.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")

        buttons = ttk.Frame(frame)
        buttons.grid(row=2, column=0, sticky="ew", padx=8, pady=4)
        self._bind_text(ttk.Button(buttons, command=self._add_merge_files), "add_files").pack(side="left", padx=4)
        self._bind_text(ttk.Button(buttons, command=self._add_merge_folder), "add_folder_json").pack(side="left", padx=4)
        self._bind_text(ttk.Button(buttons, command=self._remove_merge_selection), "remove_selected").pack(side="left", padx=4)
        self._bind_text(ttk.Button(buttons, command=self._clear_merge_list), "clear_list").pack(side="left", padx=4)

        output_row = ttk.Frame(frame)
        output_row.grid(row=3, column=0, sticky="ew", padx=8, pady=4)
        output_row.columnconfigure(1, weight=1)
        self._bind_text(ttk.Label(output_row), "merge_output").grid(row=0, column=0, sticky="w")
        self.merge_output_var = tk.StringVar()
        ttk.Entry(output_row, textvariable=self.merge_output_var).grid(row=0, column=1, sticky="ew", padx=6)
        self._bind_text(ttk.Button(output_row, command=self._browse_merge_output), "browse").grid(row=0, column=2)

        action = ttk.Frame(frame)
        action.grid(row=4, column=0, sticky="ew", padx=8, pady=4)
        self.merge_button = self._bind_text(ttk.Button(action, command=self._start_merge), "merge_run")
        self.merge_button.pack(side="left", padx=4)
        self._bind_text(ttk.Button(action, command=self._open_merge_output), "open_output").pack(side="left", padx=4)

        self.merge_log = self._log_box(frame, 5)

    def _path_row(self, frame, row, key, variable, command):
        self._bind_text(ttk.Label(frame), key).grid(row=row, column=0, sticky="w", padx=8, pady=4)
        ttk.Entry(frame, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=4, pady=4)
        self._bind_text(ttk.Button(frame, command=command), "browse").grid(row=row, column=2, padx=8, pady=4)

    def _option_entry(self, frame, row, column, key, variable):
        self._bind_text(ttk.Label(frame), key).grid(row=row, column=column, sticky="w", padx=8, pady=4)
        ttk.Entry(frame, textvariable=variable, width=16).grid(row=row, column=column + 1, sticky="ew", padx=4, pady=4)

    def _log_box(self, frame, row):
        box = ttk.Frame(frame)
        box.grid(row=row, column=0, columnspan=3, sticky="nsew", padx=8, pady=8)
        frame.rowconfigure(row, weight=1)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        text = tk.Text(box, height=12, wrap="word")
        scroll = ttk.Scrollbar(box, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set, state="disabled")
        text.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        return text

    def _browse_input(self):
        chosen = filedialog.askdirectory(title=self.t("dialog_input_folder"))
        if not chosen:
            return
        self.input_var.set(chosen)
        if not self.output_var.get().strip():
            self.output_var.set(default_output_folder(chosen))

    def _browse_output(self):
        chosen = filedialog.askdirectory(title=self.t("dialog_output_folder"))
        if chosen:
            self.output_var.set(chosen)

    def _add_gauge_db(self):
        chosen = filedialog.askopenfilenames(
            title=self.t("dialog_gauge_csv"),
            filetypes=[("CSV", "*.csv"), (self.t("filetype_all"), "*.*")],
        )
        if not chosen:
            return
        for path in chosen:
            if path not in self.gauge_paths:
                self.gauge_paths.append(path)
                self.gauge_list.insert("end", path)
        self._reload_categories()

    def _clear_gauge_db(self):
        self.gauge_paths = []
        self.gauge_list.delete(0, "end")
        self._reload_categories()

    def _reload_categories(self):
        selected = set(self._selected_categories()) if self.category_vars else set()
        for child in self.category_box.winfo_children():
            child.destroy()
        self.category_vars = {}
        if not self.gauge_paths:
            ttk.Label(self.category_box, text=self.t("category_hint")).pack(anchor="w")
            return
        try:
            database = load_gauge_dbs(self.gauge_paths)
        except (OSError, ValueError) as error:
            ttk.Label(self.category_box, text=str(error)).pack(anchor="w")
            messagebox.showerror(self.t("csv_error_title"), str(error))
            return
        categories = sorted(database["categories"].items(), key=lambda item: item[0].lower())
        if not categories:
            ttk.Label(self.category_box, text=self.t("category_empty")).pack(anchor="w")
            return
        for category, count in categories:
            variable = tk.BooleanVar(value=category in selected)
            self.category_vars[category] = variable
            label = category if category else self.t("empty_category")
            ttk.Checkbutton(
                self.category_box,
                text="{} ({})".format(label, count),
                variable=variable,
            ).pack(anchor="w")

    def _select_all_categories(self):
        for variable in self.category_vars.values():
            variable.set(True)

    def _clear_all_categories(self):
        for variable in self.category_vars.values():
            variable.set(False)

    def _selected_categories(self):
        return [category for category, variable in self.category_vars.items() if variable.get()]

    def _browse_merge_output(self):
        chosen = filedialog.asksaveasfilename(
            title=self.t("dialog_output_json"),
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
        )
        if chosen:
            self.merge_output_var.set(chosen)

    def _add_merge_files(self):
        chosen = filedialog.askopenfilenames(title=self.t("dialog_json_files"), filetypes=[("JSON", "*.json")])
        for path in chosen:
            if path not in self.merge_list.get(0, "end"):
                self.merge_list.insert("end", path)

    def _add_merge_folder(self):
        chosen = filedialog.askdirectory(title=self.t("dialog_json_folder"))
        if not chosen:
            return
        for path in sorted(Path(chosen).glob("*.json"), key=lambda item: item.name.lower()):
            text = str(path)
            if text not in self.merge_list.get(0, "end"):
                self.merge_list.insert("end", text)

    def _remove_merge_selection(self):
        for index in reversed(self.merge_list.curselection()):
            self.merge_list.delete(index)

    def _clear_merge_list(self):
        self.merge_list.delete(0, "end")

    def _append_log(self, widget, line):
        widget.configure(state="normal")
        widget.insert("end", line.rstrip() + "\n")
        widget.see("end")
        widget.configure(state="disabled")

    def _set_running(self, running):
        self.running = running
        state = "disabled" if running else "normal"
        self.run_button.configure(state=state)
        self.merge_button.configure(state=state)
        self.stop_button.configure(state="normal" if running else "disabled")

    def _start_convert(self):
        input_folder = self.input_var.get().strip()
        output_folder = self.output_var.get().strip()
        if not input_folder or not Path(input_folder).is_dir():
            messagebox.showerror(self.t("error_title"), self.t("error_input_folder"))
            return
        if not output_folder:
            output_folder = default_output_folder(input_folder)
            self.output_var.set(output_folder)
        command = build_generate_command(
            input_folder,
            output_folder,
            per_subdir=self.mode_var.get() == "per-subdir",
            vendor=self.vendor_var.get(),
            tolerance=self.tol_var.get().strip() or "0.02",
            max_segments=self.max_segments_var.get().strip() or "60",
            workers=self.workers_var.get(),
            timeout=self.timeout_var.get().strip() or "60",
            plots=self.plots_var.get(),
            exclude_low_confidence=self.exclude_var.get(),
            gauge_dbs=list(self.gauge_paths),
            cut_categories=self._selected_categories(),
        )
        self._start_process(command, self.convert_log, track_progress=True)

    def _start_merge(self):
        inputs = list(self.merge_list.get(0, "end"))
        output_file = self.merge_output_var.get().strip()
        if not inputs:
            messagebox.showerror(self.t("error_title"), self.t("error_merge_inputs"))
            return
        if not output_file:
            messagebox.showerror(self.t("error_title"), self.t("error_merge_output"))
            return
        self._start_process(build_merge_command(inputs, output_file), self.merge_log, track_progress=False)

    def _start_process(self, command, log_widget, track_progress):
        if self.running:
            return
        log_widget.configure(state="normal")
        log_widget.delete("1.0", "end")
        log_widget.configure(state="disabled")
        self.active_log = log_widget
        self.track_progress = track_progress
        self.progress.configure(mode="indeterminate", value=0, maximum=100)
        if track_progress:
            self.progress.start(12)
            self._set_status("status_starting")
        self._set_running(True)
        thread = threading.Thread(target=self._run_process, args=(command,), daemon=True)
        thread.start()

    def _run_process(self, command):
        try:
            self.process = subprocess.Popen(
                command,
                cwd=str(ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            assert self.process.stdout is not None
            for line in self.process.stdout:
                self.log_queue.put(("line", line))
            code = self.process.wait()
            self.log_queue.put(("done", code))
        except Exception as error:
            self.log_queue.put(("line", self.t("log_start_failed", error=error)))
            self.log_queue.put(("done", 1))

    def _drain_log(self):
        try:
            while True:
                kind, payload = self.log_queue.get_nowait()
                if kind == "line":
                    self._append_log(self.active_log, payload)
                    if self.track_progress:
                        parsed = parse_progress(payload)
                        if parsed is not None:
                            done, total = parsed
                            self.progress.stop()
                            self.progress.configure(mode="determinate", maximum=max(total, 1), value=done)
                            self.status_key = "status_progress"
                            self.status_kwargs = {}
                            self.status_var.set("{}/{}".format(done, total))
                else:
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                    if self.track_progress and payload == 0:
                        self._set_status("status_done")
                    elif payload == 0:
                        self._append_log(self.active_log, self.t("log_done"))
                    else:
                        self._set_status("status_exit", code=payload)
                    self._set_running(False)
                    self.process = None
        except queue.Empty:
            pass
        self.root.after(100, self._drain_log)

    def _stop_process(self):
        if self.process is not None:
            self._append_log(self.active_log, self.t("log_stopping"))
            stop_process_tree(self.process)

    def _open_folder(self, path):
        folder = Path(path)
        if folder.is_file():
            folder = folder.parent
        if not folder.exists():
            messagebox.showerror(self.t("output_error_title"), self.t("output_missing"))
            return
        os.startfile(str(folder))

    def _open_convert_output(self):
        self._open_folder(self.output_var.get().strip() or ROOT)

    def _open_merge_output(self):
        self._open_folder(self.merge_output_var.get().strip() or ROOT)

    def _on_close(self):
        if self.running:
            if not messagebox.askyesno(self.t("confirm_title"), self.t("confirm_close")):
                return
            self._stop_process()
        self.root.destroy()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    set_windows_app_id()
    root = tk.Tk()
    apply_window_icon(root)
    HolderGui(root)
    if "--self-test" in argv:
        root.update_idletasks()
        root.update()
        applied = apply_window_icon(root)
        print("icon {}".format("yes" if applied else "no"), flush=True)
        root.destroy()
        return 0
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
