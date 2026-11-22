"""站点间共同人群加权比较与复核区间。

规则：
- 共同分层 = review_policy 公布的 functional_item × severity 权重行。
- 只有当前期与参照期都存在可分类证据的分层才进入比较；比较必须使用同一套
  有支持的权重（在支持分层上重新归一，权重和与覆盖一并交代）。
- 每期每站每支持分层的可分类病例数需达 least_classified，支持分层权重和需达
  coverage_min，否则只能建议核实资料。
- 仍可能改变改善结论的未分类病例（discordant/inconvertible/pending）进入区间；
  死亡、明确拒访不进入改善率分子摆动，但保留在原始分母交代中，死亡单列。
- 区间全部低于复核线才提出质量复核；跨过复核线或口径不达标只能建议核实。
"""
from __future__ import annotations

from collections import defaultdict

from . import (
    OUTCOME_DEATH,
    OUTCOME_IMPROVED,
    OUTCOME_NOT_IMPROVED,
    OUTCOME_REFUSED,
    REC_NONE,
    REC_REVIEW,
    REC_VERIFY,
    SWING_OUTCOMES,
)


def _stratum_key(row):
    return row["functional_item"], row["severity"]


def _index_policy(policy_rows):
    return {_stratum_key(row): row for row in policy_rows}


def stratum_evidence(cohort_rows, policy_rows):
    """每个共同分层在各期各站的证据情况。"""
    policy = _index_policy(policy_rows)
    buckets = defaultdict(list)
    for row in cohort_rows:
        key = (row["functional_item"], row["severity"])
        if key in policy:
            buckets[(row["period"], row["site"], key)].append(row)

    evidence = {}
    for key in sorted(policy):
        item, severity = key
        per_site = {}
        for site in sorted({r["site"] for r in cohort_rows}):
            entry = {"site": site}
            for period in sorted({r["period"] for r in cohort_rows}):
                rows = buckets.get((period, site, key), [])
                classified = [
                    r
                    for r in rows
                    if r["outcome"] in (OUTCOME_IMPROVED, OUTCOME_NOT_IMPROVED)
                ]
                improved = [r for r in classified if r["outcome"] == OUTCOME_IMPROVED]
                swing = [r for r in rows if r["outcome"] in SWING_OUTCOMES]
                deaths = [r for r in rows if r["outcome"] == OUTCOME_DEATH]
                refused = [r for r in rows if r["outcome"] == OUTCOME_REFUSED]
                entry[period] = {
                    "raw_denominator": len(rows),
                    "classified": len(classified),
                    "improved": len(improved),
                    "swing": len(swing),
                    "swing_by_outcome": {
                        outcome: sum(1 for r in swing if r["outcome"] == outcome)
                        for outcome in sorted(SWING_OUTCOMES)
                    },
                    "deaths": len(deaths),
                    "refused": len(refused),
                    "classified_episodes": sorted(r["episode"] for r in classified),
                }
            per_site[site] = entry
        evidence[f"{item}|{severity}"] = {
            "functional_item": item,
            "severity": severity,
            "weight": policy[key]["weight"],
            "sites": per_site,
        }
    return evidence


def _bounds(cell):
    """分层改善率上下界。

    区间分母为原始分母扣除竞争结局死亡（死亡单列，不删队列）；
    下界=一致改善数/分母，上界=(一致改善数+可摆动未分类数)/分母。
    明确拒访留在分母内，不参与摆动。
    """
    denominator = cell["raw_denominator"] - cell["deaths"]
    if denominator <= 0:
        return None
    lower = cell["improved"] / denominator
    upper = (cell["improved"] + cell["swing"]) / denominator
    return {
        "denominator_excluding_deaths": denominator,
        "point": (
            cell["improved"] / cell["classified"]
            if cell["classified"] > 0
            else None
        ),
        "lower": lower,
        "upper": upper,
    }


def compare_sites(cohort_rows, policy_rows):
    evidence = stratum_evidence(cohort_rows, policy_rows)
    policy = _index_policy(policy_rows)
    periods = sorted({r["period"] for r in cohort_rows})
    reference_period = "reference" if "reference" in periods else periods[0]
    current_period = "current" if "current" in periods else periods[-1]
    sites = sorted({r["site"] for r in cohort_rows})
    items = sorted({row["functional_item"] for row in policy_rows})

    comparisons = []
    for item in items:
        strata = [k for k in evidence if evidence[k]["functional_item"] == item]
        item_policies = [
            policy[(item, evidence[k]["severity"])] for k in strata
        ]
        gap_lines = {row["gap_line"] for row in item_policies}
        coverage_mins = {row["coverage_min"] for row in item_policies}
        if len(gap_lines) != 1 or len(coverage_mins) != 1:
            raise ValueError(
                f"review_policy 中 {item} 的分层口径不一致，无法使用同一套权重比较"
            )
        gap_line = next(iter(gap_lines))
        coverage_min = next(iter(coverage_mins))
        for site in sites:
            supported = []
            unsupported = []
            gate_failures = []
            for key in sorted(strata):
                stratum = evidence[key]
                sev = stratum["severity"]
                ref_cell = stratum["sites"][site][reference_period]
                cur_cell = stratum["sites"][site][current_period]
                both_have = (
                    ref_cell["classified"] > 0 and cur_cell["classified"] > 0
                )
                if not both_have:
                    unsupported.append(
                        {
                            "stratum": key,
                            "reason": "missing_classified_evidence_in_a_period",
                            "reference_classified": ref_cell["classified"],
                            "current_classified": cur_cell["classified"],
                        }
                    )
                    continue
                least = policy[(item, sev)]["least_classified"]
                under = [
                    period_name
                    for period_name, cell in (
                        (reference_period, ref_cell),
                        (current_period, cur_cell),
                    )
                    if cell["classified"] < least
                ]
                if under:
                    gate_failures.append(
                        {
                            "stratum": key,
                            "reason": "below_least_classified",
                            "threshold": least,
                            "periods_under": under,
                        }
                    )
                supported.append((key, stratum, ref_cell, cur_cell))

            raw_weights = sum(evidence[k]["weight"] for k, *_ in supported)
            coverage_ok = raw_weights >= coverage_min
            if not coverage_ok:
                gate_failures.append(
                    {
                        "stratum": None,
                        "reason": "coverage_below_minimum",
                        "supported_weight_sum": round(raw_weights, 6),
                        "threshold": coverage_min,
                    }
                )

            row = {
                "site": site,
                "functional_item": item,
                "reference_period": reference_period,
                "current_period": current_period,
                "gap_line": gap_line,
                "supported_strata": [k for k, *_ in supported],
                "unsupported_strata": unsupported,
                "gate_failures": gate_failures,
                "common_population_coverage": round(raw_weights, 6),
                "normalized_weights": {
                    key: round(evidence[key]["weight"] / raw_weights, 6)
                    for key, *_ in supported
                }
                if raw_weights > 0
                else {},
                "strata": {},
                "raw_denominators": {reference_period: 0, current_period: 0},
                "all_strata_raw_denominators": {
                    reference_period: sum(
                        stratum["sites"][site][reference_period]["raw_denominator"]
                        for stratum in evidence.values()
                        if stratum["functional_item"] == item
                    ),
                    current_period: sum(
                        stratum["sites"][site][current_period]["raw_denominator"]
                        for stratum in evidence.values()
                        if stratum["functional_item"] == item
                    ),
                },
                "deaths": {reference_period: 0, current_period: 0},
                "refused": {reference_period: 0, current_period: 0},
                "gap_interval": None,
                "recommendation": REC_VERIFY if gate_failures else REC_NONE,
                "recommendation_reason": None,
            }

            gap_lower = gap_upper = None
            for key, stratum, ref_cell, cur_cell in supported:
                ref_b = _bounds(ref_cell)
                cur_b = _bounds(cur_cell)
                row["strata"][key] = {
                    "weight_published": stratum["weight"],
                    "reference": {**ref_cell, "bounds": ref_b},
                    "current": {**cur_cell, "bounds": cur_b},
                }
                row["raw_denominators"][reference_period] += ref_cell["raw_denominator"]
                row["raw_denominators"][current_period] += cur_cell["raw_denominator"]
                row["deaths"][reference_period] += ref_cell["deaths"]
                row["deaths"][current_period] += cur_cell["deaths"]
                row["refused"][reference_period] += ref_cell["refused"]
                row["refused"][current_period] += cur_cell["refused"]
                norm_weight = row["normalized_weights"][key]
                # 区间运算：差值下界用 (当前下界-参照上界)，上界用 (当前上界-参照下界)
                lo = (cur_b["lower"] - ref_b["upper"]) * norm_weight
                hi = (cur_b["upper"] - ref_b["lower"]) * norm_weight
                gap_lower = lo if gap_lower is None else gap_lower + lo
                gap_upper = hi if gap_upper is None else gap_upper + hi

            if supported:
                row["gap_interval"] = {
                    "lower": round(gap_lower, 6),
                    "upper": round(gap_upper, 6),
                }
                if not gate_failures:
                    if gap_upper < gap_line:
                        row["recommendation"] = REC_REVIEW
                        row["recommendation_reason"] = "whole_interval_below_gap_line"
                    elif gap_lower <= gap_line <= gap_upper:
                        row["recommendation"] = REC_VERIFY
                        row["recommendation_reason"] = "interval_crosses_gap_line"
                    else:
                        row["recommendation"] = REC_NONE
                        row["recommendation_reason"] = "interval_above_gap_line"
                else:
                    row["recommendation_reason"] = "quality_gate_failed:" + ";".join(
                        g["reason"] for g in gate_failures
                    )
            else:
                row["recommendation_reason"] = (
                    "no_supported_stratum"
                    if not gate_failures
                    else "quality_gate_failed:"
                    + ";".join(g["reason"] for g in gate_failures)
                )
            comparisons.append(row)
    return comparisons, evidence
