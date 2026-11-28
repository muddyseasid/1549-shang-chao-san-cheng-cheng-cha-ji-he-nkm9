"""实称篮复秤凭证的端到端管线与 HTTP 集成测试。"""
from copy import deepcopy
from pathlib import Path

import pytest

from weighttally.entry import app
from weighttally.pipeline import execute, open_fixture, preview

BASKET_FIXTURE = Path(__file__).resolve().parents[1] / 'sample_data' / 'scale_slips_basket.json'


def basket_dataset():
    return open_fixture(BASKET_FIXTURE)


def test_default_dataset_has_no_basket_voucher():
    assert preview()['basket_voucher'] is None


def test_basket_pipeline_issues_voucher_with_joint_order_and_isolation():
    dataset = basket_dataset()
    report = execute(dataset['records'], 12, 'balanced', as_of=dataset['as_of'])
    voucher = report['basket_voucher']
    assert voucher is not None and voucher['run_id'].startswith('bk-')
    # 工位守恒。
    assert voucher['seats_used'] + voucher['balance'] == 12
    # 同篮合查单存在，且一张工位单覆盖两张过线签。
    joint = next(o for o in voucher['orders'] if o['实称篮'] == 'BK-JOINT' and not o['冻结'])
    assert joint['主查签'] and joint['合查签']
    assert len([k for k in (joint['主查签'], *joint['合查签'])]) >= 2
    # 跨窗泄漏的两张签被整篮隔离，不进入当班/历史建模。
    reasons = {k: c for k, c in _excluded_baskets(dataset)}
    assert reasons.get('WT-1101') == 'BASKET_CROSS_WINDOW'
    assert reasons.get('WT-1185') == 'BASKET_CROSS_WINDOW'
    # 同窗安全组不被误伤。
    assert 'WT-1102' not in reasons and 'WT-1103' not in reasons
    # 暂停票冻结、未确认组登记原因。
    isolated = {x['单号']: x['原因'] for x in voucher['isolated']}
    assert isolated['WT-1258'] == 'UNDERRECORDED_TARE'
    assert 'WT-1256' in isolated and isolated['WT-1256'] == 'BASKET_NOT_CONFIRMED'


def _excluded_baskets(dataset):
    from dataclasses import replace
    from weighttally.scale_slips.service import load_samples
    from weighttally.tare_versions.contracts import WindowRule
    from weighttally.basket_dispatch.integrity import build_guarded_windows
    intake = load_samples(dataset['records'], dataset['as_of'])
    rule = replace(WindowRule.standard(allow_censor=False), as_of=dataset['as_of'])
    return build_guarded_windows(intake.entries, rule).excluded


def test_each_ticket_exposes_risk_attribution_and_balance():
    dataset = basket_dataset()
    voucher = execute(dataset['records'], 12, as_of=dataset['as_of'])['basket_voucher']
    joint_tickets = [t for t in voucher['tickets'] if t['实称篮'] == 'BK-JOINT']
    assert joint_tickets and all('校准风险' in t and '复秤归属单' in t and '工位余量' in t
                                 for t in joint_tickets)
    # 同篮合查的过线签归属到同一张工位单。
    orders = {t['单号']: t['复秤归属单'] for t in joint_tickets if t['是否过线']}
    assert len(set(orders.values())) == 1


def test_rerun_is_idempotent_through_pipeline():
    dataset = basket_dataset()
    first = execute(dataset['records'], 12, as_of=dataset['as_of'])
    second = execute(list(reversed(deepcopy(dataset['records']))), 12, as_of=dataset['as_of'])
    assert first['basket_voucher'] == second['basket_voucher']


def test_reorder_locks_started_work_orders():
    dataset = basket_dataset()
    base = execute(dataset['records'], 12, as_of=dataset['as_of'])
    lead = next(o['主查签'] for o in base['basket_voucher']['orders']
                if o['实称篮'] == 'BK-JOINT' and not o['冻结'])
    reordered = execute(dataset['records'], 12, as_of=dataset['as_of'], started_keys=[lead])
    locked = next(o for o in reordered['basket_voucher']['orders'] if o['主查签'] == lead)
    assert locked['已开工'] and locked['合查签'] == []
    assert reordered['basket_voucher']['run_id'] != base['basket_voucher']['run_id']


def test_http_run_accepts_basket_records_and_started_keys():
    client = app.test_client()
    dataset = basket_dataset()
    response = client.post('/api/weighttally/run', json={
        'records': dataset['records'], 'as_of': dataset['as_of'], 'capacity': 12,
        'started_keys': [],
    })
    assert response.status_code == 200
    body = response.get_json()
    assert body['basket_voucher']['run_id'].startswith('bk-')

    bad = client.post('/api/weighttally/run',
                      json={'records': dataset['records'], 'started_keys': 'WT-1253'})
    assert bad.status_code == 422


def test_completing_basket_evidence_enables_joint_review():
    dataset = basket_dataset()
    before = execute(dataset['records'], 12, as_of=dataset['as_of'])
    completed = deepcopy(dataset['records'])
    for row in completed:
        if row.get('basket_id') == 'BK-PENDING':
            row['basket_confirmed'] = True
    after = execute(completed, 12, as_of=dataset['as_of'])
    assert before['basket_voucher']['run_id'] != after['basket_voucher']['run_id']
    pending_orders = [o for o in after['basket_voucher']['orders'] if o['实称篮'] == 'BK-PENDING']
    # 篮证补齐后，过线签可以同篮合查（出现带合查签的工位单）。
    assert any(o['合查签'] for o in pending_orders)
