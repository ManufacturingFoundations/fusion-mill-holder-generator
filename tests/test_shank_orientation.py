# 7/24 の 15〜60 と、HSK・KM・Capto の誤検出を確認する。

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from shank_orientation import (  # noqa: E402
    FLANGE_724,
    GAUGE_RADIUS_724,
    SHANK_LENGTH_724,
    SLOPE_724,
    _coupling_flange_diameter,
    analyze_orientation,
    detect_orientation,
    profile_has_radial_pins,
)

def _first_existing(*paths):
    for path in paths:
        candidate = Path(path)
        if candidate.is_file():
            return candidate
    return Path(paths[0])


BT15_STEP = _first_existing(
    r"D:\ホルダーライブラリ作成\MariTool\BT15 15T and ATC15 Collet Chuck Tool Holders\BT15-ER11-40__27062.step",
    r"P:\モデルデータ\ホルダー\MariTool\BT15 15T and ATC15 Collet Chuck Tool Holders\BT15-ER11-40__27062.step",
)
BT30_STEP = _first_existing(
    r"D:\ホルダーライブラリ作成\MariTool\BT30 Collet Chuck Tool Holders\BT30-ER11-60__51.step",
    r"P:\モデルデータ\ホルダー\MariTool\BT30 Collet Chuck Tool Holders\BT30-ER11-60__51.step",
)
HSK25_STEP = _first_existing(
    r"D:\ホルダーライブラリ作成\MariTool\HSK25E ER Collet Chucks\HSK25E-ER16-1.75M__25541.step",
    r"P:\モデルデータ\ホルダー\MariTool\HSK25E ER Collet Chucks\HSK25E-ER16-1.75M__25541.step",
)
def _pair(relative):
    return _first_existing(
        str(Path(r"D:\ホルダーライブラリ作成") / relative),
        str(Path(r"P:\モデルデータ\ホルダー") / relative),
    )


BT45_STEPS = (
    _pair(r"NIKKEN\BT45\BT45-C12-105_B.stp"),
    _pair(r"NIKKEN\BT45\BT45-C16-105_B.stp"),
    _pair(r"NIKKEN\BT45\BT45-C20-105_B.stp"),
    _pair(r"NIKKEN\BT45\BT45-C42-110_B.stp"),
)
HSK40_STEP = _pair(r"NIKKEN\HSK40A\HSK40A-C12-80_B.stp")
KM63_STEP = Path(r"P:\モデルデータ\ホルダー\Kennametal\KM63TSER16060M.stp")
CAPTO_STEP = Path(r"P:\モデルデータ\ホルダー\MariTool\Polygonal Shank Capto® Style ER Collet Chucks\PSC6-ER16-3.0__23896.step")
NEW_724 = ("7/24-25", "7/24-45", "7/24-55")
UTS5040_STEP = _pair(r"NTTOOL\UTS5040-CT16A-90-H.step")
UTS6350_STEP = _pair(r"NTTOOL\UTS6350-CT16A-90.step")
UTS10080_STEP = _pair(r"NTTOOL\UTS10080-CT16A-90.step")
HSK50_STEP = _pair(r"NTTOOL\HSK50A-CT16A-90.step")
HSK63_STEP = _pair(r"NTTOOL\HSK63A-SLA20-90.step")
HSK100_STEP = _pair(r"NTTOOL\HSK100A-SLA20-105.step")
HSK63F_STEP = _pair(r"NTTOOL\HSK63F-PHC32A-150.step")
HSK125_STEP = _pair(r"Seco\Seco-Capto\HSKA125-C8-130_Detailed.stp")
CAT45_STEPS = (
    _pair(r"Sandvik\CAT-V -AD central coolant - CAT-V45\C5-A390.45-45 040.step"),
    _pair(r"Sandvik\CAT-V -AD central coolant - CAT-V45\C6-A390.45-45 050.step"),
)
HSK160_STEPS = (
    _pair(r"Sandvik\HSK -A -size 160\HA16-C6-063-125.step"),
    _pair(r"Sandvik\HSK -A -size 160\HA16-C8-080-135.step"),
    _pair(r"Sandvik\HSK -A -size 160\HA16-C10-100-160.step"),
)
C8X_STEP = _pair(r"Sandvik\Coromant Capto (bolt and segment clamping) -size C8X\C8X-391.05-40 040.step")
C8_STEP = _pair(r"Sandvik\Coromant Capto (bolt and segment clamping) -size C8\930-C8-HD-20-097.step")
C10_STEP = _pair(r"Sandvik\Coromant Capto (bolt and segment clamping) -size C10\930-C10-HD-20-102.step")
NIIGATA_STEPS = (
    _pair(r"Sandvik\Short 7_24 taper for Niigata_ CAT-V flange -B flange coolant_ CAT50\C8-390.669-50 100.step"),
    _pair(r"Sandvik\Short 7_24 taper for Niigata_ MAS-BT 403 flange -B flange coolant_ BT50\C8-390.670-50 100.step"),
)
NT_STEPS = (
    (_pair(r"NTTOOL\NT30-CT20SA-70(M).step"), "7/24-30"),
    (_pair(r"NTTOOL\NT40-CT20SA-70(M).step"), "7/24-40"),
    (_pair(r"NTTOOL\NT50-CT32SA-85(M).step"), "7/24-50"),
)
SECO_DIN50_STEPS = (
    _pair(r"Seco\テーパアダプタ\E44715434070T_Detailed.stp"),
    _pair(r"Seco\テーパアダプタ\E447154350120T_Detailed.stp"),
)
CAPTO_HD_STEPS = (
    (_pair(r"Sandvik\Coromant Capto (bolt and segment clamping) -size C4\930-C4-HD-20-084.step"), "C4", 40.0),
    (_pair(r"Sandvik\Coromant Capto (bolt and segment clamping) -size C5\930-C5-HD-20-082.step"), "C5", 50.0),
    (_pair(r"Sandvik\Coromant Capto (bolt and segment clamping) -size C6\930-C6-HD-25-087.step"), "C6", 63.0),
)
HSKFM_STEP = _pair(r"Tungaloy\HSK-F63\シェルミルアーバ\4504802 - HSKFM63SEM3-4X3.00 - Basic-mm.stp")
HSKA63_BASIC_STEP = _pair(r"Tungaloy\HSK-A63\油圧チャック_TungHydro\6964896 - HSKA63HYDRO6X70T - Basic-mm.stp")


def _bt_profile(size, gauge_length, tip_diameter, flange=None):
    gauge_diameter = 2.0 * GAUGE_RADIUS_724[size]
    flange = FLANGE_724[size][0] if flange is None else flange
    shank = SHANK_LENGTH_724[size]
    small = gauge_diameter - 2.0 * SLOPE_724 * shank
    # 先端からゲージ、フランジ、テーパ、シャンク端の順。半径で持つ。
    points = [
        (0.0, tip_diameter / 2.0),
        (gauge_length - 12.0, tip_diameter / 2.0),
        (gauge_length - 12.0, flange / 2.0),
        (gauge_length - 8.0, flange / 2.0),
        (gauge_length - 8.0, (flange - 6.0) / 2.0),
        (gauge_length - 5.0, (flange - 6.0) / 2.0),
        (gauge_length - 5.0, flange / 2.0),
        (gauge_length, flange / 2.0),
        (gauge_length, gauge_diameter / 2.0),
    ]
    for index in range(1, 21):
        z = gauge_length + shank * index / 20.0
        radius = gauge_diameter / 2.0 - SLOPE_724 * (z - gauge_length)
        points.append((z, radius))
    points.append((gauge_length + shank, small / 2.0))
    return points


def test_724_tables_cover_15_to_60():
    assert sorted(GAUGE_RADIUS_724) == [15, 20, 25, 30, 35, 40, 45, 50, 55, 60]
    assert GAUGE_RADIUS_724[15] == 19.05 / 2.0
    assert GAUGE_RADIUS_724[20] == 22.225 / 2.0
    assert GAUGE_RADIUS_724[25] == 25.40 / 2.0
    assert GAUGE_RADIUS_724[45] == 57.15 / 2.0
    assert GAUGE_RADIUS_724[55] == 88.90 / 2.0
    assert FLANGE_724[15] == (27.0,)
    assert FLANGE_724[20] == (30.0,)
    assert FLANGE_724[25] == (35.0,)
    assert FLANGE_724[45] == (85.0, 82.55)
    assert FLANGE_724[55] == (125.0,)
    assert SHANK_LENGTH_724[15] == 27.0
    assert SHANK_LENGTH_724[20] == 25.0
    assert SHANK_LENGTH_724[25] == 40.0
    assert SHANK_LENGTH_724[30] == 48.4
    assert SHANK_LENGTH_724[45] == 82.8
    assert SHANK_LENGTH_724[55] == 126.8


def test_bt20_profile_detects_724_20():
    detected = detect_orientation(_bt_profile(20, 40.0, 16.0))
    assert detected["standard"] == "7/24-20"
    assert detected["gauge_length"] == pytest.approx(40.0, abs=0.2)
    assert detected["confidence"] == "high"


def test_bt15_profile_detects_724_15():
    detected = detect_orientation(_bt_profile(15, 40.0, 14.0))
    assert detected["standard"] == "7/24-15"
    assert detected["gauge_length"] == pytest.approx(40.0, abs=0.2)


def test_bt30_profile_stays_724_30():
    detected = detect_orientation(_bt_profile(30, 60.0, 20.0))
    assert detected["standard"] == "7/24-30"


def test_bt25_bt45_bt55_profiles():
    for size, gauge, tip in ((25, 50.0, 16.0), (45, 105.0, 32.0), (55, 120.0, 40.0)):
        detected = detect_orientation(_bt_profile(size, gauge, tip))
        assert detected["standard"] == "7/24-{}".format(size)
        assert detected["gauge_length"] == pytest.approx(gauge, abs=0.2)
        assert detected["confidence"] == "high"


def test_existing_724_profiles_keep_their_size():
    for size in (15, 20, 25, 30, 35, 40, 45, 50, 55, 60):
        detected = detect_orientation(_bt_profile(size, 80.0, 18.0))
        assert detected["standard"] == "7/24-{}".format(size)


def test_bt15_step_gauge_length():
    if not BT15_STEP.is_file():
        pytest.skip("STEP がありません: {}".format(BT15_STEP))
    detected = analyze_orientation(str(BT15_STEP))
    assert detected["standard"] == "7/24-15"
    assert detected["gauge_length"] == pytest.approx(40.0, abs=0.6)
    assert detected["confidence"] == "high"


def test_bt30_step_stays_724_30():
    if not BT30_STEP.is_file():
        pytest.skip("STEP がありません: {}".format(BT30_STEP))
    detected = analyze_orientation(str(BT30_STEP))
    assert detected["standard"] == "7/24-30"


def test_hsk25_step_is_not_bt15():
    if not HSK25_STEP.is_file():
        pytest.skip("STEP がありません: {}".format(HSK25_STEP))
    detected = analyze_orientation(str(HSK25_STEP))
    assert detected["standard"] != "7/24-15"
    assert detected["standard"] != "7/24-20"
    assert detected["standard"] not in NEW_724
    assert detected["family"] == "HSK"


def test_nikken_bt45_steps_detect_724_45():
    missing = [path for path in BT45_STEPS if not path.is_file()]
    if missing:
        pytest.skip("STEP がありません: {}".format(missing[0]))
    for path in BT45_STEPS:
        detected = analyze_orientation(str(path))
        assert detected["standard"] == "7/24-45"
        assert detected["confidence"] == "high"
        assert detected["flange_diameter"] == pytest.approx(85.0, abs=0.2)


def test_hsk_km_capto_are_not_new_724_sizes():
    samples = (
        (HSK40_STEP, "HSK40"),
        (KM63_STEP, "KM63"),
        (CAPTO_STEP, "C6"),
    )
    ran = 0
    for path, expected in samples:
        if not path.is_file():
            continue
        detected = analyze_orientation(str(path))
        assert detected["standard"] == expected
        assert detected["standard"] not in NEW_724
        ran += 1
    if ran == 0:
        pytest.skip("HSK・KM・Capto の STEP がありません")


def test_cat45_profile_detects_724_45():
    detected = detect_orientation(_bt_profile(45, 40.0, 32.0, flange=82.55))
    assert detected["standard"] == "7/24-45"
    assert detected["confidence"] == "high"
    assert detected["flange_diameter"] == pytest.approx(82.55, abs=0.2)


def test_sandvik_cat45_steps_are_high():
    missing = [path for path in CAT45_STEPS if not path.is_file()]
    if missing:
        pytest.skip("STEP がありません: {}".format(missing[0]))
    for path in CAT45_STEPS:
        detected = analyze_orientation(str(path))
        assert detected["standard"] == "7/24-45"
        assert detected["confidence"] == "high"
        assert detected["flange_diameter"] == pytest.approx(82.55, abs=0.2)


def test_uts_steps_are_not_hsk():
    samples = (
        (UTS5040_STEP, "UTS5040", 89.69),
        (UTS6350_STEP, "UTS6350", 89.598),
        (UTS10080_STEP, "UTS10080", 89.598),
    )
    for path, standard, gauge in samples:
        if not path.is_file():
            pytest.skip("STEP がありません: {}".format(path))
        detected = analyze_orientation(str(path))
        assert detected["standard"] == standard
        assert detected["family"] == "UTS"
        assert detected["confidence"] == "high"
        assert detected["gauge_length"] == pytest.approx(gauge, abs=0.6)


def test_hsk_controls_are_not_uts():
    samples = (
        (HSK50_STEP, "HSK50"),
        (HSK63_STEP, "HSK63"),
        (HSK100_STEP, "HSK100"),
        (HSK63F_STEP, "HSK63"),
        (HSK125_STEP, "HSK125"),
        (HSK40_STEP, "HSK40"),
    )
    ran = 0
    for path, expected in samples:
        if not path.is_file():
            continue
        detected = analyze_orientation(str(path))
        assert detected["standard"] == expected
        assert detected["family"] == "HSK"
        ran += 1
    if ran == 0:
        pytest.skip("HSK の STEP がありません")


def test_hsk160_steps_detect_hsk160():
    missing = [path for path in HSK160_STEPS if not path.is_file()]
    if missing:
        pytest.skip("STEP がありません: {}".format(missing[0]))
    for path in HSK160_STEPS:
        detected = analyze_orientation(str(path))
        assert detected["standard"] == "HSK160"
        assert detected["confidence"] == "high"
        assert detected["flange_diameter"] == pytest.approx(160.0, abs=0.3)


def test_c8x_is_not_c10():
    if not C8X_STEP.is_file():
        pytest.skip("STEP がありません: {}".format(C8X_STEP))
    detected = analyze_orientation(str(C8X_STEP))
    assert detected["standard"] == "C8X"
    assert detected["confidence"] == "high"
    assert detected["flange_diameter"] == pytest.approx(100.0, abs=0.2)
    for path, expected in ((C8_STEP, "C8"), (C10_STEP, "C10"), (CAPTO_STEP, "C6")):
        if not path.is_file():
            continue
        control = analyze_orientation(str(path))
        assert control["standard"] == expected


def test_niigata_short_724_is_machine_side_50():
    missing = [path for path in NIIGATA_STEPS if not path.is_file()]
    if missing:
        pytest.skip("STEP がありません: {}".format(missing[0]))
    for path in NIIGATA_STEPS:
        detected = analyze_orientation(str(path))
        assert detected["standard"] == "7/24-50"
        assert detected["confidence"] == "high"
        assert detected["shank_side"] == "high-z"


def test_nt_and_seco_din50_stay_724():
    for path, expected in NT_STEPS:
        if not path.is_file():
            pytest.skip("STEP がありません: {}".format(path))
        detected = analyze_orientation(str(path))
        assert detected["standard"] == expected
        assert detected["confidence"] == "high"
    for path in SECO_DIN50_STEPS:
        if not path.is_file():
            pytest.skip("STEP がありません: {}".format(path))
        detected = analyze_orientation(str(path))
        assert detected["standard"] == "7/24-50"
        assert detected["confidence"] == "high"


def test_hd_flange_stops_before_thicker_body():
    import numpy as np
    zs = np.linspace(-8.0, 24.0, 65)
    rs = []
    for z in zs:
        if z >= 20.0:
            rs.append(16.0)
        elif z >= 0.0:
            rs.append(20.0)
        else:
            rs.append(27.5)
    diameter = _coupling_flange_diameter(zs, np.asarray(rs, dtype=float), 0.0, "high")
    assert diameter == pytest.approx(40.0, abs=0.2)


def test_radial_pins_need_revolved_body():
    profile = [(float(z), 20.0) for z in range(0, 40)]
    pinned = [(z, radius + (1.2 if 30 <= z <= 32 else 0.0)) for z, radius in profile]
    assert profile_has_radial_pins(pinned, profile)
    capto_like = [(z, radius + 1.5) for z, radius in profile]
    assert not profile_has_radial_pins(capto_like, profile)


def test_capto_hd_steps_keep_nominal_flange():
    ran = 0
    for path, standard, flange in CAPTO_HD_STEPS:
        if not path.is_file():
            continue
        detected = analyze_orientation(str(path))
        assert detected["standard"] == standard
        assert detected["confidence"] == "high"
        assert detected["flange_diameter"] == pytest.approx(flange, abs=0.4)
        ran += 1
    if ran == 0:
        pytest.skip("Capto HD の STEP がありません")


def test_hskfm_and_basic_hsk_stay_hsk63():
    samples = (
        (HSKFM_STEP, "HSK63"),
        (HSKA63_BASIC_STEP, "HSK63"),
    )
    ran = 0
    for path, expected in samples:
        if not path.is_file():
            continue
        detected = analyze_orientation(str(path))
        assert detected["standard"] == expected
        assert detected["family"] == "HSK"
        assert detected["confidence"] == "high"
        ran += 1
        if path == HSKA63_BASIC_STEP:
            from shank_orientation import _clean_profile, _detect_cone_fallback, _upper_profile
            from spun_profile import analyze_step, read_step
            profile_result = analyze_step(str(path))
            shape = read_step(str(path))
            zs, rs = _clean_profile(*_upper_profile(profile_result["profile"]))
            cone = _detect_cone_fallback(
                zs, rs, shape, profile_result["origin"], profile_result["direction"]
            )
            assert cone is not None
            assert cone["standard"] == "HSK63"
    if ran == 0:
        pytest.skip("HSK-FM / Basic の STEP がありません")

