# ゲージライン CSV を読み、型番照合と先端側のセグメントカットを行う。
# セグメントは先端側が先頭で、高さの合計がゲージ長になる。

from __future__ import annotations

import csv
import re
from pathlib import Path

import yaml

GAUGE_EPS_MM = 0.001
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MATCHING_RULES = PROJECT_ROOT / "config" / "model_matching.yaml"
ROUND_DIGITS = 3
REVIEW_FIELDS = ["file", "model_norm", "status", "reason"]
SHANK_PREFIX_RE = re.compile(
    r"^(?:HSK-?[A-Z]?\d+|BBT\d+|BT\d+|CAT\d+|CAPTO\d+|PSC\d+|SK\d+|NT\d+|A\d{2,3}|E\d{2,3}|C\d+)[-_.\s]+",
    re.IGNORECASE,
)
HEX_HASH_RE = re.compile(r"^[0-9A-F]{16,}$")
ZERO_ID_RE = re.compile(r"^0+\d+$")


def normalize_model(text):
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def _stem_name(model_name):
    text = str(model_name or "")
    lower = text.lower()
    for suffix in (".step", ".stp"):
        if lower.endswith(suffix):
            return text[: -len(suffix)]
    return text


def _skip_token(token):
    norm = normalize_model(token)
    if not norm:
        return True
    return bool(HEX_HASH_RE.match(norm) or ZERO_ID_RE.match(norm))


def _empty_rules():
    return {"default": [], "vendors": {}}


def _pattern_list(value):
    if value is None:
        return []
    if isinstance(value, dict):
        value = value.get("strip_patterns") or []
    if isinstance(value, str):
        return [value] if value else []
    patterns = []
    for item in value or []:
        if isinstance(item, str) and item:
            patterns.append(item)
    return patterns


def load_matching_rules(path=None):
    rules_path = Path(path) if path else DEFAULT_MATCHING_RULES
    if not rules_path.is_file():
        return _empty_rules()
    with rules_path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    vendors = {}
    raw_vendors = data.get("vendors") or {}
    if isinstance(raw_vendors, dict):
        for name, value in raw_vendors.items():
            if name:
                vendors[str(name)] = _pattern_list(value)
    return {
        "default": _pattern_list(data.get("default")),
        "vendors": vendors,
    }


def _vendor_patterns(rules, vendor):
    rules = rules or _empty_rules()
    patterns = list(rules.get("default") or [])
    vendors = rules.get("vendors") or {}
    if vendor:
        wanted = str(vendor).strip().lower()
        for name, items in vendors.items():
            if str(name).strip().lower() == wanted:
                patterns.extend(items or [])
                break
    else:
        for items in vendors.values():
            patterns.extend(items or [])
    unique = []
    for pattern in patterns:
        if pattern not in unique:
            unique.append(pattern)
    return unique


def _add_candidate(candidates, text):
    norm = normalize_model(text)
    if norm and norm not in candidates:
        candidates.append(norm)


def _add_stem_candidates(candidates, stem):
    _add_candidate(candidates, stem)
    if "__" in stem:
        for token in stem.split("__"):
            if _skip_token(token):
                continue
            _add_candidate(candidates, token)


def _stripped_stems(stem, patterns):
    variants = []
    seen = {stem}
    queue = [stem]
    while queue:
        current = queue.pop(0)
        for pattern in patterns:
            updated = re.sub(pattern, "", current, flags=re.IGNORECASE)
            if updated and updated not in seen:
                seen.add(updated)
                variants.append(updated)
                queue.append(updated)
    return variants


def filename_candidates(model_name, vendor=None, rules=None):
    stem = _stem_name(model_name)
    candidates = []
    _add_stem_candidates(candidates, stem)
    patterns = _vendor_patterns(rules if rules is not None else load_matching_rules(), vendor)
    for stripped in _stripped_stems(stem, patterns):
        _add_stem_candidates(candidates, stripped)
    return candidates


def strip_shank_prefix(model_raw):
    text = (model_raw or "").strip()
    stripped = SHANK_PREFIX_RE.sub("", text, count=1)
    if not stripped or stripped == text:
        return ""
    return normalize_model(stripped)


def _truthy(value):
    return str(value or "").strip().lower() in {"1", "true", "yes", "y"}


def _gauge_value(value):
    text = str(value or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if number <= 0.0:
        return None
    return number


def _same_gauge(left, right):
    return abs(float(left) - float(right)) <= GAUGE_EPS_MM


def load_gauge_dbs(paths, rules_path=None):
    rows = []
    for path in paths:
        csv_path = Path(path)
        if not csv_path.is_file():
            raise FileNotFoundError("ゲージライン CSV がありません: {}".format(csv_path))
        with csv_path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or "model_norm" not in reader.fieldnames:
                raise ValueError("model_norm 列がありません: {}".format(csv_path))
            for raw in reader:
                model_norm = normalize_model(raw.get("model_norm") or raw.get("model_raw") or "")
                if not model_norm:
                    continue
                rows.append({
                    "model_raw": (raw.get("model_raw") or "").strip(),
                    "model_norm": model_norm,
                    "category_id": (raw.get("category_id") or "").strip(),
                    "gauge_length_mm": _gauge_value(raw.get("gauge_length_mm")),
                    "needs_review": _truthy(raw.get("needs_review")),
                    "source": str(csv_path),
                })
    grouped = {}
    fallback = {}
    categories = {}
    for row in rows:
        grouped.setdefault(row["model_norm"], []).append(row)
        stripped = strip_shank_prefix(row["model_raw"])
        if stripped:
            fallback.setdefault(stripped, []).append(row)
        category = row["category_id"]
        categories[category] = categories.get(category, 0) + 1
    return {
        "rows": rows,
        "grouped": grouped,
        "fallback": fallback,
        "categories": categories,
        "matching_rules": load_matching_rules(rules_path),
    }


def _resolve_matches(matches, model_norm):
    accepted = [row for row in matches if not row["needs_review"] and row["gauge_length_mm"] is not None]
    if not accepted:
        return {
            "model_norm": model_norm,
            "status": "DB_NEEDS_REVIEW",
            "reason": "needs_review=True の行しかないか、有効なゲージ長がありません",
            "gauge_length_mm": None,
            "category_id": "",
            "category_ids": [],
        }
    gauge = accepted[0]["gauge_length_mm"]
    categories = []
    for row in accepted:
        if not _same_gauge(row["gauge_length_mm"], gauge):
            return {
                "model_norm": model_norm,
                "status": "DB_NEEDS_REVIEW",
                "reason": "同一型番でゲージ長が矛盾しています",
                "gauge_length_mm": None,
                "category_id": "",
                "category_ids": [],
            }
        if row["category_id"] and row["category_id"] not in categories:
            categories.append(row["category_id"])
    return {
        "model_norm": model_norm,
        "status": "OK",
        "reason": "",
        "gauge_length_mm": gauge,
        "category_id": categories[0] if categories else "",
        "category_ids": categories,
    }


def lookup_model(database, model_name, vendor=None):
    rules = (database or {}).get("matching_rules")
    if rules is None:
        rules = load_matching_rules()
    candidates = filename_candidates(model_name, vendor=vendor, rules=rules)
    grouped = (database or {}).get("grouped", {})
    fallback = (database or {}).get("fallback", {})
    for candidate in candidates:
        matches = list(grouped.get(candidate) or [])
        if matches:
            return _resolve_matches(matches, candidate)
    for candidate in candidates:
        matches = list(fallback.get(candidate) or [])
        if matches:
            return _resolve_matches(matches, candidate)
    model_norm = candidates[0] if candidates else normalize_model(model_name)
    return {
        "model_norm": model_norm,
        "status": "NOT_FOUND",
        "reason": "DB 内に該当型番が見つかりません",
        "gauge_length_mm": None,
        "category_id": "",
        "category_ids": [],
    }


def segment_length(segments):
    return sum(float(item["height"]) for item in segments)


def _round3(value):
    return round(float(value) + 0.0, ROUND_DIGITS)


def trim_segments_to_gauge(segments, gauge_length_mm):
    target = float(gauge_length_mm)
    full = segment_length(segments)
    if not segments or full <= target + GAUGE_EPS_MM:
        return [dict(item) for item in segments], False
    cut_from_tip = full - target
    kept = []
    cursor = 0.0
    for item in segments:
        height = float(item["height"])
        lower = float(item["lower-diameter"])
        upper = float(item["upper-diameter"])
        start = cursor
        end = cursor + height
        cursor = end
        if end <= cut_from_tip + 1.0e-9:
            continue
        if start < cut_from_tip < end - 1.0e-12:
            ratio = (cut_from_tip - start) / height
            lower = lower + ratio * (upper - lower)
            height = end - cut_from_tip
        kept.append({
            "height": height,
            "lower-diameter": lower,
            "upper-diameter": upper,
        })
    if not kept:
        return [dict(item) for item in segments], False
    rounded = []
    for item in kept:
        height = _round3(item["height"])
        if height <= 0.0:
            continue
        rounded.append({
            "height": height,
            "lower-diameter": _round3(item["lower-diameter"]),
            "upper-diameter": _round3(item["upper-diameter"]),
        })
    if not rounded:
        return [dict(item) for item in segments], False
    target_rounded = _round3(target)
    drift = _round3(target_rounded - sum(item["height"] for item in rounded))
    rounded[-1]["height"] = _round3(rounded[-1]["height"] + drift)
    if rounded[-1]["height"] <= 0.0:
        return [dict(item) for item in segments], False
    return rounded, True


def apply_holder_cut(holder, gauge_length_mm):
    trimmed, cut = trim_segments_to_gauge(holder.get("segments") or [], gauge_length_mm)
    if not cut:
        return holder, False
    updated = dict(holder)
    updated["segments"] = trimmed
    updated["gaugeLength"] = _round3(gauge_length_mm)
    names = ["segment_{}_height".format(index) for index in range(1, len(trimmed) + 1)]
    expressions = dict(updated.get("expressions") or {})
    for key in list(expressions):
        if str(key).startswith("segment_") and str(key).endswith("_height"):
            del expressions[key]
    expressions["tool_holderGaugeLength"] = " + ".join(names)
    updated["expressions"] = expressions
    return updated, True


def decide_row(database, file_name, segments, cut_categories, vendor=None):
    lookup = lookup_model(database, Path(file_name).stem, vendor=vendor)
    category_set = set(cut_categories or [])
    decision = {
        "model_norm": lookup["model_norm"],
        "status": lookup["status"],
        "reason": lookup["reason"],
        "category_id": lookup["category_id"],
        "category_ids": list(lookup.get("category_ids") or []),
        "gauge_length_mm": lookup["gauge_length_mm"],
        "cut": False,
        "category_skipped": False,
        "segments": segments,
    }
    if lookup["status"] != "OK":
        return decision
    category_ids = list(lookup.get("category_ids") or [])
    if not category_ids and lookup.get("category_id"):
        category_ids = [lookup["category_id"]]
    selected = [item for item in category_ids if item in category_set]
    rejected = [item for item in category_ids if item not in category_set]
    if selected and rejected:
        decision["status"] = "DB_NEEDS_REVIEW"
        decision["reason"] = "同一型番でカット対象の category_id が混在しています"
        return decision
    if not selected:
        decision["category_skipped"] = True
        decision["reason"] = "category_id がカット対象ではありません"
        return decision
    trimmed, cut = trim_segments_to_gauge(segments or [], lookup["gauge_length_mm"])
    decision["segments"] = trimmed
    decision["cut"] = cut
    if not cut:
        decision["reason"] = "全長がゲージ長以下のためカットしません"
    return decision


def write_review_log(path, rows):
    path = Path(path)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "file": row.get("file", ""),
                "model_norm": row.get("model_norm", ""),
                "status": row.get("status", ""),
                "reason": row.get("reason", ""),
            })


def parse_cut_categories(values):
    categories = []
    for value in values or []:
        for part in str(value).split(","):
            text = part.strip()
            if text and text not in categories:
                categories.append(text)
    return categories
