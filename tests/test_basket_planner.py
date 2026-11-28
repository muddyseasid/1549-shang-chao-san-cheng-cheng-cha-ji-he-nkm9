"""篮复秤调度与凭证测试。"""
import pytest

from weighttally.basket_dispatch.contracts import RISK_LINE
from weighttally.basket_dispatch.planner import (
    PAUSE_REASON,
    UNCONFIRMED_REASON,
    build_ticket,
    issue_voucher,
    plan_basket_orders,
)


def ticket(key, estimate, *, basket=None, state='候选', reason='ABOVE_TRIGGER', cost=1, confirmed=True):
    return build_ticket(key, '甲区', basket, estimate, state, reason, cost, confirmed)


def order_map(voucher):
    return {o.lead_key: o for o in voucher.orders if not o.blocked}


def test_same_basket_overline_tickets_share_one_work_order():
    tickets = [
        ticket('A', 0.8, basket='BK-1'),
        ticket('B', 0.7, basket='BK-1'),
        ticket('C', 0.65, basket='BK-1'),
    ]
    voucher = issue_voucher(tickets, 6)
    order = order_map(voucher)['A']
    assert order.basket_id == 'BK-1'
    assert set(order.covered_keys) == {'A', 'B', 'C'}
    # 三张合查只占 lead + 两张联合位。
    assert order.seat_cost == 3
    assert voucher.seats_used == 3 and voucher.balance == 3


def test_paused_ticket_never_joins_an_order():
    tickets = [
        ticket('P', 0.9, basket='BK-2', state='暂停', reason=PAUSE_REASON),
        ticket('Q', 0.7, basket='BK-2'),
    ]
    voucher = issue_voucher(tickets, 6)
    blocked = {o.lead_key: o for o in voucher.orders if o.blocked}
    assert blocked['P'].note == '扣皮暂停票不搭单' and blocked['P'].seat_cost == 0
    assert dict(voucher.isolated)['P'] == PAUSE_REASON
    # 同篮的正常签不被暂停票拖挂。
    assert order_map(voucher)['Q'].joint_keys == ()


def test_unconfirmed_basket_ticket_cannot_share_performance():
    tickets = [
        ticket('U', 0.75, basket='BK-3', confirmed=False),
        ticket('V', 0.72, basket='BK-3'),
    ]
    voucher = issue_voucher(tickets, 6)
    # 未确认原因仍登记在隔离凭证里。
    assert dict(voucher.isolated)['U'] == UNCONFIRMED_REASON
    # U 仍可独立单查，但不与同篮 V 合查、不共用实绩。
    u_order = order_map(voucher)['U']
    v_order = order_map(voucher)['V']
    assert u_order.joint_keys == () and u_order.basket_id == 'U'
    assert v_order.joint_keys == ()
    assert set(u_order.covered_keys).isdisjoint(set(v_order.covered_keys))


def test_last_seat_prefers_solo_high_risk_over_joint_order():
    # 独篮高风险签 X；同篮合查组 BK-8。容量只够一个工位。
    tickets = [
        ticket('X', 0.95),                      # 独篮高风险
        ticket('J1', 0.8, basket='BK-8'),
        ticket('J2', 0.7, basket='BK-8'),
    ]
    orders, _, _ = plan_basket_orders(tickets, 1)
    admitted = [o for o in orders if not o.blocked]
    assert len(admitted) == 1
    assert admitted[0].lead_key == 'X'


def test_joint_order_lets_multiple_overline_tickets_make_the_shift():
    tickets = [
        ticket('S', 0.95),                      # 独篮高风险
        ticket('J1', 0.8, basket='BK-8'),
        ticket('J2', 0.7, basket='BK-8'),
    ]
    voucher = issue_voucher(tickets, 3)
    admitted = [o for o in voucher.orders if not o.blocked]
    keys = {k for o in admitted for k in o.covered_keys}
    # 独篮 1 位 + 合查 2 位，三张过线签都赶上本班。
    assert keys == {'S', 'J1', 'J2'}


def test_reorder_keeps_started_work_orders_intact():
    tickets = [
        ticket('A', 0.9, basket='BK-1'),
        ticket('B', 0.8, basket='BK-1'),
        ticket('C', 0.7),
    ]
    first = issue_voucher(tickets, 4)
    started = {'A'}                          # A 篮已开工
    second = issue_voucher(tickets, 4, started_keys=started)
    locked = next(o for o in second.orders if o.lead_key == 'A')
    assert locked.started and locked.note == '已开工位保留'
    # 已开工位不再合查新签。
    assert locked.joint_keys == ()
    assert 'B' in {k for o in second.orders if not o.blocked for k in o.covered_keys}


def test_rerun_is_idempotent_and_does_not_double_occupy():
    tickets = [ticket('A', 0.8, basket='BK-1'), ticket('B', 0.7, basket='BK-1')]
    first = issue_voucher(tickets, 5)
    second = issue_voucher(list(reversed(tickets)), 5)
    assert first.run_id == second.run_id
    assert first.orders == second.orders
    assert first.seats_used == second.seats_used
    # 工位占用守恒。
    assert first.seats_used + first.balance == first.capacity


def test_voucher_changes_when_basket_evidence_is_completed():
    tickets = [
        ticket('A', 0.8, basket='BK-1', confirmed=False),
        ticket('B', 0.7, basket='BK-1', confirmed=False),
    ]
    before = issue_voucher(tickets, 5)
    confirmed = [ticket('A', 0.8, basket='BK-1'), ticket('B', 0.7, basket='BK-1')]
    after = issue_voucher(confirmed, 5)
    assert before.run_id != after.run_id
    assert set(order_map(after)['A'].covered_keys) == {'A', 'B'}


def test_capacity_is_conserved_and_validated():
    tickets = [ticket(f'T{i}', 0.7) for i in range(6)]
    voucher = issue_voucher(tickets, 4)
    assert voucher.seats_used + voucher.balance == 4
    with pytest.raises(ValueError, match='额度'):
        issue_voucher(tickets, 0)


def test_non_overline_basket_member_is_not_forced_into_joint_order():
    tickets = [
        ticket('H', 0.55, basket='BK-4'),    # 未过线
        ticket('L', 0.71, basket='BK-4'),    # 过线，领衔
    ]
    voucher = issue_voucher(tickets, 4)
    order = order_map(voucher)['L']
    assert order.lead_key == 'L' and order.joint_keys == ()
    # 未过线签不出现在任何工位单的覆盖集合里。
    covered = {k for o in voucher.orders if not o.blocked for k in o.covered_keys}
    assert 'H' not in covered


def test_voucher_exposes_risk_attribution_and_balance_per_ticket():
    tickets = [ticket('A', 0.83, basket='BK-1'), ticket('B', 0.61, basket='BK-1')]
    voucher = issue_voucher(tickets, 5)
    by_key = {t.key: t for t in voucher.tickets}
    assert by_key['A'].over_line and by_key['A'].basket_id == 'BK-1'
    assert by_key['B'].estimate == pytest.approx(0.61)
    assert voucher.balance >= 0
