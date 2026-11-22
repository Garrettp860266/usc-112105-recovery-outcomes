"""例会复核：旧指派生命周期、本期复核队列与审阅范围控制。

口径：
- 保留原例会用到的口径、病例和证据（快照目录不可变）。
- 被暂停的换算证据若正是某次指派依据，需指出：仍成立 / 撤回待核实 /
  已完成复核但来由发生变化；其他独立证据（如 peer_note）仍成立时，
  复核不能仅因一条路径撤回而消失。
- 转站病例以原队列责任站为主归属，接手站协查其提交的有效资料。
- 质控核准/撤回以审阅时的病例与证据范围为准；范围在审阅期间变化时，
  先列新旧差异再请质控决定，不自动扩展已同意的动作。
"""
from __future__ import annotations

from pathlib import Path

from . import (
    OUTCOME_DISCORDANT,
    OUTCOME_IMPROVED,
    OUTCOME_INCONVERTIBLE,
    OUTCOME_NOT_IMPROVED,
    SWING_OUTCOMES,
)
from .io_utils import read_jsonl

# 旧指派对当前病例判定的处置
DISP_STILL_OPEN = "still_holds"                 # 指派仍成立
DISP_WITHDRAW_VERIFY = "withdraw_pending_verification"  # 依据暂停、待核实
DISP_DONE_RATIONALE_CHANGED = "done_rationale_changed"  # 已完成但来由变化
DISP_DONE_STILL = "done_still_holds"            # 已完成且来由不变
DISP_EVIDENCE_LOST = "supporting_evidence_no_longer_applicable"


def _source_kinds(sources):
    calibration_sources = [s for s in sources if s != "peer_note"]
    independent_sources = [s for s in sources if s == "peer_note"]
    return calibration_sources, independent_sources


def reconcile_prior_actions(snapshot_dir: Path, current_run: dict, book, as_of):
    """对照上一轮例会快照与本期运行，逐条给出旧指派处置。"""
    prior_actions = read_jsonl(Path(snapshot_dir) / "case_actions.jsonl")
    current_by_episode = {
        row["episode"]: row for row in current_run["case_results"]
    }
    reconciled = []
    for action in prior_actions:
        episode_id = action["episode"]
        current = current_by_episode.get(episode_id)
        calib_sources, independent_sources = _source_kinds(action["sources"])
        statuses = {edge: book.edge_status(edge, as_of) for edge in calib_sources}
        suspended = sorted(e for e, st in statuses.items() if st == "suspended")
        pending = sorted(e for e, st in statuses.items() if st == "pending_approval")

        entry = {
            "action": action["action"],
            "prior_meeting": action["meeting"],
            "episode": episode_id,
            "responsible_site": action["site"],
            "prior_state": action["state"],
            "prior_sources": list(action["sources"]),
            "source_status_now": statuses,
            "suspended_sources": suspended,
            "still_valid_independent_sources": independent_sources,
            "current_outcome": current["outcome"] if current else None,
            "current_calibration_paths": (
                current["calibration"]["paths"]
                if current and current.get("calibration")
                else []
            ),
            "disposition": None,
            "disposition_reason": None,
        }

        prior_verdict = _verdict_at_snapshot(snapshot_dir, episode_id)
        entry["verdict_at_prior_meeting"] = prior_verdict
        current_verdict = (
            "independent"
            if current and current["outcome"] == OUTCOME_IMPROVED
            else "non_independent"
            if current
            else None
        )
        entry["verdict_now"] = current_verdict
        signal_flipped = (
            prior_verdict is not None
            and current_verdict is not None
            and prior_verdict != current_verdict
        )
        entry["signal_flipped"] = signal_flipped

        if action["state"] == "done":
            if suspended or pending or signal_flipped:
                entry["disposition"] = DISP_DONE_RATIONALE_CHANGED
                reasons = []
                if suspended:
                    reasons.append("calibration_suspended")
                if pending:
                    reasons.append("approval_no_longer_visible")
                if signal_flipped:
                    reasons.append("case_signal_flipped")
                entry["disposition_reason"] = ";".join(reasons)
            else:
                entry["disposition"] = DISP_DONE_STILL
                entry["disposition_reason"] = "completed_and_rationale_unchanged"
            reconciled.append(entry)
            continue

        # open 状态
        if independent_sources and not suspended and not pending:
            entry["disposition"] = DISP_STILL_OPEN
            entry["disposition_reason"] = "independent_evidence_supports_continuation"
        elif independent_sources:
            # 一条校准路径暂停，但独立证据仍在：复核不消失，仅标注待核实部分
            entry["disposition"] = DISP_STILL_OPEN
            entry["disposition_reason"] = (
                "independent_evidence_remains;suspended_path_needs_verification"
            )
        elif suspended:
            if signal_flipped:
                entry["disposition"] = DISP_WITHDRAW_VERIFY
                entry["disposition_reason"] = (
                    "calibration_suspended_and_case_signal_flipped"
                )
            else:
                entry["disposition"] = DISP_WITHDRAW_VERIFY
                entry["disposition_reason"] = "sole_calibration_basis_suspended"
        elif pending:
            entry["disposition"] = DISP_WITHDRAW_VERIFY
            entry["disposition_reason"] = "calibration_no_longer_visible_as_of_meeting"
        else:
            entry["disposition"] = DISP_STILL_OPEN
            entry["disposition_reason"] = "sources_still_approved"
        reconciled.append(entry)
    return reconciled


def _verdict_at_snapshot(snapshot_dir: Path, episode_id: str):
    """从保留的快照里取该病例在原例会口径下的判定，不重新计算。"""
    path = Path(snapshot_dir) / "case_results.jsonl"
    if not path.exists():
        return None
    for row in read_jsonl(path):
        if row["episode"] == episode_id:
            if row["outcome"] == OUTCOME_IMPROVED:
                return "independent"
            if row["outcome"] in (
                OUTCOME_NOT_IMPROVED,
                OUTCOME_DISCORDANT,
                OUTCOME_INCONVERTIBLE,
            ):
                return "non_independent"
            return row["outcome"]
    return None


def build_review_queue(current_run: dict, reconciled, requests=None):
    """生成本期复核队列与责任站点。

    队列来源：
    1. 站点比较建议质量复核/核实资料所覆盖的站点×问项；
    2. 旧 open 指派经处置后仍成立或需撤回待核实的病例；
    转站病例以原队列站点为主、接手站为协查；requests 中接手站的并行请求
    合并为同一条队列记录，不重复立项。
    """
    requests = requests or []
    request_by_episode = {}
    for req in requests:
        request_by_episode.setdefault(req["episode"], []).append(req)

    queue = []
    seen = set()

    # 站点明确请求复核的病例：无论当前结局如何都立项，以原队列责任站为主
    case_index = {row["episode"]: row for row in current_run["case_results"]}
    for episode_id in sorted(request_by_episode):
        case = case_index.get(episode_id)
        if case is None:
            continue
        seen.add(episode_id)
        queue.append(
            _queue_entry(
                case,
                {
                    "action": None,
                    "disposition": "station_request",
                    "disposition_reason": "parallel_station_review_request",
                    "prior_sources": [],
                },
                request_by_episode,
            )
        )

    # 旧指派延续
    for entry in reconciled:
        if entry["disposition"] not in (
            DISP_STILL_OPEN,
            DISP_WITHDRAW_VERIFY,
        ):
            continue
        episode_id = entry["episode"]
        case = next(
            r for r in current_run["case_results"] if r["episode"] == episode_id
        )
        seen.add(episode_id)
        queue.append(_queue_entry(case, entry, request_by_episode))

    # 比较信号产生的新候选：只纳入仍可能改变结论的未分类病例，
    # 分层级的质量复核/核实信号保留在 site_comparison 行中，不逐病例灌水。
    actionable_outcomes = SWING_OUTCOMES
    for comp in current_run["comparisons"]:
        if comp["recommendation"] == "no_action":
            continue
        for case in current_run["case_results"]:
            if case["episode"] in seen:
                continue
            if case["site"] != comp["site"]:
                continue
            if case["functional_item"] != comp["functional_item"]:
                continue
            if case["outcome"] not in actionable_outcomes:
                continue
            seen.add(case["episode"])
            queue.append(
                _queue_entry(
                    case,
                    {
                        "action": None,
                        "disposition": comp["recommendation"],
                        "disposition_reason": comp["recommendation_reason"],
                        "prior_sources": [],
                    },
                    request_by_episode,
                )
            )

    return sorted(queue, key=lambda q: (q["responsible_site"], q["episode"]))


def _queue_entry(case, origin, request_by_episode):
    submitting_sites = sorted(
        {
            r["exam_submitting_site"]
            for r in [case]
            if r.get("exam_submitting_site")
            and r["exam_submitting_site"] != r["site"]
        }
    )
    parallel = request_by_episode.get(case["episode"], [])
    assisting = sorted(
        set(submitting_sites) | {q["site"] for q in parallel if q["site"] != case["site"]}
    )
    return {
        "episode": case["episode"],
        "person": case["person"],
        "period": case["period"],
        "functional_item": case["functional_item"],
        "severity": case["severity"],
        "responsible_site": case["site"],
        "assisting_sites": assisting,
        "transferred": case["transferred"],
        "outcome": case["outcome"],
        "selected_exam": case["selected_exam"],
        "calibration_paths": case["calibration"]["paths"]
        if case.get("calibration")
        else [],
        "origin_action": origin.get("action"),
        "origin_disposition": origin["disposition"],
        "origin_reason": origin.get("disposition_reason"),
        "parallel_requests": [q.get("request") for q in parallel],
    }


def scope_diff(prior_scope: dict, current_scope: dict):
    """列出审阅期间病例范围与证据范围的新旧差异。"""
    prior_cases = set(prior_scope.get("episodes", []))
    current_cases = set(current_scope.get("episodes", []))
    prior_evidence = set(prior_scope.get("sources", []))
    current_evidence = set(current_scope.get("sources", []))
    return {
        "episodes_added": sorted(current_cases - prior_cases),
        "episodes_removed": sorted(prior_cases - current_cases),
        "sources_added": sorted(current_evidence - prior_evidence),
        "sources_removed": sorted(prior_evidence - current_evidence),
        "scope_unchanged": prior_cases == current_cases
        and prior_evidence == current_evidence,
    }


def guard_scope_change(prior_scope: dict, current_scope: dict):
    """范围变化时不允许自动扩展，返回差异与阻断标记。"""
    diff = scope_diff(prior_scope, current_scope)
    diff["decision_required"] = not diff["scope_unchanged"]
    diff["instruction"] = (
        "请质控人员先核对新旧差异，再决定是否对新增病例/证据授权"
        if diff["decision_required"]
        else "范围未变，可按原授权执行"
    )
    return diff
