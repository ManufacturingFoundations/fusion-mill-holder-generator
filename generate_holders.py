# STEP フォルダから Fusion ホルダー JSON を作る本番バッチ。

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fusion_json import (  # noqa: E402
    TIMEOUT_SEC,
    collect_jobs,
    process_model,
    worker_count,
    write_library,
)
from gauge_db import (  # noqa: E402
    apply_holder_cut,
    decide_row,
    load_gauge_dbs,
    parse_cut_categories,
    write_review_log,
)
from outlier_check import check_holder_outliers  # noqa: E402

for _font in (r"C:\Windows\Fonts\YuGothM.ttc", r"C:\Windows\Fonts\meiryo.ttc", r"C:\Windows\Fonts\msgothic.ttc"):
    if Path(_font).is_file():
        font_manager.fontManager.addfont(_font)
        plt.rcParams["font.family"] = font_manager.FontProperties(fname=_font).get_name()
        break

CSV_FIELDS = [
    "file",
    "group",
    "status",
    "exported",
    "standard",
    "shank_side",
    "gauge_length",
    "segment_count",
    "undercut",
    "outward",
    "confidence",
    "warning",
    "exclude_reason",
    "elapsed_ms",
]


def fmt(value, digits):
    if value is None or value == "":
        return ""
    return "{:.{}f}".format(float(value), digits)


def write_csv(path, rows):
    with Path(path).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "file": row.get("file", ""),
                "group": row.get("group", ""),
                "status": row.get("status", ""),
                "exported": "1" if row.get("exported") else "0",
                "standard": row.get("standard", ""),
                "shank_side": row.get("shank_side", ""),
                "gauge_length": fmt(row.get("gauge_length"), 3),
                "segment_count": row.get("segment_count", ""),
                "undercut": fmt(row.get("undercut"), 6),
                "outward": fmt(row.get("outward"), 6),
                "confidence": row.get("confidence", ""),
                "warning": row.get("warning", ""),
                "exclude_reason": row.get("exclude_reason", ""),
                "elapsed_ms": fmt(row.get("elapsed_ms"), 1),
            })


def contour_from_segments(segments):
    points = []
    z = 0.0
    for item in segments:
        radius0 = float(item["lower-diameter"]) / 2.0
        radius1 = float(item["upper-diameter"]) / 2.0
        if not points:
            points.append((z, radius0))
        points.append((z, radius0))
        z += float(item["height"])
        points.append((z, radius1))
    return points


def save_plot(path, dense, segments, title):
    fig, axis = plt.subplots(figsize=(8.4, 4.4))
    axis.plot([point[0] for point in dense], [point[1] for point in dense], color="#c44e52", linewidth=1.0, label="密な輪郭")
    axis.plot([point[0] for point in dense], [-point[1] for point in dense], color="#c44e52", linewidth=1.0)
    contour = contour_from_segments(segments)
    axis.plot([point[0] for point in contour], [point[1] for point in contour], color="#1f4e79", linewidth=1.2, label="セグメント")
    axis.plot([point[0] for point in contour], [-point[1] for point in contour], color="#1f4e79", linewidth=1.2)
    axis.set_aspect("equal", adjustable="box")
    axis.set_xlabel("z (mm)")
    axis.set_ylabel("r (mm)")
    axis.set_title(title)
    axis.legend(loc="best")
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def apply_outlier_warnings(row):
    holder = row.get("holder") or {}
    segments = holder.get("segments") or row.get("plot_segments") or []
    if not segments:
        return
    warnings = check_holder_outliers(
        segments,
        row.get("gauge_length"),
        row.get("standard") or "",
    )
    if not warnings:
        return
    extra = "; ".join(warnings)
    existing = row.get("warning") or ""
    row["warning"] = extra if not existing else existing + "; " + extra
    if row.get("status") not in {"failed", "timeout"}:
        row["status"] = "warning"


def classify(row):
    if row.get("status") == "timeout":
        return "timeout"
    if not row.get("exported"):
        return "failed"
    if row.get("warning") or row.get("status") == "warning":
        return "warning"
    return "success"


def worker_main(argv):
    cad_path, json_path, input_root, vendor, tolerance, max_segments, keep_plot = argv
    result = process_model(
        cad_path,
        input_root,
        vendor,
        tolerance=float(tolerance),
        max_segments=int(max_segments),
        keep_plot=keep_plot == "1",
    )
    Path(json_path).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


def run_isolated(task, json_path, timeout_sec, tolerance, max_segments, plots):
    json_path = Path(json_path)
    if json_path.exists():
        json_path.unlink()
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        str(task["cad"]),
        str(json_path),
        str(task["input_root"]),
        task["vendor"],
        str(tolerance),
        str(max_segments),
        "1" if plots else "0",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=str(ROOT),
            timeout=timeout_sec,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        return {
            "file": task["cad"].name,
            "path": str(task["cad"]),
            "vendor": task["vendor"],
            "status": "timeout",
            "confidence": "",
            "exported": False,
            "exclude_reason": "{}秒で打ち切りました".format(timeout_sec),
            "warning": "{}秒で打ち切りました".format(timeout_sec),
            "elapsed_ms": timeout_sec * 1000.0,
            "holder": None,
            "segment_count": 0,
        }
    if completed.returncode != 0 or not json_path.exists():
        detail = (completed.stderr or completed.stdout or "サブプロセスが失敗しました").strip().splitlines()
        message = detail[-1] if detail else "サブプロセスが失敗しました"
        return {
            "file": task["cad"].name,
            "path": str(task["cad"]),
            "vendor": task["vendor"],
            "status": "failed",
            "confidence": "low",
            "exported": False,
            "exclude_reason": message,
            "warning": message,
            "elapsed_ms": 0.0,
            "holder": None,
            "segment_count": 0,
        }
    return json.loads(json_path.read_text(encoding="utf-8"))


def parse_args(argv):
    parser = argparse.ArgumentParser(
        description="STEP から Fusion ホルダー JSON を作ります。低信頼とシャンク未検出は、既定で JSON に入れずレポートへ分けます。",
    )
    parser.add_argument("--input", required=True, help="STEP フォルダ。--per-subdir のときはメーカー親フォルダ")
    parser.add_argument("--output", required=True, help="JSON と CSV の出力フォルダ")
    parser.add_argument("--vendor", default=None, help="省略時は入力フォルダ名、またはサブフォルダ名")
    parser.add_argument("--per-subdir", action="store_true", help="直下の各サブフォルダをメーカーとして一括処理する")
    parser.add_argument("--workers", type=int, default=0, help="並列数。0 なら最大 16")
    parser.add_argument("--timeout", type=int, default=TIMEOUT_SEC, help="1 件あたりの制限秒。既定 60")
    parser.add_argument("--tol", type=float, default=0.02, help="セグメント簡略化の基準公差 mm。既定 0.02")
    parser.add_argument("--max-segments", type=int, default=60, help="セグメント上限。既定 60")
    parser.add_argument(
        "--exclude-low-confidence",
        action="store_true",
        help="低信頼とシャンク未検出を JSON から外す。既定でも同じ動作です",
    )
    parser.add_argument("--plots", action="store_true", help="レビュー PNG を出力する。既定は出力しない")
    parser.add_argument(
        "--gauge-db",
        action="append",
        default=[],
        help="ゲージライン CSV。複数指定可。未指定ならカットせずフルレングスで出力する",
    )
    parser.add_argument(
        "--cut-categories",
        action="append",
        default=[],
        help="カットする category_id。カンマ区切りまたは複数指定。--gauge-db 指定時に省略するとカットしない",
    )
    return parser.parse_args(argv)


def main(argv=None):
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "--worker":
        worker_main(argv[1:])
        return 0

    args = parse_args(argv)
    input_folder = Path(args.input)
    output_folder = Path(args.output)
    if not input_folder.is_dir():
        print("入力フォルダがありません: {}".format(input_folder), flush=True)
        return 2
    if args.tol <= 0.0 or args.max_segments < 1 or args.timeout < 1:
        print("--tol、--max-segments、--timeout は正の値にしてください", flush=True)
        return 2
    gauge_db = None
    cut_categories = parse_cut_categories(args.cut_categories)
    if args.gauge_db:
        try:
            gauge_db = load_gauge_dbs(args.gauge_db)
        except (OSError, ValueError) as error:
            print(str(error), flush=True)
            return 2

    output_folder.mkdir(parents=True, exist_ok=True)
    worker_dir = output_folder / "_workers"
    if worker_dir.exists():
        shutil.rmtree(worker_dir)
    worker_dir.mkdir(parents=True, exist_ok=True)
    plot_dir = output_folder / "plots"
    if args.plots:
        if plot_dir.exists():
            shutil.rmtree(plot_dir)
        plot_dir.mkdir(parents=True, exist_ok=True)

    tasks = collect_jobs(input_folder, args.per_subdir, args.vendor)
    workers = worker_count(args.workers or None)
    print("files {} workers {} timeout {}".format(len(tasks), workers, args.timeout), flush=True)
    print(
        "exclude-low-confidence {}".format("on" if args.exclude_low_confidence else "default-on"),
        flush=True,
    )
    started = time.perf_counter()
    rows = [None] * len(tasks)

    def run_one(index, task):
        json_path = worker_dir / "{:04d}.json".format(index)
        try:
            row = run_isolated(task, json_path, args.timeout, args.tol, args.max_segments, args.plots)
        except Exception as error:
            row = {
                "file": task["cad"].name,
                "path": str(task["cad"]),
                "vendor": task["vendor"],
                "status": "failed",
                "confidence": "low",
                "exported": False,
                "exclude_reason": "{}: {}".format(type(error).__name__, error),
                "warning": "{}: {}".format(type(error).__name__, error),
                "holder": None,
                "segment_count": 0,
                "elapsed_ms": 0.0,
            }
            traceback.print_exc()
        # 既定でも低信頼は JSON に入れない。フラグは同じ動作を明示する。
        if row.get("exported") and row.get("confidence") != "high":
            row["exported"] = False
            row["holder"] = None
            row["exclude_reason"] = row.get("exclude_reason") or "confidence が high ではありません"
        row["group"] = task["group"]
        row["file"] = task["cad"].name
        row["path"] = str(task["cad"])
        return index, row

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(run_one, index, task) for index, task in enumerate(tasks)]
        done = 0
        for future in as_completed(futures):
            index, row = future.result()
            rows[index] = row
            done += 1
            print(
                "[{}/{}] {} {} {}".format(done, len(tasks), classify(row), row.get("group", ""), row.get("file", "")),
                flush=True,
            )

    grouped = {}
    issues = []
    review_rows = []
    gauge_counts = {"cut": 0, "category_skipped": 0, "review": 0}
    for row in rows:
        if gauge_db is not None:
            segments = []
            if row.get("holder"):
                segments = row["holder"].get("segments") or []
            elif row.get("plot_segments"):
                segments = row.get("plot_segments") or []
            decision = decide_row(
                gauge_db,
                row.get("file", ""),
                segments,
                cut_categories,
                vendor=row.get("vendor"),
            )
            row["gauge_db_status"] = decision["status"]
            if decision["status"] in {"NOT_FOUND", "DB_NEEDS_REVIEW"}:
                review_rows.append({
                    "file": row.get("file", ""),
                    "model_norm": decision["model_norm"],
                    "status": decision["status"],
                    "reason": decision["reason"],
                })
                gauge_counts["review"] += 1
            elif decision["category_skipped"]:
                gauge_counts["category_skipped"] += 1
            elif decision["cut"] and row.get("exported") and row.get("holder"):
                holder, cut = apply_holder_cut(row["holder"], decision["gauge_length_mm"])
                if cut:
                    row["holder"] = holder
                    row["gauge_length"] = holder["gaugeLength"]
                    row["segment_count"] = len(holder["segments"])
                    if row.get("plot_segments"):
                        row["plot_segments"] = holder["segments"]
                    gauge_counts["cut"] += 1
        apply_outlier_warnings(row)
        if args.plots and row.get("plot_dense") and row.get("plot_segments"):
            png_name = "{}_{}.png".format(row.get("group", "holder"), Path(row["file"]).stem)
            save_plot(
                plot_dir / png_name,
                row["plot_dense"],
                row["plot_segments"],
                "{}  segs={}".format(row["file"], row.get("segment_count", "")),
            )
        row.pop("plot_dense", None)
        row.pop("plot_segments", None)
        if row.get("exported") and row.get("holder"):
            grouped.setdefault(row["group"], []).append(row["holder"])
        if classify(row) != "success":
            issues.append(row)

    written = []
    for group, holders in grouped.items():
        holders.sort(key=lambda item: item["description"].lower())
        out_path = output_folder / "{}.json".format(group)
        write_library(out_path, holders)
        written.append(out_path)

    write_csv(output_folder / "summary.csv", rows)
    write_csv(output_folder / "issues.csv", issues)
    if gauge_db is not None:
        write_review_log(output_folder / "gauge_db_review_log.csv", review_rows)
    if worker_dir.exists():
        shutil.rmtree(worker_dir)

    counts = {"success": 0, "warning": 0, "failed": 0, "timeout": 0}
    for row in rows:
        counts[classify(row)] += 1
    wall_ms = (time.perf_counter() - started) * 1000.0
    print(
        "success {} warning {} failed {} timeout {} wall_ms {:.0f}".format(
            counts["success"],
            counts["warning"],
            counts["failed"],
            counts["timeout"],
            wall_ms,
        ),
        flush=True,
    )
    if gauge_db is not None:
        print(
            "gauge total {} cut {} category_skipped {} review {}".format(
                len(rows),
                gauge_counts["cut"],
                gauge_counts["category_skipped"],
                gauge_counts["review"],
            ),
            flush=True,
        )
    for path in written:
        print("wrote {}".format(path), flush=True)
    return 0 if counts["failed"] == 0 and counts["timeout"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
