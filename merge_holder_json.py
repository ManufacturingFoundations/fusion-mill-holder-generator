# 複数の Fusion ホルダー JSON を 1 つのライブラリへ結合する。

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from fusion_json import write_library  # noqa: E402

HOLDER_KEYS = [
    "description",
    "expressions",
    "gaugeLength",
    "guid",
    "last_modified",
    "product-id",
    "product-link",
    "reference_guid",
    "segments",
    "type",
    "unit",
    "vendor",
]


def schema_errors(payload, source):
    errors = []
    if not isinstance(payload, dict):
        return ["{} がオブジェクトではありません".format(source)]
    if payload.get("version") != 37:
        errors.append("{} version が 37 ではありません".format(source))
    data = payload.get("data")
    if not isinstance(data, list):
        errors.append("{} data が配列ではありません".format(source))
        return errors
    for index, holder in enumerate(data):
        label = "{}[{}]".format(source, index)
        if not isinstance(holder, dict):
            errors.append("{} がオブジェクトではありません".format(label))
            continue
        missing = [key for key in HOLDER_KEYS if key not in holder]
        if missing:
            errors.append("{} キー不足 {}".format(label, ",".join(missing)))
            continue
        if holder.get("type") != "holder" or holder.get("unit") != "millimeters":
            errors.append("{} type または unit が不正です".format(label))
        segments = holder.get("segments")
        if not isinstance(segments, list) or not segments:
            errors.append("{} segments が空です".format(label))
            continue
        height_sum = 0.0
        for segment in segments:
            height = float(segment.get("height", 0.0))
            if height <= 0.0:
                errors.append("{} に高さ 0 以下のセグメントがあります".format(label))
                break
            height_sum += height
        gauge = float(holder.get("gaugeLength", 0.0))
        if abs(round(height_sum, 3) - round(gauge, 3)) > 0.0005:
            errors.append("{} height 合計が gaugeLength と一致しません".format(label))
    return errors


def collect_inputs(paths):
    files = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(sorted(path.glob("*.json"), key=lambda item: item.name.lower()))
        elif path.is_file():
            files.append(path)
        else:
            raise FileNotFoundError(str(path))
    unique = []
    seen = set()
    for path in files:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique


def merge_holders(paths):
    chosen = {}
    order = []
    errors = []
    loaded = 0
    for path in paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        errors.extend(schema_errors(payload, path.name))
        if errors:
            continue
        for holder in payload["data"]:
            loaded += 1
            guid = holder["guid"]
            previous = chosen.get(guid)
            if previous is None:
                chosen[guid] = holder
                order.append(guid)
                continue
            newer = int(holder.get("last_modified") or 0) >= int(previous.get("last_modified") or 0)
            if newer:
                chosen[guid] = holder
    holders = [chosen[guid] for guid in order]
    holders.sort(key=lambda item: str(item.get("description", "")).lower())
    return holders, loaded, errors


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Fusion ホルダー JSON を 1 つのライブラリへ結合します")
    parser.add_argument("--input", nargs="+", required=True, help="JSON ファイル、または JSON を含むフォルダ")
    parser.add_argument("--output", required=True, help="結合後の JSON")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        paths = collect_inputs(args.input)
    except FileNotFoundError as error:
        print("入力がありません: {}".format(error), flush=True)
        return 2
    if not paths:
        print("結合する JSON がありません", flush=True)
        return 2
    holders, loaded, errors = merge_holders(paths)
    if errors:
        for error in errors[:20]:
            print(error, flush=True)
        print("schema_errors {}".format(len(errors)), flush=True)
        return 1
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    write_library(output, holders)
    written = json.loads(output.read_text(encoding="utf-8"))
    check = schema_errors(written, output.name)
    if check:
        for error in check[:20]:
            print(error, flush=True)
        return 1
    print(
        "inputs {} loaded {} unique {} wrote {}".format(len(paths), loaded, len(holders), output),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
