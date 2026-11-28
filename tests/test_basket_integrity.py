"""实称篮入站解析与整篮同窗（防标签泄漏）测试。"""
from dataclasses import replace

import pytest

from weighttally.pipeline import open_fixture
from weighttally.scale_slips.service import load_samples, read_assay
from weighttally.tare_versions.service import build_windows
from weighttally.basket_dispatch.integrity import (
    CROSS_WINDOW_REASON,
    build_guarded_windows,
    enforce_basket_integrity,
    leaking_baskets,
)


def base_record():
    return dict(open_fixture()['records'][0])


def test_basket_fields_default_to_absent():
    parsed = read_assay(base_record())
    assert parsed.basket_id is None and parsed.basket_confirmed is False


def test_basket_id_is_nfkc_normalized_and_kept():
    source = {**base_record(), 'basket_id': '　ＢＫ-０１　', 'basket_confirmed': True}
    parsed = read_assay(source)
    assert parsed.basket_id == 'BK-01' and parsed.basket_confirmed is True


@pytest.mark.parametrize('bad', [123, [], '\t', 'x' * 65])
def test_invalid_basket_id_is_isolated(bad):
    report = load_samples([{**base_record(), 'basket_id': bad}], 96)
    assert not report.entries
    assert report.issues[0].code == 'BASKET_ID_INVALID'


def test_confirmation_flag_without_basket_is_rejected():
    report = load_samples([{**base_record(), 'basket_confirmed': True}], 96)
    assert report.issues[0].code == 'BASKET_FLAG_REQUIRES_ID'


def test_non_boolean_confirmation_flag_is_rejected():
    report = load_samples([{**base_record(), 'basket_id': 'BK-9', 'basket_confirmed': 'yes'}], 96)
    assert report.issues[0].code == 'BASKET_FLAG_INVALID'


def _record(key, day, basket, *, fold):
    row = replace(read_assay(base_record()), key=key, day=day, received=day,
                  result_day=day + 1, outcome=0.0, observed=True, basket_id=basket)
    return row


def test_basket_split_across_history_windows_is_fully_pulled():
    # BK-1 同时落在拟合窗（day 2）和校准窗（day 45）。
    rows = (
        _record('A', 2, 'BK-1', fold='train'),
        _record('B', 45, 'BK-1', fold='cal'),
        _record('C', 3, 'BK-2', fold='train'),
    )
    windows = build_windows(rows)
    assert set(leaking_baskets(windows)) == {'BK-1'}
    guarded, leaked = enforce_basket_integrity(windows)
    assert leaked == ('BK-1',)
    retained_keys = {r.key for fold in ('train', 'calibration', 'replay') for r in getattr(guarded, fold)}
    assert retained_keys == {'C'}
    assert dict(guarded.excluded).get('A') == CROSS_WINDOW_REASON
    assert dict(guarded.excluded).get('B') == CROSS_WINDOW_REASON
    # 守恒：没有单据丢失。
    total = sum(len(getattr(guarded, f)) for f in ('train', 'calibration', 'replay', 'live')) + len(guarded.excluded)
    assert total == len(rows)


def test_single_window_basket_is_not_leakage():
    rows = (
        _record('A', 2, 'BK-1', fold='train'),
        _record('B', 3, 'BK-1', fold='train'),
        _record('C', 45, None, fold='cal'),
    )
    windows = build_windows(rows)
    assert leaking_baskets(windows) == ()
    guarded, leaked = enforce_basket_integrity(windows)
    assert leaked == () and guarded is windows


def test_live_window_membership_alone_is_not_leakage():
    # 同一篮只出现在当班窗，即便有多张也不隔离。
    rows = (
        replace(_record('A', 89, 'BK-7', fold='live'), outcome=None, result_day=None),
        replace(_record('B', 90, 'BK-7', fold='live'), outcome=None, result_day=None),
    )
    windows = build_windows(rows)
    guarded, leaked = enforce_basket_integrity(windows)
    assert leaked == ()
    assert {r.key for r in guarded.live} == {'A', 'B'}


def test_guarded_builder_is_isolation_order_independent():
    rows = [
        _record('A', 2, 'BK-1', fold='train'),
        _record('B', 45, 'BK-1', fold='cal'),
    ]
    first = build_guarded_windows(rows)
    second = build_guarded_windows(list(reversed(rows)))
    assert first.excluded == second.excluded
    assert {k for k, _ in first.excluded} == {'A', 'B'}
