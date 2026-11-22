#!/usr/bin/env python3
"""例会质控命令行入口（支持 python3 -I run_qc.py ... 直接运行）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rehab_qc.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
