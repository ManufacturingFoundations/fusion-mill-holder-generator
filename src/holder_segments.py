# 先端原点のスパンプロファイルを、Fusion ホルダー互換のセグメントへ分割する。
# 単位は mm。垂直段差はセグメントにせず、前後の径差で表す。

from __future__ import annotations

import math

import numpy as np

Z_DUP_MM = 1.0e-4
STEP_Z_MM = 1.0e-3
STEP_SIDE_MM = 0.05
MEMBER_EPS_MM = 1.0e-6
VERTICAL_DR_MM = 1.0e-3
TIP_SNAP_MM = 1.0e-3
DP_TOL_MM = 0.02
UNDERCUT_LIMIT_MM = 0.0
UNDERCUT_EPS_MM = 1.0e-6
ROUND_DIGITS = 3
ROUND_STEP_MM = 0.001
MAX_SEGMENTS = 60
CORNER_DEG = 38.0
SLOPE_JUMP = 0.40
MICRO_STEP_MM = 0.05
STEEP_DZ_MM = 0.15
STEEP_DR_MM = 1.00
RELAX_TOLERANCES = (0.02, 0.03, 0.04, 0.05, 0.08, 0.10, 0.15, 0.20, 0.30, 0.40, 0.50, 0.60, 0.80, 1.00)
MAX_SAFETY_ITERS = 400


def _as_points(profile):
    points = []
    for item in profile:
        points.append((float(item[0]), float(item[1])))
    return points


def _radius_at(points, z):
    if not points:
        return 0.0
    if z <= points[0][0]:
        return points[0][1]
    if z >= points[-1][0]:
        return points[-1][1]
    index = 0
    for i, (pz, _radius) in enumerate(points):
        if pz <= z + 1.0e-12:
            index = i
        else:
            break
    z0, r0 = points[index]
    next_index = index + 1
    while next_index < len(points) and abs(points[next_index][0] - z0) <= Z_DUP_MM:
        next_index += 1
    if next_index >= len(points):
        return points[-1][1]
    z1, r1 = points[next_index]
    if z1 - z0 <= Z_DUP_MM:
        return r1
    t = (z - z0) / (z1 - z0)
    return r0 + t * (r1 - r0)


def preprocess_profile(profile, gauge_length):
    gauge_length = float(gauge_length)
    raw = sorted(_as_points(profile), key=lambda item: item[0])
    if len(raw) < 2:
        raise RuntimeError("プロファイル点が不足しています")

    cleaned = []
    for z, radius in raw:
        if cleaned and abs(z - cleaned[-1][0]) <= Z_DUP_MM:
            prev_z, prev_r = cleaned[-1]
            if abs(radius - prev_r) > 0.05:
                cleaned.append((prev_z, radius))
            elif radius > prev_r:
                cleaned[-1] = (prev_z, radius)
            continue
        cleaned.append((z, radius))

    if abs(cleaned[0][0]) <= TIP_SNAP_MM:
        cleaned[0] = (0.0, cleaned[0][1])
    elif cleaned[0][0] > 0.0:
        cleaned.insert(0, (0.0, cleaned[0][1]))
    else:
        radius0 = _radius_at(cleaned, 0.0)
        cleaned = [(0.0, radius0)] + [point for point in cleaned if point[0] > Z_DUP_MM]

    if cleaned[-1][0] < gauge_length - Z_DUP_MM:
        cleaned.append((gauge_length, cleaned[-1][1]))
    elif abs(cleaned[-1][0] - gauge_length) <= Z_DUP_MM:
        cleaned[-1] = (gauge_length, cleaned[-1][1])
    else:
        radius_g = _radius_at(cleaned, gauge_length)
        kept = [point for point in cleaned if point[0] < gauge_length - Z_DUP_MM]
        if kept and abs(kept[-1][0] - gauge_length) <= Z_DUP_MM:
            kept[-1] = (gauge_length, radius_g)
        else:
            kept.append((gauge_length, radius_g))
        cleaned = kept

    if cleaned[0][0] != 0.0:
        cleaned[0] = (0.0, cleaned[0][1])
    if abs(cleaned[-1][0] - gauge_length) > 1.0e-9:
        cleaned[-1] = (gauge_length, cleaned[-1][1])
    return convert_steep_steps(cleaned)


def convert_steep_steps(points):
    # 短い急斜面は垂直段差にし、大きい径が先に立つ側へ寄せて内側食い込みを防ぐ。
    if len(points) < 2:
        return points
    converted = [points[0]]
    for z1, r1 in points[1:]:
        z0, r0 = converted[-1]
        dz = z1 - z0
        dr = r1 - r0
        steep = dz > Z_DUP_MM and dz <= 0.25 and abs(dr) >= 0.80 and abs(dr) / dz >= 3.0
        if not steep:
            converted.append((z1, r1))
            continue
        if dr > 0.0:
            converted[-1] = (z0, r0)
            converted.append((z0, r1))
            converted.append((z1, r1))
        else:
            converted.append((z1, r0))
            converted.append((z1, r1))
    cleaned = []
    for z, radius in converted:
        if cleaned and abs(z - cleaned[-1][0]) <= Z_DUP_MM and abs(radius - cleaned[-1][1]) <= VERTICAL_DR_MM:
            if radius > cleaned[-1][1]:
                cleaned[-1] = (cleaned[-1][0], radius)
            continue
        cleaned.append((z, radius))
    return cleaned


def _turning_deg(prev_pt, point, next_pt):
    v1 = (point[0] - prev_pt[0], point[1] - prev_pt[1])
    v2 = (next_pt[0] - point[0], next_pt[1] - point[1])
    n1 = math.hypot(v1[0], v1[1])
    n2 = math.hypot(v2[0], v2[1])
    if n1 < 1.0e-12 or n2 < 1.0e-12:
        return 180.0
    dot = (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
    dot = max(-1.0, min(1.0, dot))
    return math.degrees(math.acos(dot))


def _slope(a, b):
    dz = b[0] - a[0]
    if abs(dz) <= Z_DUP_MM:
        return None
    return (b[1] - a[1]) / dz


def find_fixed_indices(points):
    fixed = {0, len(points) - 1}
    for i in range(len(points) - 1):
        dz = abs(points[i + 1][0] - points[i][0])
        dr = abs(points[i + 1][1] - points[i][1])
        vertical = dz <= Z_DUP_MM and dr > VERTICAL_DR_MM
        steep = dz <= STEEP_DZ_MM and dr >= STEEP_DR_MM
        if vertical or steep:
            fixed.add(i)
            fixed.add(i + 1)
    for i in range(1, len(points) - 1):
        if i in fixed:
            continue
        turn = _turning_deg(points[i - 1], points[i], points[i + 1])
        local_dr = max(abs(points[i][1] - points[i - 1][1]), abs(points[i + 1][1] - points[i][1]))
        if turn >= CORNER_DEG and local_dr >= 0.40:
            fixed.add(i)
            continue
        slope_a = _slope(points[i - 1], points[i])
        slope_b = _slope(points[i], points[i + 1])
        if slope_a is None or slope_b is None:
            continue
        span_a = abs(points[i][0] - points[i - 1][0])
        span_b = abs(points[i + 1][0] - points[i][0])
        if span_a >= 0.80 and span_b >= 0.80 and abs(slope_a - slope_b) >= SLOPE_JUMP:
            fixed.add(i)
    return fixed


def _perp_error(point, start, end):
    z, radius = point
    z1, r1 = start
    z2, r2 = end
    dz = z2 - z1
    dr = r2 - r1
    length = math.hypot(dz, dr)
    if length < 1.0e-12:
        return math.hypot(z - z1, radius - r1)
    return abs(dz * (radius - r1) - dr * (z - z1)) / length


def _douglas_peucker_span(points, i, j, tolerance, keep):
    if j <= i + 1:
        return
    worst = -1
    worst_err = 0.0
    start = points[i]
    end = points[j]
    for k in range(i + 1, j):
        err = _perp_error(points[k], start, end)
        if err > worst_err:
            worst_err = err
            worst = k
    if worst_err > tolerance and worst >= 0:
        keep.add(worst)
        _douglas_peucker_span(points, i, worst, tolerance, keep)
        _douglas_peucker_span(points, worst, j, tolerance, keep)


def simplify_between_fixed(points, fixed, tolerance):
    anchors = sorted(fixed)
    keep = set(anchors)
    for left, right in zip(anchors, anchors[1:]):
        _douglas_peucker_span(points, left, right, tolerance, keep)
    return [points[i] for i in sorted(keep)], set(sorted(keep))


def absorb_micro_steps(points, fixed_points, tolerance):
    pts = list(points)
    changed = True
    while changed and len(pts) > 2:
        changed = False
        for i in range(1, len(pts) - 1):
            z, radius = pts[i]
            if any(abs(z - fz) <= Z_DUP_MM and abs(radius - fr) <= VERTICAL_DR_MM for fz, fr in fixed_points):
                continue
            prev_pt = pts[i - 1]
            next_pt = pts[i + 1]
            step = max(abs(radius - prev_pt[1]), abs(radius - next_pt[1]))
            height = min(abs(z - prev_pt[0]), abs(next_pt[0] - z))
            if step > MICRO_STEP_MM and height > MICRO_STEP_MM:
                continue
            if _perp_error(pts[i], prev_pt, next_pt) > tolerance:
                continue
            del pts[i]
            changed = True
            break
    return pts


def points_to_segments(points):
    segments = []
    for i in range(len(points) - 1):
        z0, r0 = points[i]
        z1, r1 = points[i + 1]
        if z1 - z0 <= Z_DUP_MM:
            continue
        segments.append((z0, r0, z1, r1))
    return segments


def _segment_index(bounds, z):
    index = int(np.searchsorted(bounds, z, side="right") - 1)
    return max(0, min(index, len(bounds) - 2))


def _other_side_radius(zs, rs, z, current_r):
    near = np.abs(zs - z) <= Z_DUP_MM
    if not np.any(near):
        return None
    others = rs[near]
    far = others[np.abs(others - current_r) > 0.05]
    if far.size == 0:
        return None
    return float(far[int(np.argmin(np.abs(far - current_r)))])


def _segment_mask(zs, rs, z0, r0, z1, r1, prev_r, next_r):
    # 区間の外にある点は隣のセグメントへ渡す。段差面の途中半径は、どちらの弦にも載せない。
    mask = (zs >= z0 - MEMBER_EPS_MM) & (zs <= z1 + MEMBER_EPS_MM)
    if prev_r is not None and abs(prev_r - r0) > 0.05:
        at_start = np.abs(zs - z0) <= STEP_SIDE_MM
        nearer_prev = np.abs(rs - prev_r) + 1.0e-9 < np.abs(rs - r0)
        on_face = (rs > min(prev_r, r0) + 1.0e-6) & (rs < max(prev_r, r0) - 1.0e-6)
        mask &= ~(at_start & (nearer_prev | on_face))
    if next_r is not None and abs(next_r - r1) > 0.05:
        at_end = np.abs(zs - z1) <= STEP_SIDE_MM
        nearer_next = np.abs(rs - next_r) + 1.0e-9 < np.abs(rs - r1)
        on_face = (rs > min(next_r, r1) + 1.0e-6) & (rs < max(next_r, r1) - 1.0e-6)
        mask &= ~(at_end & (nearer_next | on_face))
    return mask


def measure_against_points(segments, zs, rs):
    if not segments or len(zs) == 0:
        return 0.0, 0.0, None
    zs = np.asarray(zs, dtype=float)
    rs = np.asarray(rs, dtype=float)
    max_under = 0.0
    max_over = 0.0
    worst = None
    for index, (z0, r0, z1, r1) in enumerate(segments):
        prev_r = segments[index - 1][3] if index > 0 and abs(segments[index - 1][2] - z0) <= STEP_Z_MM else None
        next_r = segments[index + 1][1] if index + 1 < len(segments) and abs(segments[index + 1][0] - z1) <= STEP_Z_MM else None
        if prev_r is None:
            prev_r = _other_side_radius(zs, rs, z0, r0)
        if next_r is None:
            next_r = _other_side_radius(zs, rs, z1, r1)
        mask = _segment_mask(zs, rs, z0, r0, z1, r1, prev_r, next_r)
        if not np.any(mask):
            continue
        span = max(z1 - z0, 1.0e-12)
        t = np.clip((zs[mask] - z0) / span, 0.0, 1.0)
        chord = r0 + t * (r1 - r0)
        under = rs[mask] - chord
        over = chord - rs[mask]
        local_under = float(np.max(under))
        local_over = float(np.max(over))
        if local_under > max_under:
            max_under = local_under
            if local_under > 0.0:
                worst_i = int(np.argmax(under))
                worst = (float(zs[mask][worst_i]), float(rs[mask][worst_i]), local_under)
        if local_over > max_over:
            max_over = local_over
    return max(0.0, max_under), max(0.0, max_over), worst


def _profile_arrays(points):
    zs = np.array([point[0] for point in points], dtype=float)
    rs = np.array([point[1] for point in points], dtype=float)
    return zs, rs


def _insert_point(points, z, radius):
    for i, (pz, pr) in enumerate(points):
        if abs(pz - z) <= Z_DUP_MM and abs(pr - radius) <= VERTICAL_DR_MM:
            if radius > pr:
                points[i] = (pz, radius)
            return points
        if abs(pz - z) <= Z_DUP_MM and radius <= pr + VERTICAL_DR_MM:
            return points
        if pz > z + Z_DUP_MM:
            points.insert(i, (z, radius))
            return points
    points.append((z, radius))
    return points


def _raise_outward(points, z, radius):
    for i in range(len(points) - 1):
        z0, r0 = points[i]
        z1, r1 = points[i + 1]
        if z < z0 - Z_DUP_MM or z > z1 + Z_DUP_MM:
            continue
        if z1 - z0 <= Z_DUP_MM:
            if radius > max(r0, r1):
                points[i] = (z0, max(r0, radius))
                points[i + 1] = (z1, max(r1, radius))
            continue
        t = (z - z0) / (z1 - z0)
        chord = r0 + t * (r1 - r0)
        if radius <= chord + UNDERCUT_EPS_MM:
            continue
        lift = radius - chord
        points[i] = (z0, r0 + lift)
        points[i + 1] = (z1, r1 + lift)
    return points


def _cover_arrays(dense_points, check_zr):
    dense_z, dense_r = _profile_arrays(dense_points)
    if check_zr is None or len(check_zr) == 0:
        return dense_z, dense_r, np.empty(0, dtype=float), np.empty(0, dtype=float)
    check = np.asarray(check_zr, dtype=float)
    return dense_z, dense_r, check[:, 0], check[:, 1]


def _span_undercut(z0, r0, z1, r1, zs, rs, prev_r=None, next_r=None):
    if len(zs) == 0 or z1 - z0 <= Z_DUP_MM:
        return 0.0, None
    mask = _segment_mask(zs, rs, z0, r0, z1, r1, prev_r, next_r)
    if not np.any(mask):
        return 0.0, None
    span_z = zs[mask]
    span_r = rs[mask]
    t = (span_z - z0) / (z1 - z0)
    chord = r0 + t * (r1 - r0)
    under = span_r - chord
    worst_i = int(np.argmax(under))
    worst_u = float(under[worst_i])
    if worst_u <= UNDERCUT_EPS_MM:
        return 0.0, None
    return worst_u, (float(span_z[worst_i]), float(span_r[worst_i]), worst_u)


def _lift_polyline(points, dense_z, dense_r, check_z, check_r, lift_cap):
    lifted = [list(point) for point in points]
    worst_insert = None
    segments_now = points_to_segments([(point[0], point[1]) for point in lifted])
    for i in range(len(lifted) - 1):
        z0, r0 = lifted[i]
        z1, r1 = lifted[i + 1]
        if z1 - z0 <= Z_DUP_MM:
            continue
        prev_r = None
        next_r = None
        for seg_index, segment in enumerate(segments_now):
            if abs(segment[0] - z0) <= Z_DUP_MM and abs(segment[2] - z1) <= Z_DUP_MM:
                if seg_index > 0 and abs(segments_now[seg_index - 1][2] - z0) <= STEP_Z_MM:
                    prev_r = segments_now[seg_index - 1][3]
                if seg_index + 1 < len(segments_now) and abs(segments_now[seg_index + 1][0] - z1) <= STEP_Z_MM:
                    next_r = segments_now[seg_index + 1][1]
                break
        if prev_r is None:
            prev_r = _other_side_radius(dense_z, dense_r, z0, r0)
        if next_r is None:
            next_r = _other_side_radius(dense_z, dense_r, z1, r1)
        under_d, worst_d = _span_undercut(z0, r0, z1, r1, dense_z, dense_r, prev_r, next_r)
        under_c, worst_c = _span_undercut(z0, r0, z1, r1, check_z, check_r, prev_r, next_r)
        under = max(under_d, under_c)
        worst = worst_d if under_d >= under_c else worst_c
        if under <= UNDERCUT_EPS_MM or worst is None:
            continue
        if under > lift_cap:
            if worst_insert is None or worst[2] > worst_insert[2]:
                worst_insert = worst
            continue
        lifted[i][1] = r0 + under
        lifted[i + 1][1] = r1 + under
    return [(point[0], point[1]) for point in lifted], worst_insert


def enforce_no_undercut(points, dense_points, check_zr, lift_cap=0.025):
    dense_z, dense_r, check_z, check_r = _cover_arrays(dense_points, check_zr)
    current = list(points)
    lift_cap = float(lift_cap)
    for _ in range(MAX_SAFETY_ITERS):
        current, worst_insert = _lift_polyline(current, dense_z, dense_r, check_z, check_r, lift_cap)
        segments = points_to_segments(current)
        under_d, _over_d, worst_d = measure_against_points(segments, dense_z, dense_r)
        under_c, _over_c, worst_c = measure_against_points(segments, check_z, check_r)
        under = max(under_d, under_c)
        if under <= UNDERCUT_EPS_MM:
            return current, under
        worst = worst_insert
        if worst is None:
            if worst_d and worst_c:
                worst = worst_d if worst_d[2] >= worst_c[2] else worst_c
            else:
                worst = worst_d or worst_c
        if worst is None:
            return current, under
        before = len(current)
        current = _insert_point(current, worst[0], worst[1])
        if len(current) == before:
            current = _raise_outward(current, worst[0], worst[1] + UNDERCUT_EPS_MM)
            lift_cap = max(lift_cap, 0.20)
    segments = points_to_segments(current)
    under_d, _over_d, _worst_d = measure_against_points(segments, dense_z, dense_r)
    under_c, _over_c, _worst_c = measure_against_points(segments, check_z, check_r)
    return current, max(under_d, under_c)


def _round3(value):
    return round(float(value) + 0.0, ROUND_DIGITS)


def _ceil_mm(value):
    scaled = math.ceil(float(value) * 1000.0 - 1.0e-9)
    return scaled / 1000.0


def _diameter(radius):
    return 2.0 * float(radius)


def round_segments(points, gauge_length, dense_points, check_zr):
    target = _round3(gauge_length)
    segments = points_to_segments(points)
    if not segments:
        raise RuntimeError("有効なセグメントがありません")

    rounded = []
    z_cursor = 0.0
    for index, (_z0, r0, z1, r1) in enumerate(segments):
        z1r = target if index == len(segments) - 1 else _round3(z1)
        if z1r <= z_cursor + 1.0e-12:
            if rounded:
                rounded[-1]["upper-diameter"] = max(rounded[-1]["upper-diameter"], _round3(_diameter(r1)))
            continue
        height = _round3(z1r - z_cursor)
        if height <= 0.0:
            continue
        rounded.append({
            "height": height,
            "lower-diameter": _ceil_mm(_diameter(r0)),
            "upper-diameter": _ceil_mm(_diameter(r1)),
            "z0": z_cursor,
            "z1": _round3(z_cursor + height),
        })
        z_cursor = _round3(z_cursor + height)

    if not rounded:
        raise RuntimeError("丸め後のセグメントがありません")

    drift = _round3(target - sum(item["height"] for item in rounded))
    rounded[-1]["height"] = _round3(rounded[-1]["height"] + drift)
    if rounded[-1]["height"] <= 0.0:
        raise RuntimeError("丸め後の高さが不正です")
    z_cursor = 0.0
    for item in rounded:
        item["z0"] = z_cursor
        item["z1"] = _round3(z_cursor + item["height"])
        z_cursor = item["z1"]
    rounded[-1]["z1"] = target
    rounded[-1]["height"] = _round3(target - rounded[-1]["z0"])
    for index in range(len(rounded) - 1):
        gap = abs(rounded[index]["upper-diameter"] - rounded[index + 1]["lower-diameter"])
        if gap <= 0.002 + 1.0e-12:
            shared = max(rounded[index]["upper-diameter"], rounded[index + 1]["lower-diameter"])
            rounded[index]["upper-diameter"] = shared
            rounded[index + 1]["lower-diameter"] = shared

    dense_z, dense_r = _profile_arrays(dense_points)
    if check_zr is None or len(check_zr) == 0:
        check_z = np.empty(0, dtype=float)
        check_r = np.empty(0, dtype=float)
    else:
        check = np.asarray(check_zr, dtype=float)
        check_z = check[:, 0]
        check_r = check[:, 1]

    for _ in range(80):
        eval_segments = []
        for item in rounded:
            eval_segments.append((
                item["z0"],
                item["lower-diameter"] / 2.0,
                item["z1"],
                item["upper-diameter"] / 2.0,
            ))
        under_d, _over_d, worst_d = measure_against_points(eval_segments, dense_z, dense_r)
        under_c, _over_c, worst_c = measure_against_points(eval_segments, check_z, check_r)
        under = max(under_d, under_c)
        if under <= 0.0:
            break
        worst = worst_d if (worst_d and (not worst_c or worst_d[2] >= worst_c[2])) else worst_c
        if worst is None:
            break
        bumped = False
        step = max(ROUND_STEP_MM, _ceil_mm(2.0 * worst[2]))
        chosen = None
        chosen_under = 0.0
        for item, segment in zip(rounded, eval_segments):
            z0, r0, z1, r1 = segment
            if worst[0] < z0 - MEMBER_EPS_MM or worst[0] > z1 + MEMBER_EPS_MM:
                continue
            span = max(z1 - z0, 1.0e-12)
            t = min(1.0, max(0.0, (worst[0] - z0) / span))
            under_here = worst[1] - (r0 + t * (r1 - r0))
            if chosen is None or under_here > chosen_under:
                chosen = item
                chosen_under = under_here
        if chosen is not None and chosen_under > 0.0:
            chosen["lower-diameter"] = _round3(chosen["lower-diameter"] + step)
            chosen["upper-diameter"] = _round3(chosen["upper-diameter"] + step)
            bumped = True
        if not bumped:
            break
        for index in range(len(rounded) - 1):
            gap = abs(rounded[index]["upper-diameter"] - rounded[index + 1]["lower-diameter"])
            if gap <= 0.002 + 1.0e-12:
                shared = max(rounded[index]["upper-diameter"], rounded[index + 1]["lower-diameter"])
                rounded[index]["upper-diameter"] = shared
                rounded[index + 1]["lower-diameter"] = shared

    public = []
    for item in rounded:
        public.append({
            "height": item["height"],
            "lower-diameter": item["lower-diameter"],
            "upper-diameter": item["upper-diameter"],
        })
    return public, rounded


def _outer_profile(points):
    outer = []
    for z, radius in points:
        if outer and abs(z - outer[-1][0]) <= Z_DUP_MM:
            if radius > outer[-1][1]:
                outer[-1] = (outer[-1][0], radius)
            continue
        outer.append((z, radius))
    return outer


def evaluate_rounded(rounded, dense_points, check_zr):
    segments = []
    for item in rounded:
        segments.append((
            item["z0"],
            item["lower-diameter"] / 2.0,
            item["z1"],
            item["upper-diameter"] / 2.0,
        ))
    dense_z, dense_r = _profile_arrays(_outer_profile(dense_points))
    under_d, over_d, _worst_d = measure_against_points(segments, dense_z, dense_r)
    if check_zr is None or len(check_zr) == 0:
        under_c, over_c = 0.0, 0.0
    else:
        check = np.asarray(check_zr, dtype=float)
        under_c, over_c, _worst_c = measure_against_points(segments, check[:, 0], check[:, 1])
    return {
        "undercut": max(under_d, under_c),
        "outward": over_d,
        "undercut_profile": under_d,
        "undercut_check": under_c,
        "outward_check": over_c,
    }


def simplify_holder(profile, gauge_length, check_zr=None, tolerance=DP_TOL_MM, max_segments=None):
    dense = preprocess_profile(profile, gauge_length)
    fixed = find_fixed_indices(dense)
    fixed_points = [dense[i] for i in sorted(fixed)]
    used_tol = float(tolerance)
    segment_limit = MAX_SEGMENTS if max_segments is None else max(1, int(max_segments))
    candidates = []
    for trial in RELAX_TOLERANCES:
        if trial + 1.0e-12 < tolerance:
            continue
        simplified, _keep = simplify_between_fixed(dense, fixed, trial)
        simplified = absorb_micro_steps(simplified, fixed_points, trial)
        safe_points, _under = enforce_no_undercut(
            simplified,
            dense,
            check_zr,
            lift_cap=max(0.03, trial + 0.005),
        )
        public, rounded = round_segments(safe_points, gauge_length, dense, check_zr)
        metrics = evaluate_rounded(rounded, dense, check_zr)
        candidate = {
            "public": public,
            "rounded": rounded,
            "safe_points": safe_points,
            "metrics": metrics,
            "tolerance": trial,
        }
        candidates.append(candidate)
        if metrics["undercut"] <= 0.001 + 1.0e-9 and len(public) <= segment_limit:
            break
    safe_candidates = [item for item in candidates if item["metrics"]["undercut"] <= 0.001 + 1.0e-9]
    pool = safe_candidates or candidates
    under_limit = [item for item in pool if len(item["public"]) <= segment_limit]
    if under_limit:
        chosen_item = under_limit[0]
    else:
        chosen_item = min(pool, key=lambda item: (len(item["public"]), item["metrics"]["outward"], item["tolerance"]))
    public = chosen_item["public"]
    rounded = chosen_item["rounded"]
    safe_points = chosen_item["safe_points"]
    chosen_metrics = chosen_item["metrics"]
    used_tol = chosen_item["tolerance"]
    height_sum = _round3(sum(item["height"] for item in public))
    gauge_rounded = _round3(gauge_length)
    return {
        "segments": public,
        "rounded": rounded,
        "polyline": safe_points,
        "dense_profile": dense,
        "gauge_length": gauge_rounded,
        "height_sum": height_sum,
        "gauge_error": abs(gauge_rounded - height_sum),
        "segment_count": len(public),
        "tolerance": used_tol,
        "undercut": chosen_metrics["undercut"],
        "outward": chosen_metrics["outward"],
        "undercut_profile": chosen_metrics["undercut_profile"],
        "undercut_check": chosen_metrics["undercut_check"],
    }


def check_points_to_zr(points, origin, axis, tip_z, shank_side, gauge_length):
    array = np.asarray(points, dtype=float)
    if array.size == 0:
        return np.empty((0, 2), dtype=float)
    origin = np.asarray(origin, dtype=float)
    axis = np.asarray(axis, dtype=float)
    delta = array - origin
    z = delta @ axis
    radial = delta - z[:, None] * axis
    radius = np.linalg.norm(radial, axis=1)
    if shank_side == "low-z":
        z_norm = float(tip_z) - z
    else:
        z_norm = z - float(tip_z)
    keep = (z_norm >= -1.0e-6) & (z_norm <= float(gauge_length) + 1.0e-6)
    z_keep = np.clip(z_norm[keep], 0.0, float(gauge_length))
    r_keep = radius[keep]
    if len(z_keep) == 0:
        return np.empty((0, 2), dtype=float)
    # 内側点は食い込み判定に効かないので、細い z ビンごとの最大半径点だけ残す。
    bin_mm = 0.05
    bins = np.floor(z_keep / bin_mm).astype(np.int64)
    order = np.lexsort((-r_keep, bins))
    bins_sorted = bins[order]
    first = np.ones(len(order), dtype=bool)
    first[1:] = bins_sorted[1:] != bins_sorted[:-1]
    chosen = order[first]
    return np.column_stack((z_keep[chosen], r_keep[chosen]))
