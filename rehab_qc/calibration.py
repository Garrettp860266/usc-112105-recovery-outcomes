"""校准引擎。

一条校准边只在同时满足以下条件时可用于某次评估：
1. 语言、严重度、功能问项与病例一致；
2. 评估分数落在边的支持区间 [minimum, maximum]；
3. effective <= 评估日期（适用评估日期）；
4. approved <= 例会 as-of（认可后方可见）；
5. suspended 为空，或 as-of < suspended（暂停当天起不可用）。

从评估量表到 independent 节点的每条完整路径产生一个自主判定；
若两条都获认可的路径给出相反判定，保留分歧（discordant），
不做平均、不替病例下改善结论。
"""
from __future__ import annotations

from datetime import date

from .io_utils import parse_day

INDEPENDENT_NODE = "independent"


class CalibrationBook:
    def __init__(self, edge_rows):
        self._edges = []
        for row in edge_rows:
            self._edges.append(
                {
                    **row,
                    "effective_day": parse_day(row["effective"]),
                    "approved_day": parse_day(row["approved"]),
                    "suspended_day": parse_day(row["suspended"]),
                }
            )

    def edge_status(self, edge_id: str, as_of: date) -> str:
        """供例会追溯：approved / suspended / pending_approval / unknown。"""
        for edge in self._edges:
            if edge["edge"] == edge_id:
                if edge["suspended_day"] is not None and as_of >= edge["suspended_day"]:
                    return "suspended"
                if as_of < edge["approved_day"]:
                    return "pending_approval"
                return "approved"
        return "unknown"

    def applicable_edges(self, *, language, severity, item, score, taken_on, as_of):
        """返回该评估在 as-of 口径下全部可用的校准边（含边本身）。"""
        taken = parse_day(taken_on)
        result = []
        for edge in self._edges:
            if edge["language"] != language or edge["severity"] != severity:
                continue
            if edge["item"] != item:
                continue
            if not (edge["minimum"] <= score <= edge["maximum"]):
                continue
            if taken < edge["effective_day"]:
                continue
            if as_of < edge["approved_day"]:
                continue
            if edge["suspended_day"] is not None and as_of >= edge["suspended_day"]:
                continue
            result.append(edge)
        return result

    def classify(self, *, tool, language, severity, item, score, taken_on, as_of):
        """返回 (verdict, detail)。

        verdict:
          "independent" / "needs_help" —— 所有适用路径判定一致；
          "discordant" —— 适用路径跨自主门槛；
          "inconvertible" —— 无任何通向 independent 的适用路径。
        detail 记录全部路径及其使用的边编号，供站点复查。
        """
        edges = self.applicable_edges(
            language=language,
            severity=severity,
            item=item,
            score=score,
            taken_on=taken_on,
            as_of=as_of,
        )
        # 邻接表：from_scale -> [(to_scale, edge)]
        adjacency = {}
        for edge in edges:
            adjacency.setdefault(edge["from_scale"], []).append(
                (edge["to_scale"], edge)
            )

        paths = []

        def walk(node, used_edges, verdicts_seen):
            if node == INDEPENDENT_NODE:
                # 到达目标节点：最后一条边的 independent_from 决定原分归属
                last_edge = used_edges[-1]
                verdict = (
                    "independent"
                    if score >= last_edge["independent_from"]
                    else "needs_help"
                )
                paths.append(
                    {
                        "edges": [e["edge"] for e in used_edges],
                        "verdict": verdict,
                    }
                )
                return
            for next_node, edge in adjacency.get(node, []):
                if edge in used_edges:  # 防御环
                    continue
                walk(next_node, used_edges + [edge], verdicts_seen)

        walk(tool, [], set())

        if not paths:
            return "inconvertible", {
                "applicable_edges": sorted(e["edge"] for e in edges),
                "paths": [],
            }

        verdicts = {p["verdict"] for p in paths}
        if len(verdicts) == 1:
            verdict = next(iter(verdicts))
        else:
            verdict = "discordant"
        return verdict, {
            "applicable_edges": sorted(e["edge"] for e in edges),
            "paths": sorted(paths, key=lambda p: p["edges"]),
        }
