"""同篮合查与独篮单查的工位调度。

业务规则：
* 扣皮暂停票（硬规则）不搭单，单独冻结；
* 只有同 `basket_id` 且篮证已确认同篮的签才能合查、共用实绩；未确认的票不能搭单；
* 同篮合查把多张过线签并到一张工位单，让它们赶上本班；
* 只剩一个工位时，独篮的高风险签优先于合查单先查；
* 篮证补齐后可重排未开工单，已开工的工位照留；
* 同输入重跑得到同一凭证，不重复占位。
"""
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
import json

from .contracts import BasketOrder, BasketTicket, BasketVoucher, MAX_JOINT_TICKETS, RISK_LINE

PAUSE_REASON = 'UNDERRECORDED_TARE'
UNCONFIRMED_REASON = 'BASKET_NOT_CONFIRMED'


def build_ticket(key, cohort, basket_id, estimate, state, reason, cost,
                 basket_confirmed):
    hard_paused = state == '暂停' or reason == PAUSE_REASON
    over_line = estimate >= RISK_LINE
    needs_review = state == '人工判读'
    return BasketTicket(key=key, cohort=cohort, basket_id=basket_id, estimate=round(estimate, 6),
                        state=state, reason=reason, cost=cost, over_line=over_line,
                        hard_paused=hard_paused, needs_review=needs_review,
                        confirmed_basket=bool(basket_confirmed))


def _seat_cost(lead_cost, joint_count):
    # 合查在主查工位上逐张加位，但单张工位单最多覆盖 MAX_JOINT_TICKETS 张。
    return lead_cost + joint_count


def plan_basket_orders(tickets, capacity, *, started_keys=()):
    """返回 (工位单, 隔离凭证)。started_keys 内的已开工位在重排时锁定保留。"""
    if type(capacity) is not int or not 1 <= capacity <= 60:
        raise ValueError('本班额度须在 1 至 60 之间')
    started = frozenset(started_keys)
    orders = []
    isolated = []

    # 已开工位照留：锁定其工位占用与覆盖签，不参与重排。
    locked_seats = 0
    locked_keys = set()
    for ticket in tickets:
        if ticket.key in started:
            locked_seats += ticket.cost
            locked_keys.add(ticket.key)
            orders.append(BasketOrder(order_id='', basket_id=ticket.basket_id or ticket.key,
                                      cohort=ticket.cohort, seat_cost=ticket.cost, lead_key=ticket.key,
                                      joint_keys=(), started=True, blocked=ticket.hard_paused,
                                      note='已开工位保留'))
    if locked_seats > capacity:
        raise ArithmeticError('已开工位占用超过本班额度')
    free_capacity = capacity - locked_seats

    pending = [t for t in tickets if t.key not in locked_keys]

    # 1) 暂停票不能搭单，完全冻结；未确认同篮的票不能合查/共用实绩，
    #    但仍可作为独立工位单单查（只是不享受同篮合查）。
    solo_pending = []
    baskets = defaultdict(list)
    unconfirmed = set()
    for ticket in pending:
        if ticket.hard_paused:
            isolated.append((ticket.key, PAUSE_REASON))
            orders.append(BasketOrder(order_id='', basket_id=ticket.basket_id or ticket.key,
                                      cohort=ticket.cohort, seat_cost=0, lead_key=ticket.key,
                                      joint_keys=(), started=False, blocked=True, note='扣皮暂停票不搭单'))
            continue
        if ticket.basket_id and not ticket.confirmed_basket:
            isolated.append((ticket.key, UNCONFIRMED_REASON))
            unconfirmed.add(ticket.key)
            solo_pending.append(ticket)
            continue
        if ticket.basket_id:
            baskets[ticket.basket_id].append(ticket)
        else:
            solo_pending.append(ticket)

    # 2) 同篮合查：工位单须由过线签领衔，主查再带最多 MAX_JOINT_TICKETS-1 张过线签。
    joint_orders = []
    for basket_id, members in baskets.items():
        overline = sorted((t for t in members if t.over_line), key=lambda t: (-t.estimate, t.key))
        # 带篮但未过线的签只作观察，不占工位、不被强行合查（无篮未过线签在下方同样过滤）。
        if not overline:
            continue
        lead = overline[0]
        joints = overline[1:MAX_JOINT_TICKETS]
        joint_orders.append(BasketOrder(order_id='', basket_id=basket_id, cohort=lead.cohort,
                                        seat_cost=_seat_cost(lead.cost, len(joints)), lead_key=lead.key,
                                        joint_keys=tuple(t.key for t in joints), started=False,
                                        blocked=False, note='同篮合查' if joints else '独篮单查'))

    # 3) 无篮且过线的签各自一张工位单；未过线签仅观察。
    solo_orders = [BasketOrder(order_id='', basket_id=t.key, cohort=t.cohort, seat_cost=t.cost,
                               lead_key=t.key, joint_keys=(), started=False, blocked=False, note='独篮单查')
                   for t in solo_pending if t.over_line]

    def risk_of(order):
        table = {t.key: t.estimate for t in pending}
        return max(table[k] for k in order.covered_keys)

    high_risk_solo = sorted((o for o in solo_orders if risk_of(o) >= RISK_LINE),
                            key=lambda o: (-risk_of(o), o.lead_key))
    other_solo = sorted((o for o in solo_orders if risk_of(o) < RISK_LINE),
                        key=lambda o: (-risk_of(o), o.lead_key))
    joint_sorted = sorted(joint_orders, key=lambda o: (-risk_of(o), o.basket_id))

    # 剩一个工位时独篮高风险先查，然后才是合查单，再到其余独篮单。
    queue = high_risk_solo + joint_sorted + other_solo

    accepted = []
    remaining = free_capacity
    for order in queue:
        if order.seat_cost <= remaining:
            accepted.append(order)
            remaining -= order.seat_cost
        # 放不下就跳过（候补语义保留在调用方的处置台账里）。
    orders.extend(accepted)
    return tuple(sorted(orders, key=lambda o: (o.blocked, o.cohort, o.basket_id, o.lead_key))), \
        tuple(sorted(isolated)), remaining


def _canonical(content):
    return json.dumps(content, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def voucher_fingerprint(tickets, capacity, started_keys):
    payload = [
        (t.key, t.basket_id, t.estimate, t.state, t.reason, t.cost, t.confirmed_basket)
        for t in sorted(tickets, key=lambda t: t.key)
    ]
    digest = sha256(_canonical((payload, capacity, tuple(sorted(started_keys)))).encode()).hexdigest()
    return 'bk-' + digest[:16]


def issue_voucher(tickets, capacity, *, started_keys=()):
    started = frozenset(started_keys)
    orders, isolated, free_balance = plan_basket_orders(tickets, capacity, started_keys=started)
    seats_used = sum(o.seat_cost for o in orders if not o.blocked)
    run_id = voucher_fingerprint(tickets, capacity, started)

    numbered = []
    seq = 0
    for order in orders:
        if order.blocked:
            numbered.append(order)
            continue
        seq += 1
        numbered.append(replace(order, order_id=f'{run_id}-{seq:03d}'))

    return BasketVoucher(run_id=run_id, capacity=capacity, seats_used=seats_used,
                         balance=capacity - seats_used, orders=tuple(numbered),
                         tickets=tuple(sorted(tickets, key=lambda t: t.key)), isolated=isolated)
