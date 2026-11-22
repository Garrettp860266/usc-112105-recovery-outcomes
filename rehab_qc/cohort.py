"""队列构建与单病例结局判定。

口径要点：
- 队列主体是出院事件（episode）；按出院时责任站、功能问项、基线严重度归属。
  同一人的新独立出院事件另起一笔；转站后的有效评估仍归原队列。
- 观察边界为出院日后第 30 日；取第 25–30 日窗口内最接近边界的一次可用评估
  （taken_on 最晚；同日取 received_on 最晚；再同日取评估编号最大，保证可复跑）。
- 观察边界前死亡单列为竞争结局，不使用更早的好转记录抵消。
- 无有效评估时区分：资料未到 pending、明确拒访 refused、量表无法换算 inconvertible。
"""
from __future__ import annotations

from datetime import timedelta

from . import WINDOW_END_DAY, WINDOW_START_DAY
from . import (
    OUTCOME_DEATH,
    OUTCOME_DISCORDANT,
    OUTCOME_IMPROVED,
    OUTCOME_INCONVERTIBLE,
    OUTCOME_NOT_IMPROVED,
    OUTCOME_PENDING,
    OUTCOME_REFUSED,
)
from .io_utils import parse_day, visible_on

VERDICT_TO_OUTCOME = {
    "independent": OUTCOME_IMPROVED,
    "needs_help": OUTCOME_NOT_IMPROVED,
    "discordant": OUTCOME_DISCORDANT,
    "inconvertible": OUTCOME_INCONVERTIBLE,
}


def observation_window(discharged_on):
    discharge = parse_day(discharged_on)
    return discharge + timedelta(days=WINDOW_START_DAY), discharge + timedelta(
        days=WINDOW_END_DAY
    )


def _events_by_episode(event_rows, as_of):
    grouped = {}
    for row in event_rows:
        if not visible_on(row["received_on"], as_of):
            continue
        grouped.setdefault(row["episode"], []).append(row)
    return grouped


def _exams_by_episode(exam_rows, as_of):
    grouped = {}
    for row in exam_rows:
        if row["score"] is None:
            continue
        if not visible_on(row["received_on"], as_of):
            continue
        grouped.setdefault(row["episode"], []).append(row)
    return grouped


def select_exam(exams, discharged_on):
    """窗口内最接近观察边界的一次可用评估。"""
    window_start, boundary = observation_window(discharged_on)
    in_window = [
        row
        for row in exams
        if window_start <= parse_day(row["taken_on"]) <= boundary
    ]
    if not in_window:
        return None, []
    ordered = sorted(
        in_window,
        key=lambda row: (row["taken_on"], row["received_on"], row["exam"]),
    )
    return ordered[-1], in_window


def classify_episode(episode, exam_rows, event_rows, book, as_of):
    """对单个出院事件给出结构化判定。返回字段全部可追溯到原始编号。"""
    _, boundary = observation_window(episode["discharged_on"])
    events = event_rows.get(episode["episode"], [])
    exams = exam_rows.get(episode["episode"], [])

    deaths = [
        e
        for e in events
        if e["kind"] == "death" and parse_day(e["happened_on"]) <= boundary
    ]
    refused = [
        e
        for e in events
        if e["kind"] == "refused" and parse_day(e["happened_on"]) <= boundary
    ]
    missing_events = [e for e in events if e["kind"] == "missing"]
    transfer_events = [e for e in events if e["kind"] == "transfer"]

    picked, window_exams = select_exam(exams, episode["discharged_on"])

    result = {
        "episode": episode["episode"],
        "person": episode["person"],
        "period": episode["period"],
        "site": episode["site"],
        "functional_item": episode["functional_item"],
        "severity": episode["severity"],
        "language": episode["language"],
        "discharged_on": episode["discharged_on"],
        "boundary_on": boundary.isoformat(),
        "baseline": episode["baseline"],
        "window_exam_ids": [row["exam"] for row in window_exams],
        "selected_exam": None,
        "exam_submitting_site": None,
        "transferred": bool(transfer_events),
        "transfer_event_ids": [e["event"] for e in transfer_events],
        "event_ids": [e["event"] for e in events],
        "death_event_ids": [e["event"] for e in deaths],
        "refused_event_ids": [e["event"] for e in refused],
        "missing_event_ids": [e["event"] for e in missing_events],
        "calibration": None,
        "outcome": None,
        "outcome_reason": None,
    }

    # 1. 竞争结局优先：边界前死亡单列，不被任何更早的好转记录抵消。
    if deaths:
        result["outcome"] = OUTCOME_DEATH
        result["outcome_reason"] = "death_on_or_before_boundary"
        return result

    # 2. 明确拒访。
    if refused:
        result["outcome"] = OUTCOME_REFUSED
        result["outcome_reason"] = "explicit_refusal"
        return result

    # 3. 窗口内有可用评估：走校准引擎（转站后由接手站提交的评估同样有效）。
    if picked is not None:
        result["selected_exam"] = picked["exam"]
        result["exam_submitting_site"] = picked["site"]
        verdict, detail = book.classify(
            tool=picked["tool"],
            language=episode["language"],
            severity=episode["severity"],
            item=episode["functional_item"],
            score=picked["score"],
            taken_on=picked["taken_on"],
            as_of=as_of,
        )
        result["calibration"] = {
            "tool": picked["tool"],
            "score": picked["score"],
            "taken_on": picked["taken_on"],
            "received_on": picked["received_on"],
            **detail,
        }
        result["outcome"] = VERDICT_TO_OUTCOME[verdict]
        result["outcome_reason"] = (
            "concordant_paths"
            if result["outcome"] in (OUTCOME_IMPROVED, OUTCOME_NOT_IMPROVED)
            else "calibration_paths_disagree"
            if verdict == "discordant"
            else "no_applicable_calibration"
        )
        return result

    # 4. 无有效评估：区分资料未到与量表无法换算。
    #    有窗口外评估但窗口内缺失，或仅有失联/迟报标记而资料未到 -> pending。
    result["outcome"] = OUTCOME_PENDING
    if missing_events:
        result["outcome_reason"] = "lost_contact_material_pending"
    else:
        result["outcome_reason"] = "no_visible_exam_in_window"
    return result


def build_cohort(tables, book, as_of):
    exam_rows = _exams_by_episode(tables["exams"], as_of)
    event_rows = _events_by_episode(tables["events"], as_of)
    results = [
        classify_episode(episode, exam_rows, event_rows, book, as_of)
        for episode in sorted(tables["episodes"], key=lambda r: r["episode"])
    ]
    return results
