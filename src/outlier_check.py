# 生成済みホルダーの外れ値を見て、要レビュー用の警告文を返す。
# セグメント生成や JSON 出力はここでは行わない。

from __future__ import annotations

import re

GAUGE_MIN_MM = 15.0
GAUGE_MAX_MM = 450.0
FLANGE_EXPAND_RATIO = 2.2
FLANGE_EXPAND_FLOOR_MM = 140.0
UNKNOWN_MAX_DIAMETER_MM = 200.0
SPIKE_HEIGHT_MM = 2.5
SPIKE_JUMP_MM = 20.0
SEGMENT_COUNT_MIN = 2
SEGMENT_COUNT_MAX = 300

HSK_FLANGE_MM = {
    25: 25.0,
    32: 32.0,
    40: 40.0,
    50: 50.0,
    63: 63.0,
    80: 80.0,
    100: 100.0,
    125: 125.0,
}
FLANGE_724_MM = {
    30: 50.0,
    35: 53.0,
    40: 63.55,
    50: 100.0,
    60: 155.0,
}
PSC_FLANGE_MM = {
    32: 32.0,
    40: 40.0,
    50: 50.0,
    63: 63.0,
    80: 80.0,
    100: 100.0,
}
CAPTO_FLANGE_MM = {
    "C3": 32.0,
    "C4": 40.0,
    "C5": 50.0,
    "C6": 63.0,
    "C8": 80.0,
    "C10": 100.0,
}
KM_FLANGE_MM = {
    32: 32.0,
    40: 40.0,
    50: 50.0,
    63: 63.0,
    80: 80.0,
    100: 100.0,
}


def _as_float(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _segment_diameter(segment):
    lower = _as_float(segment.get("lower-diameter"))
    upper = _as_float(segment.get("upper-diameter"))
    values = [item for item in (lower, upper) if item is not None]
    if not values:
        return None
    return max(values)


def nominal_flange_diameter(standard):
    text = str(standard or "").strip().upper().replace(" ", "")
    if not text:
        return None
    if text in CAPTO_FLANGE_MM:
        return CAPTO_FLANGE_MM[text]
    match = re.fullmatch(r"HSK-?[A-F]?(\d+)", text)
    if match:
        return HSK_FLANGE_MM.get(int(match.group(1)))
    match = re.fullmatch(r"(?:7/24-|BT|SK|CAT|NT|DV)?(\d+)", text)
    if match and (text.startswith("7/24-") or text[:2] in {"BT", "SK", "CA", "NT", "DV"} or text.isdigit()):
        size = int(match.group(1))
        if text.startswith("7/24-") or text[:2] in {"BT", "SK", "NT", "DV"} or text.startswith("CAT"):
            return FLANGE_724_MM.get(size)
    match = re.fullmatch(r"(?:PSC|CAPTO)(\d+)", text)
    if match:
        return PSC_FLANGE_MM.get(int(match.group(1)))
    match = re.fullmatch(r"KM(\d+)", text)
    if match:
        return KM_FLANGE_MM.get(int(match.group(1)))
    return None


def _max_diameter(segments):
    found = []
    for segment in segments or []:
        diameter = _segment_diameter(segment)
        if diameter is not None:
            found.append(diameter)
    if not found:
        return None
    return max(found)


def check_holder_outliers(segments, gauge_length, standard, **_unused):
    warnings = []
    segments = list(segments or [])
    gauge = _as_float(gauge_length)
    if gauge is None or gauge < GAUGE_MIN_MM or gauge > GAUGE_MAX_MM:
        shown = "不明" if gauge is None else "{:.3f}".format(gauge)
        warnings.append(
            "ゲージ長が想定範囲外です: {} mm（{:.1f}〜{:.1f} mm）".format(shown, GAUGE_MIN_MM, GAUGE_MAX_MM)
        )

    max_diameter = _max_diameter(segments)
    flange = nominal_flange_diameter(standard)
    if max_diameter is not None:
        if flange is None:
            limit = UNKNOWN_MAX_DIAMETER_MM
            if max_diameter > limit:
                warnings.append(
                    "最大径が想定範囲外です: {:.3f} mm（規格不明のため {:.1f} mm 超）".format(max_diameter, limit)
                )
        else:
            limit = max(flange * FLANGE_EXPAND_RATIO, FLANGE_EXPAND_FLOOR_MM)
            if max_diameter > limit:
                warnings.append(
                    "最大径がフランジ径に対して大きすぎます: {:.3f} mm（{} の上限 {:.3f} mm）".format(
                        max_diameter,
                        standard or "規格",
                        limit,
                    )
                )

    for index in range(1, len(segments) - 1):
        height = _as_float(segments[index].get("height"))
        current = _segment_diameter(segments[index])
        previous = _segment_diameter(segments[index - 1])
        following = _segment_diameter(segments[index + 1])
        if height is None or current is None or previous is None or following is None:
            continue
        if height <= SPIKE_HEIGHT_MM and current >= previous + SPIKE_JUMP_MM and current >= following + SPIKE_JUMP_MM:
            warnings.append(
                "薄い円盤状の飛び出しがあります: セグメント {}、高さ {:.3f} mm、径 {:.3f} mm".format(
                    index + 1,
                    height,
                    current,
                )
            )
            break

    count = len(segments)
    if count <= SEGMENT_COUNT_MIN or count >= SEGMENT_COUNT_MAX:
        warnings.append(
            "セグメント数が想定範囲外です: {}（{} 以下、または {} 以上）".format(
                count,
                SEGMENT_COUNT_MIN,
                SEGMENT_COUNT_MAX,
            )
        )

    for index, segment in enumerate(segments, start=1):
        height = _as_float(segment.get("height"))
        lower = _as_float(segment.get("lower-diameter"))
        upper = _as_float(segment.get("upper-diameter"))
        if height is None or height <= 0.0 or lower is None or lower <= 0.0 or upper is None or upper <= 0.0:
            warnings.append("セグメント {} に非物理な高さまたは径があります".format(index))
            break
    return warnings
