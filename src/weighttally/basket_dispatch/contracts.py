"""篮复秤调度的不可变契约。"""
from dataclasses import dataclass, field

RISK_LINE = 0.6
# 合查一张工位单最多带上的过线签数，避免单篮无限吞额度。
MAX_JOINT_TICKETS = 4


@dataclass(frozen=True, slots=True)
class BasketTicket:
    key: str
    cohort: str
    basket_id: str
    estimate: float
    state: str
    reason: str
    cost: int
    over_line: bool          # 校准风险是否过线
    hard_paused: bool        # 命中扣皮暂停硬规则
    needs_review: bool       # 人工判读（未确认同篮/校准不足/外推）
    confirmed_basket: bool   # 篮证是否已确认同篮


@dataclass(frozen=True, slots=True)
class BasketOrder:
    """一张工位复秤单：独篮单查或同篮合查。"""
    order_id: str
    basket_id: str
    cohort: str
    seat_cost: int
    lead_key: str            # 主查签（独篮高风险优先）
    joint_keys: tuple[str, ...]   # 同篮合查带过的过线签
    started: bool            # 是否已开工（已开工位重排时锁定）
    blocked: bool            # 暂停/未确认，不能搭单
    note: str

    @property
    def covered_keys(self):
        return (self.lead_key, *self.joint_keys)


@dataclass(frozen=True, slots=True)
class BasketVoucher:
    run_id: str
    capacity: int
    seats_used: int
    balance: int
    orders: tuple[BasketOrder, ...]
    tickets: tuple[BasketTicket, ...]
    isolated: tuple[tuple[str, str], ...]   # (key, 原因)：未确认同篮/暂停不搭单
