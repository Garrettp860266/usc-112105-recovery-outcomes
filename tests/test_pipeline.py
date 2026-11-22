"""质控口径单元测试：用最小合成资料在临时目录中构造规则场景。"""
from __future__ import annotations

import json
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rehab_qc.calibration import CalibrationBook
from rehab_qc.cohort import build_cohort, observation_window, select_exam
from rehab_qc.comparison import compare_sites
from rehab_qc.io_utils import read_tables
from rehab_qc.pipeline import run_pipeline
from rehab_qc.reviews import (
    DISP_DONE_RATIONALE_CHANGED,
    DISP_STILL_OPEN,
    DISP_WITHDRAW_VERIFY,
    guard_scope_change,
)

DATA = Path(__file__).resolve().parents[1] / "data"
AS_OF = date(2026, 7, 10)
EARLY = date(2026, 7, 4)


def tables():
    loaded, _ = read_tables(DATA)
    return loaded


def book():
    return CalibrationBook(tables()["calibration"])


class ObservationWindowTests(unittest.TestCase):
    def test_boundary_is_day_30_and_window_25_to_30(self):
        start, end = observation_window("2026-06-01")
        self.assertEqual(start, date(2026, 6, 26))
        self.assertEqual(end, date(2026, 7, 1))

    def test_pick_closest_to_boundary_with_deterministic_tiebreak(self):
        exams = [
            {
                "exam": "e26",
                "taken_on": "2026-06-27",
                "received_on": "2026-06-27",
                "score": 1,
            },
            {
                "exam": "e29",
                "taken_on": "2026-06-30",
                "received_on": "2026-06-30",
                "score": 4,
            },
        ]
        picked, window = select_exam(exams, "2026-06-01")
        self.assertEqual(picked["exam"], "e29")
        self.assertEqual(len(window), 2)

    def test_late_exam_invisible_before_received_date(self):
        rows = build_cohort(tables(), book(), EARLY)
        case = next(r for r in rows if r["episode"] == "c-river-18")
        self.assertEqual(case["outcome"], "pending")
        later = build_cohort(tables(), book(), AS_OF)
        case = next(r for r in later if r["episode"] == "c-river-18")
        self.assertEqual(case["outcome"], "improved")
        self.assertEqual(case["selected_exam"], "c-river-18-29")


class CohortAttributionTests(unittest.TestCase):
    def test_transfer_exam_counts_for_original_cohort(self):
        rows = build_cohort(tables(), book(), AS_OF)
        case = next(r for r in rows if r["episode"] == "c-hill-07")
        self.assertEqual(case["site"], "hill")  # 原队列归属
        self.assertTrue(case["transferred"])
        self.assertEqual(case["exam_submitting_site"], "river")  # 接手站提交
        self.assertIsNotNone(case["selected_exam"])

    def test_independent_discharge_is_separate_episode(self):
        rows = build_cohort(tables(), book(), AS_OF)
        episodes = {r["episode"] for r in rows}
        self.assertIn("r-river-02", episodes)
        self.assertIn("c-river-02", episodes)
        self.assertEqual(len(rows), len(episodes))  # 每笔出院事件仅一次


class OutcomeClassificationTests(unittest.TestCase):
    def test_death_is_competing_outcome_and_not_offset(self):
        rows = build_cohort(tables(), book(), AS_OF)
        case = next(r for r in rows if r["episode"] == "c-river-03")
        self.assertEqual(case["outcome"], "death")
        self.assertEqual(case["outcome_reason"], "death_on_or_before_boundary")
        self.assertIsNone(case["selected_exam"])

    def test_refused_distinguished_from_pending(self):
        rows = build_cohort(tables(), book(), AS_OF)
        refused = next(r for r in rows if r["episode"] == "c-river-06")
        pending = next(r for r in rows if r["episode"] == "c-river-11")
        self.assertEqual(refused["outcome"], "refused")
        self.assertEqual(pending["outcome"], "pending")
        self.assertIn("lost_contact", pending["outcome_reason"])

    def test_inconvertible_when_scale_has_no_approved_path(self):
        rows = build_cohort(tables(), book(), AS_OF)
        case = next(r for r in rows if r["episode"] == "c-river-15")
        self.assertEqual(case["outcome"], "inconvertible")
        self.assertEqual(case["calibration"]["paths"], [])

    def test_suspension_only_affects_cases_using_that_evidence(self):
        early = build_cohort(tables(), book(), EARLY)
        later = build_cohort(tables(), book(), AS_OF)
        # daily_a 有独立 signed 边，不受 dual-b 暂停影响
        a_case_early = next(r for r in early if r["episode"] == "c-river-01")
        a_case_later = next(r for r in later if r["episode"] == "c-river-01")
        self.assertEqual(a_case_early["outcome"], a_case_later["outcome"])
        # cmn daily_b 病例在暂停后改走 direct，结论可能翻转
        flipped = next(r for r in later if r["episode"] == "c-hill-08")
        self.assertEqual(flipped["outcome"], "not_improved")
        before = next(r for r in early if r["episode"] == "c-hill-08")
        self.assertEqual(before["outcome"], "improved")


class CalibrationEngineTests(unittest.TestCase):
    def test_discordant_paths_are_preserved_not_averaged(self):
        verdict, detail = book().classify(
            tool="daily_b",
            language="yue",
            severity="moderate",
            item="meal",
            score=2,
            taken_on="2026-06-30",
            as_of=AS_OF,
        )
        self.assertEqual(verdict, "discordant")
        verdicts = {p["verdict"] for p in detail["paths"]}
        self.assertEqual(verdicts, {"independent", "needs_help"})

    def test_edge_visibility_respects_approved_and_suspended(self):
        b = book()
        self.assertEqual(b.edge_status("cmn-moderate-meal-direct", EARLY),
                         "pending_approval")
        self.assertEqual(b.edge_status("cmn-moderate-meal-dual-b", EARLY),
                         "approved")
        self.assertEqual(b.edge_status("cmn-moderate-meal-dual-b", AS_OF),
                         "suspended")

    def test_effective_date_applies_to_exam_date(self):
        # direct 边 effective 2026-05-01：3 月的参照期评估不能使用
        verdict, detail = book().classify(
            tool="daily_b",
            language="cmn",
            severity="moderate",
            item="meal",
            score=2,
            taken_on="2026-03-30",
            as_of=AS_OF,
        )
        self.assertEqual(verdict, "inconvertible")
        self.assertTrue(
            all("direct" not in "/".join(p["edges"]) for p in detail["paths"])
        )


class CohortEdgeCaseTests(unittest.TestCase):
    def _cohort_with(self, episodes, exams, events):
        base = tables()
        patched = {
            **base,
            "episodes": episodes,
            "exams": exams,
            "events": events,
        }
        return build_cohort(patched, book(), AS_OF)

    def _episode(self, episode_id, site="river"):
        return {
            "episode": episode_id,
            "person": episode_id,
            "period": "current",
            "site": site,
            "discharged_on": "2026-06-01",
            "severity": "moderate",
            "language": "cmn",
            "functional_item": "meal",
            "baseline": "needs_help",
        }

    def test_death_takes_priority_even_with_improving_exam(self):
        episodes = [self._episode("e-death")]
        exams = [
            {
                "exam": "e-death-29",
                "episode": "e-death",
                "site": "river",
                "taken_on": "2026-06-30",
                "tool": "daily_a",
                "score": 4,
                "received_on": "2026-06-30",
            }
        ]
        events = [
            {
                "event": "e-death-d",
                "episode": "e-death",
                "kind": "death",
                "happened_on": "2026-06-29",
                "received_on": "2026-06-29",
            }
        ]
        rows = self._cohort_with(episodes, exams, events)
        self.assertEqual(rows[0]["outcome"], "death")
        self.assertIsNone(rows[0]["selected_exam"])

    def test_exam_outside_window_leaves_pending(self):
        episodes = [self._episode("e-outside")]
        exams = [
            {
                "exam": "e-outside-20",
                "episode": "e-outside",
                "site": "river",
                "taken_on": "2026-06-21",
                "tool": "daily_a",
                "score": 4,
                "received_on": "2026-06-21",
            }
        ]
        rows = self._cohort_with(episodes, exams, [])
        self.assertEqual(rows[0]["outcome"], "pending")

    def test_null_score_exam_is_not_usable(self):
        episodes = [self._episode("e-null")]
        exams = [
            {
                "exam": "e-null-29",
                "episode": "e-null",
                "site": "river",
                "taken_on": "2026-06-30",
                "tool": "daily_a",
                "score": None,
                "received_on": "2026-06-30",
            }
        ]
        rows = self._cohort_with(episodes, exams, [])
        self.assertEqual(rows[0]["outcome"], "pending")
        self.assertEqual(rows[0]["window_exam_ids"], [])

    def test_rerun_is_byte_deterministic(self):
        with TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            run_pipeline(DATA, tmp / "a", AS_OF)
            run_pipeline(DATA, tmp / "b", AS_OF)
            for name in [
                "case_results.jsonl",
                "site_comparison.jsonl",
                "review_queue.jsonl",
                "action_reconciliation.jsonl",
                "stratum_evidence.jsonl",
            ]:
                self.assertEqual(
                    (tmp / "a" / name).read_bytes(),
                    (tmp / "b" / name).read_bytes(),
                    name,
                )


class ComparisonTests(unittest.TestCase):
    def test_weights_and_gates_and_interval_recommendation(self):
        rows = build_cohort(tables(), book(), AS_OF)
        comparisons, _ = compare_sites(rows, tables()["review_policy"])
        port_meal = next(
            c for c in comparisons
            if c["site"] == "port" and c["functional_item"] == "meal"
        )
        self.assertEqual(port_meal["recommendation"], "quality_review")
        self.assertGreaterEqual(
            port_meal["common_population_coverage"],
            port_meal["gap_line"] * 0 + 0.7,
        )
        self.assertLess(port_meal["gap_interval"]["upper"], port_meal["gap_line"])
        # 死亡单列且保留在原始分母交代中
        self.assertEqual(port_meal["all_strata_raw_denominators"]["current"], 10)

    def test_suspension_can_make_strata_incomparable(self):
        early_rows = build_cohort(tables(), book(), EARLY)
        later_rows = build_cohort(tables(), book(), AS_OF)
        early_cmp, _ = compare_sites(early_rows, tables()["review_policy"])
        later_cmp, _ = compare_sites(later_rows, tables()["review_policy"])
        hill_meal_early = next(
            c for c in early_cmp
            if c["site"] == "hill" and c["functional_item"] == "meal"
        )
        hill_meal_later = next(
            c for c in later_cmp
            if c["site"] == "hill" and c["functional_item"] == "meal"
        )
        self.assertNotIn(
            "coverage_below_minimum",
            [g["reason"] for g in hill_meal_early["gate_failures"]],
        )
        self.assertIn(
            "coverage_below_minimum",
            [g["reason"] for g in hill_meal_later["gate_failures"]],
        )
        self.assertEqual(hill_meal_later["recommendation"], "verify_records")

    def test_same_supported_weight_set_used_for_both_periods(self):
        rows = build_cohort(tables(), book(), AS_OF)
        comparisons, _ = compare_sites(rows, tables()["review_policy"])
        for comp in comparisons:
            weight_sum = sum(comp["normalized_weights"].values())
            if comp["normalized_weights"]:
                self.assertAlmostEqual(weight_sum, 1.0, places=5)


class ReviewLifecycleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.first = tmp / "m0704"
        self.second = tmp / "m0710"
        run_pipeline(DATA, self.first, EARLY)
        run_pipeline(DATA, self.second, AS_OF, prior_snapshot=self.first)

    def tearDown(self):
        self._tmp.cleanup()

    def test_prior_action_dispositions(self):
        recon = [
            json.loads(line)
            for line in (self.second / "action_reconciliation.jsonl").read_text(
                encoding="utf-8"
            ).splitlines()
            if line.strip()
        ]
        by_id = {r["action"]: r for r in recon}
        self.assertEqual(
            by_id["a1"]["disposition"], DISP_WITHDRAW_VERIFY
        )
        self.assertTrue(by_id["a1"]["signal_flipped"])
        self.assertEqual(
            by_id["a2"]["disposition"], DISP_DONE_RATIONALE_CHANGED
        )
        # 独立同行意见仍成立，open 指派不消失
        self.assertEqual(by_id["a3"]["disposition"], DISP_STILL_OPEN)
        self.assertIn("peer_note", by_id["a3"]["still_valid_independent_sources"])

    def test_scope_change_blocks_automatic_extension(self):
        prior = {"episodes": ["e1"], "sources": ["s1"]}
        current = {"episodes": ["e1", "e2"], "sources": ["s1", "s2"]}
        diff = guard_scope_change(prior, current)
        self.assertTrue(diff["decision_required"])
        self.assertEqual(diff["episodes_added"], ["e2"])
        self.assertEqual(diff["sources_added"], ["s2"])
        same = guard_scope_change(prior, dict(prior))
        self.assertFalse(same["decision_required"])

    def test_parallel_transfer_requests_merge_under_original_site(self):
        from rehab_qc.reviews import build_review_queue

        rows = build_cohort(tables(), book(), AS_OF)
        requests = [
            {"request": "req-1", "episode": "c-hill-07", "site": "river"},
            {"request": "req-2", "episode": "c-hill-07", "site": "river"},
        ]
        queue = build_review_queue(
            {"case_results": rows, "comparisons": []}, [], requests
        )
        entries = [q for q in queue if q["episode"] == "c-hill-07"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["responsible_site"], "hill")
        self.assertEqual(entries[0]["assisting_sites"], ["river"])
        self.assertEqual(
            sorted(entries[0]["parallel_requests"]), ["req-1", "req-2"]
        )

    def test_snapshot_inputs_are_preserved(self):
        self.assertTrue((self.first / "case_actions.jsonl").exists())
        self.assertTrue((self.first / "case_results.jsonl").exists())
        manifest = json.loads(
            (self.second / "run_manifest.json").read_text("utf-8")
        )
        self.assertEqual(manifest["prior_snapshot"], str(self.first))
        self.assertIn("input_fingerprints", manifest)


if __name__ == "__main__":
    unittest.main()
