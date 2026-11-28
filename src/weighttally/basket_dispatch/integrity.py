"""实称篮分窗完整性。

标签泄漏防线：同一个实称篮里的称签来自同一次物理称量，结果高度相关。
若它们被拆进拟合、校准、回放等不同窗口，校准/回放就会"见过"同篮的已核实标签，
得到乐观的偏差估计。命中跨窗的篮，其全部历史签整篮隔离（保留入站凭证）。
当班窗不产生成熟标签，仅出现在当班窗的篮不构成泄漏。
"""
from collections import defaultdict
from dataclasses import replace

from ..tare_versions.contracts import Chronology, WindowRule
from ..tare_versions.service import build_windows

CROSS_WINDOW_REASON = 'BASKET_CROSS_WINDOW'
# 只有带成熟标签的三个历史窗之间串篮才算标签泄漏。
LABELED_FOLDS = ('train', 'calibration', 'replay')


def basket_fold_index(windows):
    """返回每个实称篮在各窗出现的成员明细：{basket_id: {fold: (key, ...)}}。"""
    index = defaultdict(lambda: defaultdict(list))
    for fold, rows in windows.partitions():
        for record in rows:
            if record.basket_id:
                index[record.basket_id][fold].append(record.key)
    return {basket: dict(folds) for basket, folds in index.items()}


def leaking_baskets(windows):
    """返回在两个及以上带标签历史窗中出现的实称篮编号。"""
    leaked = []
    for basket, folds in basket_fold_index(windows).items():
        if len(set(folds) & set(LABELED_FOLDS)) >= 2:
            leaked.append(basket)
    return tuple(sorted(leaked))


def enforce_basket_integrity(windows):
    """把跨历史窗的实称篮整篮移到隔离段，返回 (新分窗, 隔离篮编号)。

    当班窗成员不参与标签泄漏判定，也不会被该规则移走。
    """
    leaked = set(leaking_baskets(windows))
    if not leaked:
        return windows, ()
    pulled = []
    rebuilt = {}
    for fold, rows in windows.partitions():
        kept = []
        for record in rows:
            if fold in LABELED_FOLDS and record.basket_id in leaked:
                pulled.append((record.key, CROSS_WINDOW_REASON))
            else:
                kept.append(record)
        rebuilt[fold] = tuple(kept)
    guarded = replace(windows, excluded=tuple(sorted(windows.excluded + tuple(pulled))), **rebuilt)
    guarded.check_conservation(len(guarded.train) + len(guarded.calibration) + len(guarded.replay)
                               + len(guarded.live) + len(guarded.excluded))
    return guarded, tuple(sorted(leaked))


def build_guarded_windows(records, rule=None):
    """先按时间分窗，再施加整篮同窗约束。"""
    schedule = rule or WindowRule.standard(allow_censor=False)
    windows = build_windows(records, schedule)
    guarded, _ = enforce_basket_integrity(windows)
    return guarded
