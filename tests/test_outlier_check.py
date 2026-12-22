# ホルダー外れ値チェックの正常系と異常系を確認する。

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from outlier_check import check_holder_outliers  # noqa: E402


def _segment(height, lower, upper):
    return {
        "height": height,
        "lower-diameter": lower,
        "upper-diameter": upper,
    }


def normal_holder():
    return [
        _segment(18.0, 16.0, 22.0),
        _segment(24.0, 22.0, 32.0),
        _segment(20.0, 32.0, 50.0),
        _segment(16.0, 50.0, 63.0),
        _segment(12.0, 63.0, 63.0),
    ]


def face_mill_arbor():
    return [
        _segment(22.0, 27.0, 40.0),
        _segment(18.0, 40.0, 60.0),
        _segment(28.0, 60.0, 160.0),
        _segment(36.0, 160.0, 160.0),
        _segment(20.0, 160.0, 100.0),
        _segment(16.0, 100.0, 100.0),
    ]


def long_holder():
    return [
        _segment(40.0, 20.0, 25.0),
        _segment(80.0, 25.0, 32.0),
        _segment(120.0, 32.0, 40.0),
        _segment(90.0, 40.0, 50.0),
        _segment(70.0, 50.0, 63.0),
    ]


def test_normal_holder_is_clean():
    assert check_holder_outliers(normal_holder(), 90.0, "HSK63") == []


def test_large_face_mill_arbor_is_not_flagged():
    assert check_holder_outliers(face_mill_arbor(), 140.0, "HSK100") == []


def test_long_holder_is_not_flagged():
    assert check_holder_outliers(long_holder(), 400.0, "HSK63") == []


def test_gauge_length_outlier():
    short = check_holder_outliers(normal_holder(), 12.0, "HSK63")
    long = check_holder_outliers(normal_holder(), 460.0, "HSK63")
    assert any("ゲージ長" in item for item in short)
    assert any("ゲージ長" in item for item in long)


def test_max_diameter_expansion():
    bloated = normal_holder()
    bloated[2] = _segment(20.0, 32.0, 190.0)
    known = check_holder_outliers(bloated, 90.0, "HSK63")
    unknown_holder = normal_holder()
    unknown_holder[2] = _segment(20.0, 32.0, 210.0)
    unknown = check_holder_outliers(unknown_holder, 90.0, "")
    assert any("最大径" in item for item in known)
    assert any("最大径" in item for item in unknown)


def test_thin_disk_spike():
    spiked = [
        _segment(18.0, 16.0, 22.0),
        _segment(1.2, 22.0, 186.0),
        _segment(24.0, 22.0, 32.0),
        _segment(20.0, 32.0, 63.0),
    ]
    warnings = check_holder_outliers(spiked, 63.2, "HSK63")
    assert any("円盤" in item for item in warnings)


def test_segment_count_outlier():
    too_few = check_holder_outliers(normal_holder()[:2], 42.0, "HSK63")
    too_many = [_segment(1.0, 20.0, 20.0) for _ in range(300)]
    many = check_holder_outliers(too_many, 300.0, "HSK63")
    assert any("セグメント数" in item for item in too_few)
    assert any("セグメント数" in item for item in many)


def test_nonphysical_segment_values():
    bad_height = normal_holder()
    bad_height[1] = _segment(0.0, 22.0, 32.0)
    bad_diameter = normal_holder()
    bad_diameter[2] = _segment(20.0, 0.0, 50.0)
    assert any("非物理" in item for item in check_holder_outliers(bad_height, 90.0, "HSK63"))
    assert any("非物理" in item for item in check_holder_outliers(bad_diameter, 90.0, "HSK63"))
