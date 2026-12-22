# STEP 変換と JSON マージを、コマンド入力なしで実行する GUI。

from __future__ import annotations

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
    def __init__(self, root):
        self.root = root
        self.root.title("Fusion ホルダー生成")
        self.root.geometry("980x860")
        self.root.minsize(820, 700)
        self.process = None
        self.log_queue = queue.Queue()
        self.running = False

        notebook = ttk.Notebook(root)
        notebook.pack(fill="both", expand=True, padx=8, pady=8)
        self.convert_tab = ttk.Frame(notebook)
        self.merge_tab = ttk.Frame(notebook)
        notebook.add(self.convert_tab, text="STEP → JSON 変換")
        notebook.add(self.merge_tab, text="JSON マージ")
        self._build_convert_tab()
        self._build_merge_tab()
        self.root.after(100, self._drain_log)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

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
        self.status_var = tk.StringVar(value="待機中")
        self.gauge_paths = []
        self.category_vars = {}

        self._path_row(frame, 0, "入力フォルダ", self.input_var, self._browse_input)
        self._path_row(frame, 1, "出力フォルダ", self.output_var, self._browse_output)

        gauge = ttk.LabelFrame(frame, text="ゲージライン CSV（任意）")
        gauge.grid(row=2, column=0, columnspan=3, sticky="ew", padx=8, pady=6)
        gauge.columnconfigure(0, weight=1)
        self.gauge_list = tk.Listbox(gauge, height=3, selectmode="extended")
        self.gauge_list.grid(row=0, column=0, sticky="ew", padx=6, pady=4)
        gauge_buttons = ttk.Frame(gauge)
        gauge_buttons.grid(row=0, column=1, sticky="ns", padx=4, pady=4)
        ttk.Button(gauge_buttons, text="参照", command=self._add_gauge_db).pack(fill="x", pady=2)
        ttk.Button(gauge_buttons, text="クリア", command=self._clear_gauge_db).pack(fill="x", pady=2)

        self.category_frame = ttk.LabelFrame(frame, text="カットする category_id")
        self.category_frame.grid(row=3, column=0, columnspan=3, sticky="ew", padx=8, pady=6)
        category_buttons = ttk.Frame(self.category_frame)
        category_buttons.pack(fill="x", padx=6, pady=4)
        ttk.Button(category_buttons, text="全選択", command=self._select_all_categories).pack(side="left", padx=4)
        ttk.Button(category_buttons, text="全解除", command=self._clear_all_categories).pack(side="left", padx=4)
        self.category_box = ttk.Frame(self.category_frame)
        self.category_box.pack(fill="x", padx=6, pady=4)
        self.category_hint = ttk.Label(self.category_box, text="CSV を読み込むと category_id が表示されます")
        self.category_hint.pack(anchor="w")

        mode = ttk.LabelFrame(frame, text="処理モード")
        mode.grid(row=4, column=0, columnspan=3, sticky="ew", padx=8, pady=6)
        ttk.Radiobutton(mode, text="単一フォルダ → 1 JSON", variable=self.mode_var, value="single").pack(side="left", padx=8, pady=4)
        ttk.Radiobutton(mode, text="サブフォルダごとに個別 JSON", variable=self.mode_var, value="per-subdir").pack(side="left", padx=8, pady=4)

        options = ttk.LabelFrame(frame, text="オプション")
        options.grid(row=5, column=0, columnspan=3, sticky="ew", padx=8, pady=6)
        for column in range(4):
            options.columnconfigure(column, weight=1)
        self._option_entry(options, 0, 0, "メーカー名", self.vendor_var)
        self._option_entry(options, 0, 2, "基準公差", self.tol_var)
        self._option_entry(options, 1, 0, "最大セグメント数", self.max_segments_var)
        self._option_entry(options, 1, 2, "並列数（空欄で自動）", self.workers_var)
        self._option_entry(options, 2, 0, "タイムアウト秒", self.timeout_var)
        ttk.Checkbutton(options, text="レビュー PNG を出力", variable=self.plots_var).grid(row=2, column=2, columnspan=2, sticky="w", padx=8, pady=4)
        ttk.Checkbutton(options, text="低信頼・未検出を分離", variable=self.exclude_var).grid(row=3, column=0, columnspan=2, sticky="w", padx=8, pady=4)

        buttons = ttk.Frame(frame)
        buttons.grid(row=6, column=0, columnspan=3, sticky="ew", padx=8, pady=4)
        self.run_button = ttk.Button(buttons, text="実行", command=self._start_convert)
        self.stop_button = ttk.Button(buttons, text="中止", command=self._stop_process, state="disabled")
        self.open_button = ttk.Button(buttons, text="出力フォルダを開く", command=self._open_convert_output)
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

        ttk.Label(frame, text="入力 JSON").grid(row=0, column=0, sticky="w", padx=8, pady=(8, 0))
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
        ttk.Button(buttons, text="ファイル追加", command=self._add_merge_files).pack(side="left", padx=4)
        ttk.Button(buttons, text="フォルダ内の JSON を一括追加", command=self._add_merge_folder).pack(side="left", padx=4)
        ttk.Button(buttons, text="選択を削除", command=self._remove_merge_selection).pack(side="left", padx=4)
        ttk.Button(buttons, text="すべてクリア", command=self._clear_merge_list).pack(side="left", padx=4)

        output_row = ttk.Frame(frame)
        output_row.grid(row=3, column=0, sticky="ew", padx=8, pady=4)
        output_row.columnconfigure(1, weight=1)
        ttk.Label(output_row, text="出力 JSON").grid(row=0, column=0, sticky="w")
        self.merge_output_var = tk.StringVar()
        ttk.Entry(output_row, textvariable=self.merge_output_var).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(output_row, text="参照", command=self._browse_merge_output).grid(row=0, column=2)

        action = ttk.Frame(frame)
        action.grid(row=4, column=0, sticky="ew", padx=8, pady=4)
        self.merge_button = ttk.Button(action, text="マージ実行", command=self._start_merge)
        self.merge_button.pack(side="left", padx=4)
        ttk.Button(action, text="出力フォルダを開く", command=self._open_merge_output).pack(side="left", padx=4)

        self.merge_log = self._log_box(frame, 5)

    def _path_row(self, frame, row, label, variable, command):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=4)
        ttk.Entry(frame, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=4, pady=4)
        ttk.Button(frame, text="参照", command=command).grid(row=row, column=2, padx=8, pady=4)

    def _option_entry(self, frame, row, column, label, variable):
        ttk.Label(frame, text=label).grid(row=row, column=column, sticky="w", padx=8, pady=4)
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
        chosen = filedialog.askdirectory(title="入力フォルダ")
        if not chosen:
            return
        self.input_var.set(chosen)
        if not self.output_var.get().strip():
            self.output_var.set(default_output_folder(chosen))

    def _browse_output(self):
        chosen = filedialog.askdirectory(title="出力フォルダ")
        if chosen:
            self.output_var.set(chosen)

    def _add_gauge_db(self):
        chosen = filedialog.askopenfilenames(
            title="ゲージライン CSV",
            filetypes=[("CSV", "*.csv"), ("すべて", "*.*")],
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
        for child in self.category_box.winfo_children():
            child.destroy()
        self.category_vars = {}
        if not self.gauge_paths:
            ttk.Label(self.category_box, text="CSV を読み込むと category_id が表示されます").pack(anchor="w")
            return
        try:
            database = load_gauge_dbs(self.gauge_paths)
        except (OSError, ValueError) as error:
            ttk.Label(self.category_box, text=str(error)).pack(anchor="w")
            messagebox.showerror("CSV エラー", str(error))
            return
        categories = sorted(database["categories"].items(), key=lambda item: item[0].lower())
        if not categories:
            ttk.Label(self.category_box, text="category_id がありません").pack(anchor="w")
            return
        for category, count in categories:
            variable = tk.BooleanVar(value=False)
            self.category_vars[category] = variable
            label = category if category else "(空欄)"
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
            title="出力 JSON",
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
        )
        if chosen:
            self.merge_output_var.set(chosen)

    def _add_merge_files(self):
        chosen = filedialog.askopenfilenames(title="JSON ファイル", filetypes=[("JSON", "*.json")])
        for path in chosen:
            if path not in self.merge_list.get(0, "end"):
                self.merge_list.insert("end", path)

    def _add_merge_folder(self):
        chosen = filedialog.askdirectory(title="JSON フォルダ")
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
            messagebox.showerror("入力エラー", "入力フォルダを選んでください。")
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
            messagebox.showerror("入力エラー", "マージする JSON を追加してください。")
            return
        if not output_file:
            messagebox.showerror("入力エラー", "出力 JSON を選んでください。")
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
            self.status_var.set("開始しています")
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
            self.log_queue.put(("line", "起動できませんでした: {}".format(error)))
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
                            self.status_var.set("{}/{}".format(done, total))
                else:
                    self.progress.stop()
                    self.progress.configure(mode="determinate")
                    if self.track_progress and payload == 0:
                        self.status_var.set("完了")
                    elif payload == 0:
                        self._append_log(self.active_log, "完了")
                    else:
                        self.status_var.set("終了コード {}".format(payload))
                    self._set_running(False)
                    self.process = None
        except queue.Empty:
            pass
        self.root.after(100, self._drain_log)

    def _stop_process(self):
        if self.process is not None:
            self._append_log(self.active_log, "中止しています")
            stop_process_tree(self.process)

    def _open_folder(self, path):
        folder = Path(path)
        if folder.is_file():
            folder = folder.parent
        if not folder.exists():
            messagebox.showerror("出力エラー", "出力フォルダがまだありません。")
            return
        os.startfile(str(folder))

    def _open_convert_output(self):
        self._open_folder(self.output_var.get().strip() or ROOT)

    def _open_merge_output(self):
        self._open_folder(self.merge_output_var.get().strip() or ROOT)

    def _on_close(self):
        if self.running:
            if not messagebox.askyesno("確認", "処理中です。中止して閉じますか。"):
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
