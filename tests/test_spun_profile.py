# 修復後プロファイルの段差向きを確認する。

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from spun_profile import _collapse_repaired_profile, analyze_step  # noqa: E402

def _first_existing(*paths):
    for path in paths:
        candidate = Path(path)
        if candidate.is_file():
            return candidate
    return Path(paths[0])


MEGA8N = _first_existing(
    r"D:\ホルダーライブラリ作成\BIG\STEP\bbt30-mega-n-stp_202507\BBT30-MEGA8N-90.stp",
    r"P:\モデルデータ\ホルダー\BIG\STEP\bbt30-mega-n-stp_202507\BBT30-MEGA8N-90.stp",
)
MEGA6UPE = _first_existing(
    r"D:\ホルダーライブラリ作成\BIG\STEP\bbt30-mega-upe-stp_202507\BBT30-MEGA6UPE-55.stp",
    r"P:\モデルデータ\ホルダー\BIG\STEP\bbt30-mega-upe-stp_202507\BBT30-MEGA6UPE-55.stp",
)
HMC25S = _first_existing(
    r"D:\ホルダーライブラリ作成\BIG\STEP\bbt30-hmc-s-stp_202507\BBT30-HMC25S-90.stp",
    r"P:\モデルデータ\ホルダー\BIG\STEP\bbt30-hmc-s-stp_202507\BBT30-HMC25S-90.stp",
)


def _same_z_pairs(profile, tol=1.0e-6):
    pairs = []
    for index in range(len(profile) - 1):
        z0, r0 = profile[index]
        z1, r1 = profile[index + 1]
        if abs(z1 - z0) <= tol and abs(r1 - r0) > 0.05:
            pairs.append((index, r0, r1))
    return pairs


def test_collapse_keeps_step_up_after_larger_nut():
    # ナット Ø25.3 のあと首 Ø21 が続き、胴 Ø24.5 へ上がる。
    profile = [
        (0.0, 12.65),
        (0.0, 10.50),
        (3.3, 10.50),
        (3.3, 12.25),
        (22.2, 12.25),
    ]
    collapsed = _collapse_repaired_profile(profile)
    assert collapsed == [
        (0.0, 12.65),
        (0.0, 10.50),
        (3.3, 10.50),
        (3.3, 12.25),
        (22.2, 12.25),
    ]


def test_collapse_keeps_step_down():
    profile = [
        (0.0, 12.25),
        (10.0, 12.25),
        (10.0, 10.50),
        (20.0, 10.50),
    ]
    collapsed = _collapse_repaired_profile(profile)
    assert collapsed == [
        (0.0, 12.25),
        (10.0, 12.25),
        (10.0, 10.50),
        (20.0, 10.50),
    ]


def test_collapse_drops_inner_radius_between_large_cylinders():
    profile = [
        (0.0, 15.00),
        (8.0, 15.00),
        (8.0, 10.00),
        (16.0, 15.00),
    ]
    collapsed = _collapse_repaired_profile(profile)
    assert collapsed == [
        (0.0, 15.00),
        (8.0, 15.00),
        (16.0, 15.00),
    ]


def _assert_step_follows_incoming(path, small_d, large_d):
    if not path.is_file():
        pytest.skip("STEP がありません: {}".format(path))
    profile = analyze_step(str(path))["profile"]
    matches = []
    for index, r0, r1 in _same_z_pairs(profile):
        d0 = 2.0 * r0
        d1 = 2.0 * r1
        if abs(min(d0, d1) - small_d) <= 0.4 and abs(max(d0, d1) - large_d) <= 0.4:
            previous = 2.0 * profile[index - 1][1] if index else d0
            matches.append((previous, d0, d1))
    assert matches, "段差が見つかりません: {}".format(path.name)
    for previous, d0, d1 in matches:
        if abs(previous - small_d) <= 0.6:
            assert d0 < d1, "{} の段差が逆です: {} -> {}".format(path.name, d0, d1)
        if abs(previous - large_d) <= 0.6:
            assert d0 > d1, "{} の段差が逆です: {} -> {}".format(path.name, d0, d1)


def test_mega8n_step_matches_neck():
    _assert_step_follows_incoming(MEGA8N, 21.0, 24.5)


def test_mega6upe_step_matches_neck():
    _assert_step_follows_incoming(MEGA6UPE, 22.5, 30.0)


def test_hmc25s_step_matches_neck():
    _assert_step_follows_incoming(HMC25S, 40.3, 45.6)
