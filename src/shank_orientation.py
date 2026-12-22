# スパンプロファイルから、テーパシャンクの規格・ゲージライン・向きを幾何で判定する。
# モデルは動かさない。z は解析軸に沿った座標。

from __future__ import annotations

import math

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_BSplineSurface, GeomAbs_Cone
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS

from spun_profile import _face_nodes, _upper_profile, analyze_step, mesh_shape, read_step


def _shape_nodes(shape, origin, axis):
    if shape is None or origin is None or axis is None:
        return None, None, None
    if not _shape_already_meshed(shape):
        mesh_shape(shape)
    origin = np.asarray(origin, dtype=float)
    axis = np.asarray(axis, dtype=float)
    length = float(np.linalg.norm(axis))
    if length < 1.0e-12:
        return None, None, None
    axis = axis / length
    chunks_z = []
    chunks_r = []
    chunks_xyz = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        explorer.Next()
        nodes = _face_nodes(face)
        if len(nodes) == 0:
            continue
        delta = nodes - origin
        z = delta @ axis
        radius = np.linalg.norm(delta - z[:, None] * axis, axis=1)
        chunks_z.append(z)
        chunks_r.append(radius)
        chunks_xyz.append(delta)
    if not chunks_z:
        return None, None, None
    return np.concatenate(chunks_z), np.concatenate(chunks_r), np.concatenate(chunks_xyz)


def circumferential_median_profile(profile, shape, origin, axis, band_mm=0.45):
    # 検出専用。外形出力の最大半径包絡は呼び出し側でそのまま使う。
    zs, rs, _xyz = _shape_nodes(shape, origin, axis)
    if zs is None:
        return list(profile)
    out = []
    for z, radius in profile:
        mask = np.abs(zs - float(z)) <= band_mm
        if int(mask.sum()) < 8:
            out.append((float(z), float(radius)))
            continue
        out.append((float(z), float(np.median(rs[mask]))))
    return out


def profile_has_radial_pins(profile, median_profile):
    if not profile or not median_profile or len(profile) != len(median_profile):
        return False
    deltas = []
    for (_z, radius), (_mz, median) in zip(profile, median_profile):
        deltas.append(float(radius) - float(median))
    if not deltas:
        return False
    revolved = sum(1 for delta in deltas if delta <= 0.25) / len(deltas)
    pins = sum(1 for delta in deltas if delta >= 0.60) / len(deltas)
    return revolved >= 0.70 and pins >= 0.02


def _capto_polygon_score(shape, origin, axis, z_mid):
    zs, rs, xyz = _shape_nodes(shape, origin, axis)
    if zs is None:
        return 0.0
    axis = np.asarray(axis, dtype=float)
    axis = axis / float(np.linalg.norm(axis))
    tmp = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    x_axis = np.cross(axis, tmp)
    x_axis = x_axis / float(np.linalg.norm(x_axis))
    y_axis = np.cross(axis, x_axis)
    mask = (np.abs(zs - float(z_mid)) <= 1.2) & (rs > 4.0)
    if int(mask.sum()) < 24:
        return 0.0
    radial = xyz[mask] - zs[mask][:, None] * axis
    angles = np.arctan2(radial @ y_axis, radial @ x_axis)
    radii = rs[mask]
    bins = 36
    index = np.clip(((angles + math.pi) / (2.0 * math.pi) * bins).astype(int), 0, bins - 1)
    means = []
    for bin_index in range(bins):
        selected = radii[index == bin_index]
        means.append(float(np.median(selected)) if len(selected) else np.nan)
    means = np.asarray(means, dtype=float)
    if np.all(np.isnan(means)):
        return 0.0
    fill = float(np.nanmedian(means))
    means = np.where(np.isnan(means), fill, means)
    # 3 葉なら、角度方向の半径変化が大きい。
    return float(means.max() - means.min())

SLOPE_724 = 7.0 / 48.0
SLOPE_724_TOL = 0.012
SLOPE_HSK = 0.05
SLOPE_HSK_TOL = 0.008
SLOPE_CAPTO_NOM = 0.025
SLOPE_CAPTO_TOL = 0.010
GAUGE_RADIUS_724 = {
    15: 19.05 / 2.0,
    20: 22.225 / 2.0,
    25: 25.40 / 2.0,
    30: 31.75 / 2.0,
    35: 38.10 / 2.0,
    40: 44.45 / 2.0,
    45: 57.15 / 2.0,
    50: 69.85 / 2.0,
    55: 88.90 / 2.0,
    60: 107.95 / 2.0,
}
FLANGE_724 = {
    15: (27.0,),
    20: (30.0,),
    25: (35.0,),
    30: (46.0, 50.0, 46.04),
    35: (53.0,),
    40: (63.0, 63.5, 63.55),
    45: (85.0, 82.55),
    50: (100.0, 98.425, 97.5),
    55: (125.0,),
    60: (139.7, 155.0, 154.97),
}
SHANK_LENGTH_724 = {
    15: 27.0,
    20: 25.0,
    25: 40.0,
    30: 48.4,
    35: 56.1,
    40: 65.4,
    45: 82.8,
    50: 101.8,
    55: 126.8,
    60: 161.8,
}
HSK_DIAMETERS = (25.0, 32.0, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0)
CAPTO_BY_DIAMETER = {32.0: "C3", 40.0: "C4", 50.0: "C5", 63.0: "C6", 80.0: "C8", 100.0: "C10"}
KM_DIAMETERS = (32.0, 40.0, 50.0, 63.0, 80.0, 100.0)
HSK_SHANK_LENGTH = {25: 13.0, 32: 16.0, 40: 20.0, 50: 25.0, 63: 32.0, 80: 40.0, 100: 50.0, 125: 63.0, 160: 80.0}
# HSK-A/E のテーパ大径 d2。フランジが胴径まで太い HSK-A63/80 でも、ここで 63 と分かる。
# HSK160 の呼びは 120.016。Sandvik HA16 の実 STEP はテーパ開始付近が約 121.4〜121.6。
HSK_D2 = {25: 19.000, 32: 24.007, 40: 30.007, 50: 38.009, 63: 48.010, 80: 60.012, 100: 75.013, 125: 95.016, 160: 120.016}
HSK_D2_TOL = {160: 2.0}
# HSK-B/F はフランジ呼びより一段小さいテーパと、その一段小さい側のシャンク長を使う。
HSK_BF_D2 = {40: 24.007, 50: 30.007, 63: 38.009, 80: 48.010, 100: 60.012, 125: 75.013}
HSK_BF_LENGTH = {40: 16.0, 50: 20.0, 63: 25.0, 80: 32.0, 100: 40.0, 125: 50.0}
KM_SHANK_LENGTH = {32: 20.0, 40: 25.0, 50: 32.0, 63: 40.0, 80: 45.0, 100: 50.0}
CAPTO_SHANK_LENGTH = {"C3": 19.0, "C4": 24.0, "C5": 30.0, "C6": 38.0, "C8": 48.0, "C8X": 48.0, "C10": 60.0}
# C8X は C8 の結合径とシャンク長、フランジだけ C10 と同じ 100 mm。
C8X_COUPLING_DIAMETER = 59.0
C8_COUPLING_DIAMETER = 59.0
C10_COUPLING_DIAMETER = 75.0
# NT Tool UTS。フランジと長さは HSK50/63/100 に近いが、テーパ大径が小さい。
UTS_FLANGE = {5040: 50.0, 6350: 63.0, 10080: 100.0}
UTS_D2 = {5040: 29.8, 6350: 39.8, 10080: 63.8}
UTS_SHANK_LENGTH = {5040: 25.0, 6350: 32.0, 10080: 45.0}
UTS_D2_TOL = 1.0
END_SKIP_MM = 55.0


def _clean_profile(zs, rs, merge_mm=0.05):
    # 同じ Z 付近の点は最大半径にまとめ、微小段差で勾配が暴れるのを防ぐ。
    order = np.argsort(zs, kind="mergesort")
    zs = np.asarray(zs, dtype=float)[order]
    rs = np.asarray(rs, dtype=float)[order]
    clean_z = []
    clean_r = []
    for z, radius in zip(zs, rs):
        if clean_z and abs(z - clean_z[-1]) <= merge_mm:
            if radius > clean_r[-1]:
                clean_r[-1] = float(radius)
            continue
        clean_z.append(float(z))
        clean_r.append(float(radius))
    return np.asarray(clean_z, dtype=float), np.asarray(clean_r, dtype=float)


def _fit_line(zs, rs):
    if len(zs) < 4:
        return None
    matrix = np.vstack((zs, np.ones(len(zs)))).T
    slope, intercept = np.linalg.lstsq(matrix, rs, rcond=None)[0]
    predicted = slope * zs + intercept
    rms = float(np.sqrt(np.mean((rs - predicted) ** 2)))
    return float(slope), float(intercept), rms


def _fit_line_robust(zs, rs):
    # 両端の面取りを外し、残差の大きい点を落としてから直線を当てる。
    zs = np.asarray(zs, dtype=float)
    rs = np.asarray(rs, dtype=float)
    if len(zs) < 4:
        return None
    if len(zs) >= 12:
        cut = max(1, int(round(len(zs) * 0.08)))
        zs = zs[cut:-cut]
        rs = rs[cut:-cut]
    mask = np.ones(len(zs), dtype=bool)
    fitted = None
    for _ in range(5):
        fitted = _fit_line(zs[mask], rs[mask])
        if fitted is None:
            return None
        slope, intercept, _rms = fitted
        resid = np.abs(rs - (slope * zs + intercept))
        mad = float(np.median(resid[mask])) + 1.0e-6
        new_mask = resid <= max(0.035, 3.0 * mad)
        if int(new_mask.sum()) < 4 or np.array_equal(new_mask, mask):
            break
        mask = new_mask
    if fitted is None:
        return None
    slope, intercept, _rms = fitted
    predicted = slope * zs[mask] + intercept
    rms = float(np.sqrt(np.mean((rs[mask] - predicted) ** 2)))
    return float(slope), float(intercept), rms


def _nearest_diameter(diameter, candidates, tol):
    best = None
    best_delta = None
    for candidate in candidates:
        delta = abs(diameter - candidate)
        if best is None or delta < best_delta:
            best = candidate
            best_delta = delta
    if best is None or best_delta > tol:
        return None, None
    return best, best_delta


def _flange_match_724(size, diameter):
    options = FLANGE_724[size]
    matched, delta = _nearest_diameter(diameter, options, 2.0)
    return matched is not None, delta


def _segment_slope(zs, rs, left, right):
    dz = float(zs[right] - zs[left])
    if abs(dz) < 1.0e-6:
        return None
    return float((rs[right] - rs[left]) / dz)


def _radius_at(zs, rs, z):
    if z <= zs[0]:
        return float(rs[0])
    if z >= zs[-1]:
        return float(rs[-1])
    index = int(np.searchsorted(zs, z, side="right") - 1)
    z0, z1 = float(zs[index]), float(zs[index + 1])
    r0, r1 = float(rs[index]), float(rs[index + 1])
    if z1 - z0 <= 1.0e-9:
        return max(r0, r1)
    t = (z - z0) / (z1 - z0)
    return r0 + t * (r1 - r0)


def _length_score(measured, expected):
    if expected is None or measured is None:
        return 0.0
    delta = abs(measured - expected)
    if delta <= 2.5:
        return 40.0
    if delta <= 6.0:
        return 18.0
    if delta <= 10.0:
        return 6.0
    return -12.0


def _groove_bottom_diameter(zs, rs, face_z, side):
    # ゲージ面から工具側 12〜26 mm の溝底。KM4X100 はここが約 92 mm まで落ちる。
    if side == "high":
        mask = (zs <= face_z - 12.0) & (zs >= face_z - 26.0)
    else:
        mask = (zs >= face_z + 12.0) & (zs <= face_z + 26.0)
    if not np.any(mask):
        return None
    return 2.0 * float(np.min(rs[mask]))


def _has_vgroove(zs, rs, face_z, side, flange_radius):
    # ゲージ面の工具側で、フランジ径から一度落ちて戻る溝を見る。
    if side == "high":
        mask = (zs <= face_z + 0.2) & (zs >= face_z - 22.0)
        order = np.flatnonzero(mask)[::-1]
    else:
        mask = (zs >= face_z - 0.2) & (zs <= face_z + 22.0)
        order = np.flatnonzero(mask)
    if order.size < 6:
        return False
    dipped = False
    for index in order:
        radius = float(rs[index])
        if radius <= flange_radius - 1.0:
            dipped = True
        elif dipped and radius >= flange_radius - 0.6:
            return True
    return False


def _collect_taper(zs, rs, side, slope_target, slope_tol, min_length):
    # 端の面取り・丸み・円筒を飛ばし、勾配が揃う区間をテーパとして拾う。
    if side == "high":
        order = list(range(len(zs) - 1, 0, -1))
    else:
        order = list(range(0, len(zs) - 1))
    chosen = []
    started = False
    skipped = 0.0
    gap = 0.0
    pending = []
    pending_len = 0.0
    for index in order:
        nxt = index - 1 if side == "high" else index + 1
        left, right = (nxt, index) if side == "high" else (index, nxt)
        slope = _segment_slope(zs, rs, left, right)
        step = abs(float(zs[right] - zs[left]))
        if slope is None:
            continue
        matched = abs(abs(slope) - slope_target) <= slope_tol
        if not started:
            if matched:
                pending.append((left, right, step))
                pending_len += step
                if pending_len >= 1.5:
                    started = True
                    for left_i, right_i, _step in pending:
                        chosen.extend((left_i, right_i))
                    pending = []
            else:
                skipped += pending_len + step
                pending = []
                pending_len = 0.0
                if skipped > END_SKIP_MM:
                    return None
            continue
        # テーパの太い側で半径が急に増えたら、フランジに入ったので止める。
        prev_radius = float(rs[right] if side == "high" else rs[left])
        next_radius = float(rs[left] if side == "high" else rs[right])
        if next_radius > prev_radius + 2.5:
            break
        if matched:
            chosen.append(nxt)
            gap = 0.0
            continue
        gap += step
        if gap <= 1.2:
            continue
        break
    if len(chosen) < 4:
        return None
    chosen = np.array(sorted(set(chosen)), dtype=int)
    fitted = _fit_line_robust(zs[chosen], rs[chosen])
    if fitted is None:
        return None
    slope, intercept, rms = fitted
    z0 = float(zs[chosen[0]])
    z1 = float(zs[chosen[-1]])
    if z1 - z0 < min_length or rms > 0.08:
        return None
    if abs(abs(slope) - slope_target) > slope_tol:
        return None
    r_low = slope * z0 + intercept
    r_high = slope * z1 + intercept
    if side == "low" and not (r_low < r_high - 0.04):
        return None
    if side == "high" and not (r_high < r_low - 0.04):
        return None
    return {
        "side": side,
        "z0": z0,
        "z1": z1,
        "slope": slope,
        "intercept": intercept,
        "rms": rms,
        "length": z1 - z0,
    }


def _coupling_flange_diameter(zs, rs, z_gauge, side):
    # ゲージ端面の最初のフランジ円筒。その先の胴径 Ø63 などは入れない。
    if side == "high":
        mask = (zs >= z_gauge - 24.0) & (zs <= z_gauge + 1.5)
        order = np.flatnonzero(mask)[::-1]
    else:
        mask = (zs <= z_gauge + 24.0) & (zs >= z_gauge - 1.5)
        order = np.flatnonzero(mask)
    if order.size < 3:
        return None
    face_radius = _radius_at(zs, rs, z_gauge)
    plateau = []
    for index in order:
        radius = float(rs[index])
        if not plateau:
            if radius + 0.4 < face_radius:
                continue
            plateau.append(radius)
            continue
        # 厚い胴へ上がる手前で止める。点が少なくても、フランジ円筒より太い側は入れない。
        if radius > max(plateau) + 0.6 and (max(plateau) - min(plateau)) <= 0.8:
            break
        if radius >= max(plateau) - 0.8:
            plateau.append(radius)
            continue
        if radius <= max(plateau) - 1.0:
            break
    if not plateau:
        return None
    return 2.0 * float(np.median(plateau))


def _flange_plateau(zs, rs, z_gauge, side):
    # ゲージ近傍のフランジ円筒だけを見る。その先の工具胴径は入れない。
    if side == "high":
        mask = (zs >= z_gauge - 24.0) & (zs <= z_gauge + 1.5)
        order = np.flatnonzero(mask)[::-1]
    else:
        mask = (zs <= z_gauge + 24.0) & (zs >= z_gauge - 1.5)
        order = np.flatnonzero(mask)
    if order.size < 3:
        return None
    start_radius = None
    plateau = []
    face_radius = _radius_at(zs, rs, z_gauge)
    for index in order:
        radius = float(rs[index])
        if start_radius is None:
            # 7/24 はゲージ半径よりフランジが大きい。HSK などは端面自体がフランジ径。
            if radius + 0.4 < face_radius:
                continue
            start_radius = radius
            plateau.append(radius)
            continue
        if radius >= start_radius - 0.8:
            plateau.append(radius)
            continue
        if radius <= start_radius - 1.0:
            break
    if not plateau:
        return None
    return 2.0 * max(plateau)


def _flange_724_diameter(zs, rs, z_gauge, side, gauge_radius):
    # ゲージから工具側へ、テーパを抜けた最初のフランジ円筒だけを測る。胴径は入れない。
    if side == "high":
        mask = (zs >= z_gauge - 24.0) & (zs <= z_gauge + 0.4)
        order = np.flatnonzero(mask)[::-1]
    else:
        mask = (zs <= z_gauge + 24.0) & (zs >= z_gauge - 0.4)
        order = np.flatnonzero(mask)
    flange = []
    for index in order:
        radius = float(rs[index])
        if not flange:
            if radius >= gauge_radius + 1.5:
                flange.append(radius)
            continue
        if radius > max(flange) + 1.2 and len(flange) >= 2:
            break
        if radius >= max(flange) - 0.8:
            flange.append(radius)
            continue
        if radius <= max(flange) - 1.0:
            break
    if not flange:
        return None
    return 2.0 * max(flange)


def _detect_724(zs, rs):
    candidates = []
    for side in ("low", "high"):
        taper = _collect_taper(zs, rs, side, SLOPE_724, SLOPE_724_TOL, 8.0)
        if taper is None:
            taper = _collect_taper(zs, rs, side, SLOPE_724, 0.030, 8.0)
        if taper is None:
            continue
        shank_end = float(zs[-1] if side == "high" else zs[0])
        best = None
        for size, gauge_radius in GAUGE_RADIUS_724.items():
            if abs(taper["slope"]) < 1.0e-9:
                continue
            z_gauge = (gauge_radius - taper["intercept"]) / taper["slope"]
            wide_z = taper["z1"] if side == "low" else taper["z0"]
            radius_wide = _radius_at(zs, rs, wide_z)
            slope_delta = abs(abs(taper["slope"]) - SLOPE_724)
            gauge_ok = abs(radius_wide - gauge_radius) <= 0.45 or abs(z_gauge - wide_z) <= 8.0
            if not gauge_ok and abs(z_gauge - wide_z) > 18.0:
                continue
            if slope_delta > SLOPE_724_TOL and not (
                abs(radius_wide - gauge_radius) <= 0.35
                and abs(abs(shank_end - z_gauge) - SHANK_LENGTH_724[size]) <= 3.0
            ):
                continue
            flange = _flange_724_diameter(zs, rs, z_gauge, side, gauge_radius)
            if flange is None:
                flange = _flange_plateau(zs, rs, z_gauge, side)
            flange_ok, flange_delta = (False, None)
            if flange is not None:
                flange_ok, flange_delta = _flange_match_724(size, flange)
            shank_length = abs(shank_end - z_gauge)
            vgroove = False
            if flange is not None:
                vgroove = _has_vgroove(zs, rs, z_gauge, side, flange / 2.0)
            score = 25.0 - 80.0 * taper["rms"] - 40.0 * slope_delta
            score += _length_score(shank_length, SHANK_LENGTH_724[size])
            if flange_ok:
                score += 30.0
            if vgroove:
                score += 12.0
            item = {
                "family": "7/24",
                "size": size,
                "standard": "7/24-{}".format(size),
                "side": side,
                "z_gauge": float(z_gauge),
                "taper": taper,
                "flange_diameter": flange,
                "flange_ok": flange_ok,
                "flange_delta": flange_delta,
                "vgroove": vgroove,
                "shank_length": shank_length,
                "score": score,
            }
            if best is None or item["score"] > best["score"]:
                best = item
        if best is not None:
            candidates.append(best)
    if not candidates:
        return None
    candidates.sort(key=lambda item: item["score"], reverse=True)
    return candidates[0]


def _flange_face(zs, rs, side, taper):
    if side == "high":
        wide_z = taper["z0"]
        mask = zs <= wide_z + 0.2
        order = np.flatnonzero(mask)[::-1]
    else:
        wide_z = taper["z1"]
        mask = zs >= wide_z - 0.2
        order = np.flatnonzero(mask)
    if order.size < 4:
        return None
    wide_radius = _radius_at(zs, rs, wide_z)
    face_z = None
    flange_radius = None
    for index in order:
        radius = float(rs[index])
        z = float(zs[index])
        if radius < wide_radius + 1.2:
            continue
        face_z = z
        flange_radius = radius
        break
    if face_z is None:
        return None
    first_diameter = 2.0 * float(flange_radius)
    plateau = _coupling_flange_diameter(zs, rs, face_z, side)
    if plateau is not None:
        known = (
            _nearest_diameter(first_diameter, tuple(CAPTO_BY_DIAMETER), 1.6)[0] is not None
            or _nearest_diameter(first_diameter, HSK_DIAMETERS, 1.6)[0] is not None
            or _nearest_diameter(first_diameter, KM_DIAMETERS, 1.6)[0] is not None
        )
        # HD はゲージ直後に公称フランジより太い胴へ上がる。最初のフランジ径を残す。
        if not (known and plateau > first_diameter + 1.6):
            flange_radius = plateau / 2.0
    return {"z_gauge": float(face_z), "flange_radius": float(flange_radius), "flange_diameter": 2.0 * float(flange_radius)}


def _shape_already_meshed(shape):
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    if not explorer.More():
        return False
    face = TopoDS.Face(explorer.Current())
    location = face.Location()
    return BRep_Tool.Triangulation_s(face, location) is not None


def _shank_surface_flags(shape, origin, axis, side, zs):
    if shape is None:
        return {"bsp_taper": False, "cone_slope": None}
    if not _shape_already_meshed(shape):
        mesh_shape(shape)
    z_limit_low = float(zs[0] + 0.45 * (zs[-1] - zs[0]))
    z_limit_high = float(zs[-1] - 0.45 * (zs[-1] - zs[0]))
    bsp_taper = False
    cone_slope = None
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        explorer.Next()
        nodes = _face_nodes(face)
        if len(nodes) == 0:
            continue
        delta = nodes - origin
        z = delta @ axis
        radius = np.linalg.norm(delta - z[:, None] * axis, axis=1)
        z0 = float(z.min())
        z1 = float(z.max())
        if side == "high" and z1 < z_limit_high:
            continue
        if side == "low" and z0 > z_limit_low:
            continue
        if z1 - z0 < 3.0 or float(radius.max()) < 6.0:
            continue
        kind = BRepAdaptor_Surface(face).GetType()
        if kind == GeomAbs_BSplineSurface and float(radius.max()) - float(radius.min()) > 0.25:
            bsp_taper = True
        elif kind == GeomAbs_Cone:
            slope = abs(math.tan(float(BRepAdaptor_Surface(face).Cone().SemiAngle())))
            if 0.015 < slope < 0.08:
                if cone_slope is None or min(abs(slope - SLOPE_HSK), abs(slope - SLOPE_CAPTO_NOM)) < min(
                    abs(cone_slope - SLOPE_HSK), abs(cone_slope - SLOPE_CAPTO_NOM)
                ):
                    cone_slope = slope
    flags = {"bsp_taper": bsp_taper, "cone_slope": cone_slope, "polygon_score": 0.0}
    if origin is not None and axis is not None and len(zs) >= 2:
        z_mid = float(zs[0] + 0.18 * (zs[-1] - zs[0])) if side == "low" else float(zs[-1] - 0.18 * (zs[-1] - zs[0]))
        flags["polygon_score"] = _capto_polygon_score(shape, origin, axis, z_mid)
    return flags


def _standard_length(family, standard, measured=None):
    if family == "HSK":
        size = int(standard.replace("HSK", ""))
        options = []
        if size in HSK_SHANK_LENGTH:
            options.append(HSK_SHANK_LENGTH[size])
        if size in HSK_BF_LENGTH:
            options.append(HSK_BF_LENGTH[size])
        if not options:
            return None
        if measured is None:
            return options[0]
        return min(options, key=lambda value: abs(measured - value))
    if family == "KM":
        return KM_SHANK_LENGTH.get(int(standard.replace("KM", "")))
    if family == "CAPTO":
        return CAPTO_SHANK_LENGTH.get(standard)
    if family == "UTS":
        try:
            size = int(str(standard).replace("UTS", ""))
        except ValueError:
            return None
        return UTS_SHANK_LENGTH.get(size)
    return None


def _taper_diameter(zs, rs, z_gauge, side, taper):
    if taper is not None and abs(float(taper.get("slope", 0.0))) > 0.01:
        wide_z = float(taper["z0"] if side == "high" else taper["z1"])
        return 2.0 * _radius_at(zs, rs, wide_z)
    probe = float(z_gauge) + (2.0 if side == "high" else -2.0)
    return 2.0 * _radius_at(zs, rs, probe)


def _hsk_d2_tol(size):
    return HSK_D2_TOL.get(size, 1.6)


def _match_hsk_d2(taper_diameter):
    if taper_diameter is None:
        return None, None
    best_size = None
    best_delta = None
    for size, diameter in HSK_D2.items():
        delta = abs(taper_diameter - diameter)
        if delta <= _hsk_d2_tol(size) and (best_delta is None or delta < best_delta):
            best_size = size
            best_delta = delta
    return best_size, best_delta


def _resolve_hsk_size(flange_diameter, taper_diameter, shank_length):
    # 呼びはテーパ大径とシャンク長で決める。フランジ径は補助にする。
    a_size, a_delta = _match_hsk_d2(taper_diameter)
    flange_size, flange_delta = _nearest_diameter(flange_diameter, HSK_DIAMETERS, 1.6)
    if flange_size is not None:
        flange_size = int(round(flange_size))
    bf_size = None
    bf_delta = None
    if flange_size in HSK_BF_D2 and taper_diameter is not None and shank_length is not None:
        d2_delta = abs(taper_diameter - HSK_BF_D2[flange_size])
        length_delta = abs(shank_length - HSK_BF_LENGTH[flange_size])
        if d2_delta <= 1.6 and length_delta <= 3.5:
            bf_size = flange_size
            bf_delta = d2_delta
    a_length_ok = (
        a_size is not None
        and shank_length is not None
        and abs(shank_length - HSK_SHANK_LENGTH[a_size]) <= 3.5
    )
    flange_matches_a = a_size is not None and flange_size == a_size
    # HAIMER HSK-A63/80 はテーパ 63、フランジ 80、長さ 32。B/F80 と同じ包絡なので、テーパ側の 63 を採る。
    enlarged_a63 = a_size == 63 and abs(flange_diameter - 80.0) <= 1.6 and a_length_ok
    flange_gap = None if a_size is None else abs(flange_diameter - float(a_size))
    if flange_matches_a and a_length_ok:
        return a_size, 0.0 if flange_gap is None else flange_gap, HSK_SHANK_LENGTH[a_size]
    if enlarged_a63:
        return 63, abs(flange_diameter - 80.0), HSK_SHANK_LENGTH[63]
    if bf_size is not None:
        return bf_size, 0.0 if flange_delta is None else flange_delta, HSK_BF_LENGTH[bf_size]
    if a_length_ok and flange_size is not None and flange_size > a_size:
        return a_size, 0.0 if flange_gap is None else flange_gap, HSK_SHANK_LENGTH[a_size]
    if a_size is not None and a_delta is not None and a_delta <= 1.0 and flange_matches_a:
        return a_size, 0.0 if flange_gap is None else flange_gap, HSK_SHANK_LENGTH[a_size]
    if flange_size is not None:
        expected = HSK_SHANK_LENGTH.get(flange_size)
        if flange_size in HSK_BF_LENGTH and shank_length is not None:
            expected = min(
                (HSK_SHANK_LENGTH[flange_size], HSK_BF_LENGTH[flange_size]),
                key=lambda value: abs(shank_length - value),
            )
        return flange_size, 0.0 if flange_delta is None else flange_delta, expected
    return None, None, None


def _classify_flange_family(taper, flange, flags, shank_length, taper_diameter=None, zs=None, rs=None, side=None):
    diameter = flange["flange_diameter"]
    slope = abs(taper["slope"]) if taper is not None else None
    length = shank_length
    hsk_size, hsk_delta, hsk_expected = (None, None, None)
    if taper_diameter is not None:
        hsk_size, hsk_delta, hsk_expected = _resolve_hsk_size(diameter, taper_diameter, length)
    if hsk_size is None:
        hsk, hsk_delta = _nearest_diameter(diameter, HSK_DIAMETERS, 1.6)
        if hsk is not None:
            hsk_size = int(round(hsk))
            hsk_expected = _standard_length("HSK", "HSK{}".format(hsk_size), length)
    capto, capto_delta = _nearest_diameter(diameter, tuple(CAPTO_BY_DIAMETER), 1.6)
    cone = flags.get("cone_slope")
    slope_hsk = slope is not None and abs(slope - SLOPE_HSK) <= 0.012
    slope_capto = slope is not None and abs(slope - SLOPE_CAPTO_NOM) <= 0.012
    cone_hsk = cone is not None and abs(cone - SLOPE_HSK) <= SLOPE_HSK_TOL
    cone_capto = cone is not None and abs(cone - SLOPE_CAPTO_NOM) <= SLOPE_CAPTO_TOL
    polygon_capto = float(flags.get("polygon_score") or 0.0) >= 1.2
    if (
        capto is None
        and length is not None
        and (slope_capto or cone_capto or polygon_capto)
    ):
        best_size = None
        best_delta = None
        for flange_size, name in CAPTO_BY_DIAMETER.items():
            expected = CAPTO_SHANK_LENGTH.get(name)
            if expected is None or abs(length - expected) > 3.5:
                continue
            if diameter + 0.2 < flange_size or diameter > flange_size + 18.0:
                continue
            if taper_diameter is not None and taper_diameter >= flange_size - 0.4:
                continue
            delta = abs(diameter - flange_size)
            if best_delta is None or delta < best_delta:
                best_size = flange_size
                best_delta = delta
        if best_size is not None:
            capto = best_size
            capto_delta = 0.0
    km, km_delta = _nearest_diameter(diameter, KM_DIAMETERS, 1.6)

    ranked = []
    capto_slope_only = (slope_capto or polygon_capto) and not slope_hsk and not cone_hsk
    if hsk_size is not None and not capto_slope_only:
        length_ok = hsk_expected is not None and length is not None and abs(length - hsk_expected) <= 3.5
        if slope_hsk or cone_hsk or length_ok:
            ranked.append(("HSK", "HSK{}".format(hsk_size), hsk_delta, hsk_expected))
    # テーパ大径が HSK に合い、フランジも呼びどおりなら KM にはしない。KM はフランジがわずかに細い。
    hsk_d2_ok = False
    if taper_diameter is not None and hsk_size in HSK_D2:
        hsk_d2_ok = abs(taper_diameter - HSK_D2[hsk_size]) <= 1.2 or (
            hsk_size in HSK_BF_D2 and abs(taper_diameter - HSK_BF_D2[hsk_size]) <= 1.2
        )
    km_flange_ok = km is not None and km_delta is not None and 0.03 <= km_delta <= 0.45
    # HSK100 でもフランジが 99.93 のモデルがある。KM100 は溝底が約 92 mm まで落ちる側だけにする。
    if km_flange_ok and int(round(km)) == 100 and zs is not None and side is not None:
        groove = _groove_bottom_diameter(zs, rs, flange["z_gauge"], side)
        km_flange_ok = groove is not None and groove <= 93.2
    if km is not None and (slope_hsk or cone_hsk) and not capto_slope_only and (km_flange_ok or not hsk_d2_ok):
        size = int(round(km))
        expected = KM_SHANK_LENGTH.get(size)
        ranked.append(("KM", "KM{}".format(size), km_delta, expected))
    if capto is not None:
        name = CAPTO_BY_DIAMETER[capto]
        # フランジ 100 でも、結合径が C8 相当で長さ 48 なら C10 ではなく C8X。
        if (
            name == "C10"
            and taper_diameter is not None
            and length is not None
            and abs(taper_diameter - C8X_COUPLING_DIAMETER) <= 2.0
            and abs(taper_diameter - C10_COUPLING_DIAMETER) > 4.0
            and abs(length - CAPTO_SHANK_LENGTH["C8X"]) <= 2.5
        ):
            name = "C8X"
        expected = CAPTO_SHANK_LENGTH.get(name)
        length_ok = expected is not None and length is not None and abs(length - expected) <= 2.5
        if slope_capto or cone_capto or polygon_capto or flags.get("bsp_taper") or length_ok:
            ranked.append(("CAPTO", name, capto_delta, expected))
    if not ranked:
        return None, None, "low"

    def rank_key(item):
        family, standard, delta, expected = item
        length_delta = 99.0 if expected is None else abs(length - expected)
        diameter_delta = 9.0 if delta is None else delta
        # 同じフランジ径では、規格シャンク長に近い方を残す。
        nominal = float(standard.replace("HSK", "").replace("KM", "")) if family in ("HSK", "KM") else 0.0
        if family == "CAPTO" and standard == "C8X":
            nominal = 100.0
        km_like = 0.03 <= (nominal - diameter) <= 0.45
        if km_like and nominal == 100.0 and zs is not None and side is not None:
            groove = _groove_bottom_diameter(zs, rs, flange["z_gauge"], side)
            km_like = groove is not None and groove <= 93.2
        if family == "KM":
            family_rank = 0 if km_like else 1
        elif family == "HSK":
            family_rank = 1 if km_like else 0
        else:
            family_rank = 0
        return (length_delta, diameter_delta, family_rank)

    ranked.sort(key=rank_key)
    family, standard, delta, expected = ranked[0]
    if expected is not None and abs(length - expected) > 8.0 and not (slope_hsk or slope_capto or cone_hsk or cone_capto or polygon_capto):
        return None, None, "low"
    diameter_ok = delta is not None and delta <= 1.6
    length_ok = expected is None or abs(length - expected) <= 3.5
    confidence = "high" if diameter_ok and length_ok else "medium"
    return family, standard, confidence


def _hsk_a_size_for_d2(taper_diameter):
    matched, delta = _nearest_diameter(taper_diameter, tuple(HSK_D2.values()), 1.2)
    if matched is None:
        return None
    for size, diameter in HSK_D2.items():
        if diameter == matched:
            return size
    return None


def _hsk_bf_size_for_d2(taper_diameter):
    matched, delta = _nearest_diameter(taper_diameter, tuple(HSK_BF_D2.values()), 1.2)
    if matched is None:
        return None
    for size, diameter in HSK_BF_D2.items():
        if diameter == matched:
            return size
    return None


def _form_f_gauge_z(zs, rs, side, z_start, collar_diameter, flange_diameter):
    # テーパ直後の一段小さい胴を飛ばし、呼びフランジの手前をゲージ面にする。
    if side == "high":
        order = np.flatnonzero(zs <= z_start + 0.2)[::-1]
    else:
        order = np.flatnonzero(zs >= z_start - 0.2)
    seen_collar = False
    last_collar_z = None
    for index in order:
        diameter = 2.0 * float(rs[index])
        z = float(zs[index])
        if abs(diameter - collar_diameter) <= 1.6:
            seen_collar = True
            last_collar_z = z
            continue
        if not seen_collar:
            if abs(diameter - flange_diameter) <= 1.6:
                return None
            continue
        if abs(diameter - flange_diameter) <= 1.6:
            return last_collar_z
        if diameter + 1.6 < collar_diameter:
            break
    return None


def _apply_hsk_form_f(zs, rs, candidate):
    taper = candidate.get("taper") or {}
    slope = abs(float(taper.get("slope", 0.0)))
    flags = candidate.get("flags") or {}
    cone = flags.get("cone_slope")
    slope_ok = abs(slope - SLOPE_HSK) <= 0.012 or (cone is not None and abs(cone - SLOPE_HSK) <= SLOPE_HSK_TOL)
    if not slope_ok:
        return candidate
    side = candidate["side"]
    wide_z = float(taper["z0"] if side == "high" else taper["z1"])
    taper_diameter = 2.0 * _radius_at(zs, rs, wide_z)
    bf_size = _hsk_bf_size_for_d2(taper_diameter)
    collar_size = _hsk_a_size_for_d2(taper_diameter)
    if bf_size is None or collar_size is None or bf_size == collar_size:
        return candidate
    gauge_z = _form_f_gauge_z(zs, rs, side, float(candidate["z_gauge"]), float(collar_size), float(bf_size))
    if gauge_z is None:
        return candidate
    shank_end = float(zs[-1] if side == "high" else zs[0])
    shank_length = abs(shank_end - gauge_z)
    expected = HSK_BF_LENGTH.get(bf_size)
    if expected is None or abs(shank_length - expected) > 3.5:
        return candidate
    candidate = dict(candidate)
    candidate["family"] = "HSK"
    candidate["standard"] = "HSK{}".format(bf_size)
    candidate["z_gauge"] = float(gauge_z)
    candidate["flange_diameter"] = float(bf_size)
    candidate["shank_length"] = shank_length
    candidate["confidence_hint"] = "high"
    score = 20.0 - 30.0 * float(taper.get("rms", 0.0))
    score += _length_score(shank_length, expected)
    score -= abs(shank_length - expected)
    score += 30.0
    if candidate.get("vgroove"):
        score += 12.0
    score += 10.0
    score += 16.0
    candidate["score"] = score
    return candidate


def _candidate_from_taper(zs, rs, shape, origin, axis, side, taper):
    flange = _flange_face(zs, rs, side, taper)
    if flange is None:
        return None
    shank_end = float(zs[-1] if side == "high" else zs[0])
    shank_length = abs(shank_end - flange["z_gauge"])
    flags = _shank_surface_flags(shape, origin, axis, side, zs)
    taper_diameter = _taper_diameter(zs, rs, flange["z_gauge"], side, taper)
    family, standard, confidence = _classify_flange_family(
        taper, flange, flags, shank_length, taper_diameter, zs, rs, side
    )
    if family is None:
        return None
    vgroove = _has_vgroove(zs, rs, flange["z_gauge"], side, flange["flange_radius"])
    expected = _standard_length(family, standard, shank_length)
    score = 20.0 - 30.0 * taper["rms"]
    score += _length_score(shank_length, expected)
    if expected is not None:
        score -= abs(shank_length - expected)
    score += 30.0
    if vgroove:
        score += 12.0
    if confidence == "high":
        score += 10.0
    return _apply_hsk_form_f(zs, rs, {
        "family": family,
        "standard": standard,
        "side": side,
        "z_gauge": flange["z_gauge"],
        "taper": taper,
        "flange_diameter": flange["flange_diameter"],
        "flange_ok": True,
        "vgroove": vgroove,
        "shank_length": shank_length,
        "score": score,
        "confidence_hint": confidence,
        "flags": flags,
    })


def _flange_seeds(zs, rs):
    seeds = []
    for index in range(1, len(zs)):
        rise = float(rs[index] - rs[index - 1])
        drop = float(rs[index - 1] - rs[index])
        if float(max(rs[index], rs[index - 1])) < 12.0:
            continue
        if rise >= 1.2:
            face_z = float(zs[index])
            diameter = 2.0 * float(rs[index])
        elif drop >= 1.2:
            # シャンク側から見ると、フランジ端面は半径の急な落ち込みになる。
            face_z = float(zs[index - 1])
            diameter = 2.0 * float(rs[index - 1])
        else:
            continue
        for side in ("low", "high"):
            plateau = _coupling_flange_diameter(zs, rs, face_z, side)
            if plateau is not None:
                diameter = max(diameter, plateau)
        seeds.append({"z_gauge": face_z, "flange_diameter": diameter, "flange_radius": diameter / 2.0})
    # 近い位置の重複は、径が大きい方を残す。
    kept = []
    for seed in seeds:
        if kept and abs(seed["z_gauge"] - kept[-1]["z_gauge"]) <= 1.0:
            if seed["flange_diameter"] > kept[-1]["flange_diameter"]:
                kept[-1] = seed
            continue
        kept.append(seed)
    return kept


def _detect_flange_family(zs, rs, shape, origin, axis):
    candidates = []
    slope_targets = (
        (SLOPE_HSK, 0.012, 3.0),
        (SLOPE_CAPTO_NOM, 0.012, 3.0),
        (0.045, 0.012, 3.0),
    )
    for side in ("low", "high"):
        seen = set()
        for target, tol, min_length in slope_targets:
            found = _collect_taper(zs, rs, side, target, tol, min_length)
            if found is None:
                continue
            key = (round(found["z0"], 3), round(found["z1"], 3), round(found["slope"], 4))
            if key in seen:
                continue
            seen.add(key)
            item = _candidate_from_taper(zs, rs, shape, origin, axis, side, found)
            if item is not None:
                candidates.append(item)

    # 端の円筒や長い丸みの内側にあるフランジも、端面から直接探す。
    for seed in _flange_seeds(zs, rs):
        for side, shank_end in (("low", float(zs[0])), ("high", float(zs[-1]))):
            shank_length = abs(shank_end - seed["z_gauge"])
            end_radius = float(rs[0] if side == "low" else rs[-1])
            if end_radius > seed["flange_radius"] - 1.5:
                continue
            if shank_length < 8.0 or shank_length > 86.0:
                continue
            taper = {
                "side": side,
                "z0": min(shank_end, seed["z_gauge"]),
                "z1": max(shank_end, seed["z_gauge"]),
                "slope": 0.0,
                "intercept": end_radius,
                "rms": 0.0,
                "length": shank_length,
            }
            # フランジのシャンク側に、既知勾配のテーパがあればそれを使う。
            matched_taper = None
            for target, tol, min_length in slope_targets:
                found = _collect_taper(zs, rs, side, target, tol, min_length)
                if found is None:
                    continue
                matched_taper = found
                taper = found
                break
            if matched_taper is not None:
                wide_z = matched_taper["z0"] if side == "high" else matched_taper["z1"]
                if abs(seed["z_gauge"] - wide_z) > 4.0:
                    continue
            flags = _shank_surface_flags(shape, origin, axis, side, zs)
            taper_diameter = _taper_diameter(zs, rs, seed["z_gauge"], side, taper)
            family, standard, confidence = _classify_flange_family(
                taper, seed, flags, shank_length, taper_diameter, zs, rs, side
            )
            if family is None:
                continue
            expected = _standard_length(family, standard, shank_length)
            if expected is None or abs(shank_length - expected) > 8.0:
                continue
            # フランジ径がシャンク側へ続く位置は、ゲージ面ではなくフランジ途中。
            probe_z = seed["z_gauge"] + (2.0 if side == "high" else -2.0)
            if abs(_radius_at(zs, rs, probe_z) - seed["flange_radius"]) <= 0.8:
                continue
            vgroove = _has_vgroove(zs, rs, seed["z_gauge"], side, seed["flange_radius"])
            score = 18.0 + _length_score(shank_length, expected) + 30.0
            if expected is not None:
                score -= abs(shank_length - expected)
            if vgroove:
                score += 12.0
            if confidence == "high":
                score += 10.0
            slope_now = abs(taper["slope"])
            if family == "HSK" and abs(slope_now - SLOPE_HSK) <= 0.012:
                score += 16.0
            elif family == "KM" and abs(slope_now - SLOPE_HSK) <= 0.012:
                score += 16.0
            elif family == "CAPTO" and abs(slope_now - SLOPE_CAPTO_NOM) <= 0.012:
                score += 16.0
            elif slope_now < 0.008:
                # フランジの工具側端面は、反対側の長さがたまたま規格長に見えることがある。
                score -= 18.0
            candidates.append(_apply_hsk_form_f(zs, rs, {
                "family": family,
                "standard": standard,
                "side": side,
                "z_gauge": seed["z_gauge"],
                "taper": taper,
                "flange_diameter": seed["flange_diameter"],
                "flange_ok": True,
                "vgroove": vgroove,
                "shank_length": shank_length,
                "score": score,
                "confidence_hint": confidence,
                "flags": flags,
            }))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item["score"], reverse=True)
    return candidates[0]


def _normalize_steps(profile, tip_z, side, gauge_length):
    # 同一 Z の 2 点は進行方向の順を保つ。向き判定用の最大半径包絡とは別。
    points = [(float(z), float(radius)) for z, radius in profile]
    if side == "low":
        points = [(float(tip_z) - z, radius) for z, radius in reversed(points)]
    else:
        points = [(z - float(tip_z), radius) for z, radius in points]
    points.sort(key=lambda item: item[0])
    kept = []
    for z, radius in points:
        if z < -1.0e-6 or z > gauge_length + 1.0e-6:
            continue
        if z < 0.0:
            z = 0.0
        if z > gauge_length:
            z = gauge_length
        if kept and abs(z - kept[-1][0]) <= 1.0e-4:
            if abs(radius - kept[-1][1]) <= 1.0e-3:
                if radius > kept[-1][1]:
                    kept[-1] = (kept[-1][0], radius)
                continue
            # 垂直段差は進行方向の 2 点だけ残す。
            if len(kept) >= 2 and abs(kept[-2][0] - kept[-1][0]) <= 1.0e-4:
                kept[-1] = (kept[-1][0], radius)
                continue
        kept.append((z, radius))
    if not kept or abs(kept[-1][0] - gauge_length) > 1.0e-4:
        kept.append((gauge_length, kept[-1][1] if kept else 0.0))
    if kept and abs(kept[0][0]) <= 1.0e-4:
        kept[0] = (0.0, kept[0][1])
    return kept


def _normalize_profile(zs, rs, z_gauge, side):
    tip_z = float(zs[-1] if side == "low" else zs[0])
    gauge_length = abs(z_gauge - tip_z)
    if side == "low":
        z_norm = tip_z - zs
    else:
        z_norm = zs - tip_z
    keep = (z_norm >= -1.0e-6) & (z_norm <= gauge_length + 1.0e-6)
    profile = list(zip(z_norm[keep].tolist(), rs[keep].tolist()))
    if not profile or abs(profile[-1][0] - gauge_length) > 1.0e-4:
        profile.append((gauge_length, _radius_at(zs, rs, z_gauge)))
    profile.sort(key=lambda item: item[0])
    return gauge_length, profile, tip_z


def _detect_uts(zs, rs):
    # フランジ直後 2 mm の径で HSK と分ける。長さだけでは HSK50/63 と重なる。
    candidates = []
    for seed in _flange_seeds(zs, rs):
        flange = float(seed["flange_diameter"])
        for size, nom_flange in UTS_FLANGE.items():
            flange_delta = abs(flange - nom_flange)
            if flange_delta > 1.6:
                continue
            for side, shank_end in (("low", float(zs[0])), ("high", float(zs[-1]))):
                end_radius = float(rs[0] if side == "low" else rs[-1])
                if end_radius > float(seed["flange_radius"]) - 1.5:
                    continue
                shank_length = abs(shank_end - float(seed["z_gauge"]))
                expected = UTS_SHANK_LENGTH[size]
                if abs(shank_length - expected) > 3.0:
                    continue
                probe = float(seed["z_gauge"]) + (2.0 if side == "high" else -2.0)
                probe_far = float(seed["z_gauge"]) + (8.0 if side == "high" else -8.0)
                d2 = 2.0 * _radius_at(zs, rs, probe)
                d_far = 2.0 * _radius_at(zs, rs, probe_far)
                d2_delta = abs(d2 - UTS_D2[size])
                if d2_delta > UTS_D2_TOL:
                    continue
                hsk_size = int(round(nom_flange))
                if hsk_size in HSK_D2 and abs(d2 - HSK_D2[hsk_size]) + 0.4 < d2_delta:
                    continue
                if (
                    hsk_size in HSK_BF_D2
                    and abs(d2 - HSK_BF_D2[hsk_size]) <= 1.2
                    and abs(shank_length - HSK_BF_LENGTH[hsk_size]) <= 3.5
                ):
                    continue
                slope = abs((d2 - d_far) / 2.0 / 6.0)
                if abs(slope - SLOPE_HSK) > 0.012:
                    continue
                score = 80.0 - flange_delta - abs(shank_length - expected) - d2_delta
                candidates.append({
                    "family": "UTS",
                    "standard": "UTS{}".format(size),
                    "side": side,
                    "z_gauge": float(seed["z_gauge"]),
                    "taper": {
                        "side": side,
                        "z0": min(float(seed["z_gauge"]), shank_end),
                        "z1": max(float(seed["z_gauge"]), shank_end),
                        "slope": -slope if side == "high" else slope,
                        "intercept": d2 / 2.0,
                        "rms": 0.0,
                        "length": shank_length,
                    },
                    "flange_diameter": flange,
                    "flange_ok": True,
                    "vgroove": _has_vgroove(zs, rs, float(seed["z_gauge"]), side, float(seed["flange_radius"])),
                    "shank_length": shank_length,
                    "score": score,
                    "confidence_hint": "high",
                })
    if not candidates:
        return None
    candidates.sort(key=lambda item: item["score"], reverse=True)
    return candidates[0]


def _coaxial_cone_faces(shape, origin, axis):
    if shape is None or origin is None or axis is None:
        return []
    if not _shape_already_meshed(shape):
        mesh_shape(shape)
    origin = np.asarray(origin, dtype=float)
    axis = np.asarray(axis, dtype=float)
    length = float(np.linalg.norm(axis))
    if length < 1.0e-12:
        return []
    axis = axis / length
    found = []
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        explorer.Next()
        adaptor = BRepAdaptor_Surface(face)
        if adaptor.GetType() != GeomAbs_Cone:
            continue
        cone = adaptor.Cone()
        direction = cone.Axis().Direction()
        cone_axis = np.array([direction.X(), direction.Y(), direction.Z()], dtype=float)
        if abs(float(np.dot(cone_axis, axis))) < 0.98:
            continue
        slope = abs(math.tan(float(cone.SemiAngle())))
        if slope < 0.015 or slope > 0.08:
            continue
        nodes = _face_nodes(face)
        if len(nodes) < 8:
            continue
        delta = nodes - origin
        z = delta @ axis
        radius = np.linalg.norm(delta - z[:, None] * axis, axis=1)
        z0 = float(z.min())
        z1 = float(z.max())
        if z1 - z0 < 3.0:
            continue
        low_band = radius[z <= z0 + 0.5]
        high_band = radius[z >= z1 - 0.5]
        r_low = float(np.median(low_band if len(low_band) else radius))
        r_high = float(np.median(high_band if len(high_band) else radius))
        found.append({
            "z0": z0,
            "z1": z1,
            "r_low": r_low,
            "r_high": r_high,
            "slope": slope,
            "length": z1 - z0,
            "wide_z": z0 if r_low >= r_high else z1,
            "wide_diameter": 2.0 * max(r_low, r_high),
        })
    return found


def _detect_cone_fallback(zs, rs, shape, origin, axis):
    # 突起ピンが全周リング化しても、同軸円錐面と規格テーパ長からゲージ面を戻す。
    cones = _coaxial_cone_faces(shape, origin, axis)
    if not cones:
        return None
    candidates = []
    z_low = float(zs[0])
    z_high = float(zs[-1])
    for cone in cones:
        slope = float(cone["slope"])
        hsk_like = abs(slope - SLOPE_HSK) <= SLOPE_HSK_TOL
        capto_like = abs(slope - SLOPE_CAPTO_NOM) <= SLOPE_CAPTO_TOL
        if not hsk_like and not capto_like:
            continue
        side = "low" if cone["r_low"] <= cone["r_high"] else "high"
        shank_end = z_low if side == "low" else z_high
        taper = {
            "side": side,
            "z0": float(cone["z0"]),
            "z1": float(cone["z1"]),
            "slope": -slope if side == "high" else slope,
            "intercept": float(cone["r_high"] if side == "high" else cone["r_low"]),
            "rms": 0.0,
            "length": float(cone["length"]),
        }
        item = _candidate_from_taper(zs, rs, shape, origin, axis, side, taper)
        if item is None:
            wide_d = float(cone["wide_diameter"])
            family = None
            standard = None
            expected = None
            flange_diameter = None
            if hsk_like:
                size, _delta = _match_hsk_d2(wide_d)
                if size is not None:
                    family = "HSK"
                    standard = "HSK{}".format(int(size))
                    expected = HSK_SHANK_LENGTH.get(int(size))
                    flange_diameter = float(size)
            elif capto_like:
                for flange_size, name in CAPTO_BY_DIAMETER.items():
                    if wide_d < flange_size - 0.4 and wide_d > flange_size * 0.55:
                        family = "CAPTO"
                        standard = name
                        expected = CAPTO_SHANK_LENGTH.get(name)
                        flange_diameter = float(flange_size)
                        break
            if family is None or expected is None:
                continue
            z_gauge = shank_end + expected if side == "low" else shank_end - expected
            if abs(z_gauge - float(cone["wide_z"])) > 8.0:
                continue
            shank_length = abs(shank_end - z_gauge)
            item = {
                "family": family,
                "standard": standard,
                "side": side,
                "z_gauge": float(z_gauge),
                "taper": taper,
                "flange_diameter": flange_diameter,
                "flange_ok": True,
                "vgroove": False,
                "shank_length": shank_length,
                "score": 70.0,
                "confidence_hint": "high",
            }
        if item is not None:
            item = dict(item)
            item["score"] = float(item.get("score", 0.0)) + 8.0
            candidates.append(item)
    if not candidates:
        return None
    candidates.sort(key=lambda item: item["score"], reverse=True)
    return candidates[0]


def _choose_candidate(zs, rs, shape, origin, axis):
    chosen_724 = _detect_724(zs, rs)
    chosen_uts = _detect_uts(zs, rs)
    flange_family = _detect_flange_family(zs, rs, shape, origin, axis)
    chosen = chosen_724
    if chosen_uts is not None and (chosen is None or not chosen.get("flange_ok")):
        chosen = chosen_uts
    if chosen is None:
        chosen = flange_family
    elif chosen.get("family") == "UTS":
        pass
    elif flange_family is not None:
        length_ok = abs(chosen.get("shank_length", 0.0) - SHANK_LENGTH_724[chosen["size"]]) <= 4.0
        slope_724_ok = abs(abs(chosen["taper"]["slope"]) - SLOPE_724) <= SLOPE_724_TOL
        family_slope = abs(float(flange_family.get("taper", {}).get("slope", 0.0)))
        # 短尺 7/24 は規格長が短い。勾配の無いフランジ判定だけでは機械側を捨てない。
        short_724_ok = (
            chosen.get("flange_ok")
            and slope_724_ok
            and chosen["taper"]["length"] >= 12.0
            and chosen["taper"]["rms"] <= 0.05
            and family_slope < 0.008
        )
        # 機械側の 7/24 がフランジと規格長で揃っているときは、反対端の工具テーパに負けない。
        if (
            not (chosen.get("flange_ok") and length_ok)
            and not short_724_ok
            and flange_family["score"] > chosen["score"] + 4.0
        ):
            chosen = flange_family
    cone_family = _detect_cone_fallback(zs, rs, shape, origin, axis)
    if cone_family is not None:
        weak_724 = (
            chosen is not None
            and chosen.get("family") == "7/24"
            and not chosen.get("flange_ok")
        )
        if chosen is None or weak_724:
            chosen = cone_family
        elif chosen.get("confidence_hint") != "high" and cone_family.get("confidence_hint") == "high":
            if float(cone_family.get("score", 0.0)) >= float(chosen.get("score", 0.0)):
                chosen = cone_family
    return chosen


def _candidate_is_strong(chosen):
    if chosen is None:
        return False
    if chosen.get("family") == "7/24":
        length_ok = abs(chosen.get("shank_length", 0.0) - SHANK_LENGTH_724[chosen["size"]]) <= 3.0
        return bool(chosen.get("flange_ok") and chosen["taper"]["rms"] <= 0.05 and (length_ok or chosen["taper"]["length"] >= 12.0))
    return chosen.get("confidence_hint") == "high"


def detect_orientation(profile, shape=None, origin=None, axis=None):
    zs, rs = _clean_profile(*_upper_profile(profile))
    zs_out, rs_out = zs, rs
    warnings = []
    chosen = _choose_candidate(zs, rs, shape, origin, axis)
    if shape is not None and origin is not None and axis is not None and not _candidate_is_strong(chosen):
        median_profile = circumferential_median_profile(profile, shape, origin, axis)
        if profile_has_radial_pins(profile, median_profile):
            zs_med, rs_med = _clean_profile(*_upper_profile(median_profile))
            chosen_med = _choose_candidate(zs_med, rs_med, shape, origin, axis)
            if _candidate_is_strong(chosen_med) or (chosen is None and chosen_med is not None):
                chosen = chosen_med
    if chosen is None:
        return {
            "family": "",
            "standard": "",
            "shank_side": "",
            "tip_side": "",
            "z_gauge": None,
            "z0_delta": None,
            "gauge_length": None,
            "confidence": "low",
            "warning": "シャンクのテーパとゲージラインを特定できません",
            "normalized_profile": [],
            "tip_z": None,
        }

    side = chosen["side"]
    z_gauge = float(chosen["z_gauge"])
    gauge_length, _collapsed, tip_z = _normalize_profile(zs_out, rs_out, z_gauge, side)
    normalized = _normalize_steps(profile, tip_z, side, gauge_length)
    confidence = chosen.get("confidence_hint", "medium")
    if chosen["family"] == "7/24":
        length_ok = abs(chosen.get("shank_length", 0.0) - SHANK_LENGTH_724[chosen["size"]]) <= 3.0
        if chosen["flange_ok"] and chosen["taper"]["rms"] <= 0.05 and (length_ok or chosen["taper"]["length"] >= 12.0):
            confidence = "high"
        elif chosen["flange_ok"] or chosen["taper"]["length"] >= 12.0:
            confidence = "medium"
        else:
            confidence = "low"
        if not chosen["flange_ok"]:
            warnings.append("ゲージ近傍のフランジ径が規格と一致しません")
    elif chosen.get("vgroove") and chosen.get("confidence_hint") == "medium":
        expected = _standard_length(chosen["family"], chosen["standard"], chosen.get("shank_length"))
        if expected is not None and abs(chosen.get("shank_length", 0.0) - expected) <= 2.5:
            confidence = "high"
    if gauge_length <= 1.0:
        confidence = "low"
        warnings.append("ゲージ長が短すぎます")
    z0_delta = abs(z_gauge - 0.0)
    if confidence != "high" and not warnings:
        warnings.append("判定の余裕が小さいです")
    shank_side = "low-z" if side == "low" else "high-z"
    tip_side = "high-z" if side == "low" else "low-z"
    return {
        "family": chosen["family"],
        "standard": chosen["standard"],
        "shank_side": shank_side,
        "tip_side": tip_side,
        "z_gauge": z_gauge,
        "z0_delta": z0_delta,
        "gauge_length": gauge_length,
        "confidence": confidence,
        "warning": " / ".join(warnings),
        "normalized_profile": normalized,
        "tip_z": tip_z,
        "flange_diameter": chosen.get("flange_diameter"),
        "slope": chosen["taper"]["slope"],
    }


def analyze_orientation(path):
    profile_result = analyze_step(path)
    shape = read_step(path)
    detected = detect_orientation(
        profile_result["profile"],
        shape=shape,
        origin=profile_result["origin"],
        axis=profile_result["direction"],
    )
    detected["profile_result"] = profile_result
    detected["path"] = str(path)
    return detected
