"""命令行入口：例会重跑、站点复查表、审阅范围差异。

示例：
  python3 -m rehab_qc.cli run --as-of 2026-07-10 \
      --data data --out runs/2026-07-10 \
      --prior-snapshot meetings/2026-07-04
  python3 -m rehab_qc.cli snapshot --run runs/2026-07-04 --meeting 2026-07-04
  python3 -m rehab_qc.cli scope --prior old_scope.json --current new_scope.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from .pipeline import decide_scope, run_pipeline


def _parse_day(value):
    return date.fromisoformat(value)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="rehab_qc",
        description="出院康复自主能力恢复质控：可重跑的队列、区间与复核工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="按 as-of 口径重跑一次例会分析")
    run.add_argument("--data", type=Path, default=Path("data"))
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--as-of", type=_parse_day, required=True)
    run.add_argument(
        "--prior-snapshot",
        type=Path,
        default=None,
        help="上一轮例会保留的快照目录（含 case_actions.jsonl）",
    )
    run.add_argument(
        "--requests",
        type=Path,
        default=None,
        help="可选：各站并行复核请求 JSONL（字段 request/episode/site）",
    )

    snap = sub.add_parser(
        "snapshot", help="把一次运行冻结为不可变例会快照"
    )
    snap.add_argument("--run", type=Path, required=True)
    snap.add_argument("--meeting", required=True)
    snap.add_argument("--meetings-dir", type=Path, default=Path("meetings"))

    scope = sub.add_parser("scope", help="比较质控审阅范围的新旧差异")
    scope.add_argument("--prior", type=Path, required=True)
    scope.add_argument("--current", type=Path, required=True)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        manifest, *_ = run_pipeline(
            data_dir=args.data,
            out_dir=args.out,
            as_of=args.as_of,
            prior_snapshot=args.prior_snapshot,
            requests_path=args.requests,
        )
        print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    if args.command == "snapshot":
        target = args.meetings_dir / args.meeting
        if target.exists():
            parser.exit(2, f"快照已存在，拒绝覆盖：{target}\n")
        target.parent.mkdir(parents=True, exist_ok=True)
        import shutil

        shutil.copytree(args.run, target)
        print(json.dumps({"frozen_snapshot": str(target)}, ensure_ascii=False))
        return 0

    if args.command == "scope":
        diff = decide_scope(args.prior, args.current)
        print(json.dumps(diff, ensure_ascii=False, indent=2, sort_keys=True))
        return 2 if diff["decision_required"] else 0


if __name__ == "__main__":
    sys.exit(main())
