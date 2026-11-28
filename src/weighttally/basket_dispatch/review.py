"""从主管线的当班处置行构造实称篮复秤凭证。

主管线的 rows 已含每张签的校准估计、处置状态、原因与工位代价；这里只做篮维度的
聚合，不重新打分，保证篮凭证与签发方案同源。
"""
from .planner import build_ticket, issue_voucher


def tickets_from_rows(rows):
    """rows：pipeline.rows_for 产出的当班签处置行（含 measurements/state/estimate）。"""
    tickets = []
    for row in rows:
        measurements = row['measurements']
        basket_id = measurements.get('basket_id')
        confirmed = bool(measurements.get('basket_confirmed'))
        tickets.append(build_ticket(
            key=row['key'], cohort=row['zone'], basket_id=basket_id,
            estimate=row['estimate'], state=row['state'], reason=row['reason'],
            cost=row['cost'], basket_confirmed=confirmed,
        ))
    return tuple(tickets)


def basket_review(rows, capacity, *, started_keys=()):
    """生成篮复秤凭证；没有任何实称篮时返回 None，前端不展示该模块。"""
    tickets = tickets_from_rows(rows)
    if not any(t.basket_id for t in tickets):
        return None
    return issue_voucher(tickets, capacity, started_keys=tuple(started_keys))


def voucher_evidence(voucher):
    """逐票可查的凭证视图：每张签的校准风险、复秤归属、工位余量。"""
    order_of = {}
    for order in voucher.orders:
        for key in order.covered_keys:
            order_of[key] = order
    lines = []
    for ticket in voucher.tickets:
        order = order_of.get(ticket.key)
        lines.append({
            '单号': ticket.key,
            '实称篮': ticket.basket_id or '—',
            '作业区': ticket.cohort,
            '校准风险': ticket.estimate,
            '是否过线': ticket.over_line,
            '处置状态': ticket.state,
            '复秤归属单': order.order_id if order and order.order_id else '不派工位',
            '合查同篮': list(order.joint_keys) if order and ticket.key == order.lead_key else [],
            '工位余量': voucher.balance,
            '篮证已确认': ticket.confirmed_basket,
        })
    return lines
