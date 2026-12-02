#!/usr/bin/env python3
"""Standalone Harbor nop + oracle + broken-patch mutation validation runner."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from task_factory.cli import run_validate


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Harbor nop, oracle, and mutation tests on all generated tasks."
    )
    parser.add_argument(
        "--tasks-dir",
        type=Path,
        default=Path("output/tasks"),
        help="Path containing generated Harbor task folders",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("output/validation"),
        help="Destination directory for Harbor logs and validation_report.md",
    )
    parser.add_argument(
        "--skip-mutation",
        action="store_true",
        help="Skip broken-patch Docker mutation checks",
    )
    args = parser.parse_args()

    reports = run_validate(
        tasks_dir=args.tasks_dir,
        out_dir=args.out_dir,
        run_mutation=not args.skip_mutation,
    )
    return 0 if all(r.overall_pass for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
