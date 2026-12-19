# ホルダーセグメントから Fusion ツールライブラリ互換 JSON を作る。
# スキーマは Fusion ホルダーライブラリの version 37 に合わせる。

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = Path(__file__).resolve().parent
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

GUID_NAMESPACE = uuid.UUID("8f3c1d2a-6b47-4e91-9c0a-2f7b5d8e1a34")
HASH_SUFFIX = re.compile(r"(?:__[0-9A-Fa-f]{8,})+$")
TIMEOUT_SEC = 60
ASCII_MAP = str.maketrans({
    "Ø": "O",
    "ø": "O",
    "Φ": "O",
    "φ": "O",
    "×": "x",
    "–": "-",
    "—": "-",
    "−": "-",
})


def list_cad(folder, recursive=True):
    folder = Path(folder)
    if recursive:
        files = [
            path for path in folder.rglob("*")
            if path.is_file() and path.suffix.lower() in (".stp", ".step")
        ]
    else:
        files = [
            path for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() in (".stp", ".step")
        ]
    files.sort(key=lambda path: str(path).lower())
    return files


def ascii_description(path):
    stem = Path(path).stem
    stem = HASH_SUFFIX.sub("", stem)
    stem = stem.translate(ASCII_MAP)
    stem = unicodedata.normalize("NFKD", stem)
    stem = stem.encode("ascii", "ignore").decode("ascii")
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem or "holder"


def relative_key(path, input_root):
    path = Path(path).resolve()
    root = Path(input_root).resolve()
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = Path(path.name)
    return str(rel).replace("\\", "/")


def make_guid(vendor, key):
    return str(uuid.uuid5(GUID_NAMESPACE, "{}|{}".format(vendor, key)))


def make_reference_guid(guid, vendor, key):
    digest = hashlib.sha1("ref|{}|{}|{}".format(guid, vendor, key).encode("utf-8")).hexdigest()
    ref = "00000000-0000-0000-0000-{}".format(digest[:12])
    if ref.replace("-", "") == guid.replace("-", "")[-12:]:
        digest = hashlib.sha1("ref2|{}|{}".format(guid, key).encode("utf-8")).hexdigest()
        ref = "00000000-0000-0000-0000-{}".format(digest[:12])
    return ref


def json_number(value):
    number = float(value)
    rounded = round(number, 3)
    if abs(rounded - round(rounded)) < 1.0e-9:
        return str(int(round(rounded)))
    text = "{:.3f}".format(rounded).rstrip("0").rstrip(".")
    return text


def _dump_value(value, indent):
    pad = " " * indent
    inner = " " * (indent + 4)
    if isinstance(value, dict):
        if not value:
            return "{}"
        lines = ["{"]
        items = list(value.items())
        for index, (key, item) in enumerate(items):
            comma = "," if index < len(items) - 1 else ""
            lines.append('{}"{}": {}{}'.format(inner, key, _dump_value(item, indent + 4), comma))
        lines.append(pad + "}")
        return "\n".join(lines)
    if isinstance(value, list):
        if not value:
            return "[]"
        lines = ["["]
        for index, item in enumerate(value):
            comma = "," if index < len(value) - 1 else ""
            dumped = _dump_value(item, indent + 4)
            if "\n" in dumped:
                lines.append(inner + dumped + comma)
            else:
                lines.append(inner + dumped + comma)
        lines.append(pad + "]")
        return "\n".join(lines)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return json_number(value)
    return json.dumps(value, ensure_ascii=False)


def dumps_fusion(payload):
    text = _dump_value(payload, 0)
    return text.replace("\n", "\r\n") + "\r\n"


def build_holder(description, vendor, segments, gauge_length, guid, reference_guid, last_modified=None):
    names = ["segment_{}_height".format(index) for index in range(1, len(segments) + 1)]
    holder = {
        "description": description,
        "expressions": {
            "tool_holderGaugeLength": " + ".join(names),
        },
        "gaugeLength": round(float(gauge_length), 3),
        "guid": guid,
        "last_modified": int(time.time() * 1000) if last_modified is None else int(last_modified),
        "product-id": "",
        "product-link": "",
        "reference_guid": reference_guid,
        "segments": [
            {
                "height": item["height"],
                "lower-diameter": item["lower-diameter"],
                "upper-diameter": item["upper-diameter"],
            }
            for item in segments
        ],
        "type": "holder",
        "unit": "millimeters",
        "vendor": vendor,
    }
    return holder


def process_model(cad_path, input_root, vendor="", tolerance=0.02, max_segments=60, keep_plot=False):
    from holder_segments import check_points_to_zr, simplify_holder
    from shank_orientation import detect_orientation
    from spun_profile import analyze_step

    cad_path = Path(cad_path)
    started = time.perf_counter()
    profile_result = analyze_step(str(cad_path), keep_shape=True, keep_edges=True)
    shape = profile_result.pop("shape")
    check_points = profile_result.pop("check_points")
    profile_result.pop("edges", None)
    detected = detect_orientation(
        profile_result["profile"],
        shape=shape,
        origin=profile_result["origin"],
        axis=profile_result["direction"],
    )
    phase1_warning = profile_result.get("warning") or ""
    orient_warning = detected.get("warning") or ""
    confidence = detected.get("confidence") or "low"
    status = profile_result.get("status") or "ok"
    if not detected.get("standard"):
        status = "failed"
    result = {
        "file": cad_path.name,
        "path": str(cad_path),
        "vendor": vendor,
        "status": status,
        "phase1_status": profile_result.get("status") or "ok",
        "phase1_warning": phase1_warning,
        "confidence": confidence,
        "standard": detected.get("standard") or "",
        "family": detected.get("family") or "",
        "shank_side": detected.get("shank_side") or "",
        "warning": " / ".join(text for text in (phase1_warning, orient_warning) if text),
        "exported": False,
        "exclude_reason": "",
        "gauge_length": detected.get("gauge_length"),
        "segment_count": 0,
        "undercut": None,
        "outward": None,
        "gauge_error": None,
        "tolerance": None,
        "elapsed_ms": 0.0,
        "holder": None,
        "description": ascii_description(cad_path),
    }
    if status == "failed" or confidence != "high":
        result["exclude_reason"] = "confidence が high ではないか、判定に失敗しました"
        result["elapsed_ms"] = (time.perf_counter() - started) * 1000.0
        return result

    check_zr = check_points_to_zr(
        check_points,
        profile_result["origin"],
        profile_result["direction"],
        detected["tip_z"],
        detected["shank_side"],
        detected["gauge_length"],
    )
    simplified = simplify_holder(
        detected["normalized_profile"],
        detected["gauge_length"],
        check_zr=check_zr,
        tolerance=tolerance,
        max_segments=max_segments,
    )
    key = relative_key(cad_path, input_root)
    guid = make_guid(vendor, key)
    reference_guid = make_reference_guid(guid, vendor, key)
    holder = build_holder(
        result["description"],
        vendor,
        simplified["segments"],
        simplified["gauge_length"],
        guid,
        reference_guid,
    )
    result.update({
        "exported": True,
        "gauge_length": simplified["gauge_length"],
        "segment_count": simplified["segment_count"],
        "undercut": simplified["undercut"],
        "outward": simplified["outward"],
        "gauge_error": simplified["gauge_error"],
        "tolerance": simplified["tolerance"],
        "holder": holder,
        "elapsed_ms": (time.perf_counter() - started) * 1000.0,
        "phase1_flag": bool(phase1_warning),
        "shank_side": detected.get("shank_side") or "",
    })
    if keep_plot:
        result["plot_dense"] = simplified["dense_profile"]
        result["plot_segments"] = simplified["segments"]
    return result


def worker_count(requested=None):
    if requested:
        return max(1, int(requested))
    cores = os.cpu_count() or 1
    return max(1, min(16, cores - 2 if cores > 2 else 1))


def _worker_main(cad_path, json_path, input_root, vendor):
    result = process_model(cad_path, input_root, vendor)
    Path(json_path).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


def run_isolated(cad_path, json_path, input_root, vendor, timeout_sec=TIMEOUT_SEC):
    json_path = Path(json_path)
    if json_path.exists():
        json_path.unlink()
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        str(cad_path),
        str(json_path),
        str(input_root),
        vendor,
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
            "file": Path(cad_path).name,
            "path": str(cad_path),
            "vendor": vendor,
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
        return {
            "file": Path(cad_path).name,
            "path": str(cad_path),
            "vendor": vendor,
            "status": "failed",
            "confidence": "low",
            "exported": False,
            "exclude_reason": detail[-1] if detail else "サブプロセスが失敗しました",
            "warning": detail[-1] if detail else "サブプロセスが失敗しました",
            "elapsed_ms": 0.0,
            "holder": None,
            "segment_count": 0,
        }
    return json.loads(json_path.read_text(encoding="utf-8"))


def write_library(path, holders):
    payload = {"data": holders, "version": 37}
    Path(path).write_bytes(dumps_fusion(payload).encode("utf-8"))


def collect_jobs(input_folder, per_subfolder, vendor_override):
    input_folder = Path(input_folder)
    jobs = []
    if per_subfolder:
        folders = sorted([path for path in input_folder.iterdir() if path.is_dir()], key=lambda path: path.name)
        for folder in folders:
            vendor = vendor_override if vendor_override is not None else folder.name
            for cad in list_cad(folder, recursive=True):
                jobs.append({
                    "cad": cad,
                    "group": folder.name,
                    "input_root": folder,
                    "vendor": vendor,
                })
    else:
        vendor = vendor_override if vendor_override is not None else input_folder.name
        for cad in list_cad(input_folder, recursive=True):
            jobs.append({
                "cad": cad,
                "group": input_folder.name,
                "input_root": input_folder,
                "vendor": vendor,
            })
    return jobs


def run_batch(input_folder, output_folder, per_subfolder=False, vendor=None, jobs=None, timeout_sec=TIMEOUT_SEC):
    input_folder = Path(input_folder)
    output_folder = Path(output_folder)
    output_folder.mkdir(parents=True, exist_ok=True)
    worker_dir = output_folder / "_workers"
    if worker_dir.exists():
        shutil.rmtree(worker_dir)
    worker_dir.mkdir(parents=True, exist_ok=True)
    tasks = collect_jobs(input_folder, per_subfolder, vendor)
    workers = worker_count(jobs)
    print("files", len(tasks), "jobs", workers, "timeout", timeout_sec, flush=True)
    started = time.perf_counter()
    rows = [None] * len(tasks)

    def run_one(index, task):
        json_path = worker_dir / "{:04d}.json".format(index)
        try:
            row = run_isolated(task["cad"], json_path, task["input_root"], task["vendor"], timeout_sec)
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
            if (not row.get("exported")) or done % 25 == 0 or done == len(tasks):
                print(
                    "{}/{}".format(done, len(tasks)),
                    row.get("status", ""),
                    row.get("group", ""),
                    row.get("file", ""),
                    row.get("segment_count", ""),
                    row.get("elapsed_ms", ""),
                    row.get("exclude_reason", "") or row.get("warning", ""),
                    flush=True,
                )

    grouped = {}
    excluded = []
    for row in rows:
        if row.get("exported") and row.get("holder"):
            grouped.setdefault(row["group"], []).append(row["holder"])
        else:
            excluded.append(row)
    written = []
    for group, holders in grouped.items():
        holders.sort(key=lambda item: item["description"].lower())
        out_path = output_folder / "{}.json".format(group)
        write_library(out_path, holders)
        written.append(out_path)
    wall_ms = (time.perf_counter() - started) * 1000.0
    return {
        "rows": rows,
        "excluded": excluded,
        "written": written,
        "wall_ms": wall_ms,
        "jobs": workers,
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description="STEP から Fusion ホルダー JSON を作る")
    parser.add_argument("input_folder")
    parser.add_argument("--out", default="")
    parser.add_argument("--per-subfolder", action="store_true")
    parser.add_argument("--vendor", default=None)
    parser.add_argument("--jobs", type=int, default=0)
    parser.add_argument("--timeout", type=int, default=TIMEOUT_SEC)
    return parser.parse_args(argv)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "--worker":
        _worker_main(argv[1], argv[2], argv[3], argv[4] if len(argv) > 4 else "")
        return
    args = parse_args(argv)
    input_folder = Path(args.input_folder)
    output_folder = Path(args.out) if args.out else input_folder.parent
    result = run_batch(
        input_folder,
        output_folder,
        per_subfolder=args.per_subfolder,
        vendor=args.vendor,
        jobs=args.jobs or None,
        timeout_sec=args.timeout,
    )
    print(
        "wrote",
        len(result["written"]),
        "excluded",
        len(result["excluded"]),
        "wall_ms",
        "{:.0f}".format(result["wall_ms"]),
        flush=True,
    )


if __name__ == "__main__":
    main()
