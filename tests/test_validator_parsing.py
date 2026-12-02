"""Unit tests for Harbor output parsing, mutation patching, and validation report emission."""

from __future__ import annotations

import json
from pathlib import Path

from task_factory.models import HarborTrialResult, TaskValidationReport
from task_factory.validator import (
    _discover_harbor_artifacts,
    _extract_reward,
    mutate_patch_text,
    write_validation_reports,
)


def test_discover_and_extract_reward(tmp_path: Path) -> None:
    nested = tmp_path / "job_001" / "verifier"
    nested.mkdir(parents=True)
    (nested / "reward.txt").write_text("1.0\n", encoding="utf-8")
    (nested / "verifier_summary.json").write_text(
        json.dumps({"reward": 1.0, "pass_to_pass": {"exit_code": 0}, "fail_to_pass": {"exit_code": 0}}),
        encoding="utf-8",
    )
    (tmp_path / "job_001" / "result.json").write_text(
        json.dumps({"trial": {"reward": 1.0}}),
        encoding="utf-8",
    )

    reward_path, result_path, summary = _discover_harbor_artifacts(tmp_path)
    assert reward_path is not None
    assert result_path is not None
    assert summary["reward"] == 1.0
    assert _extract_reward(reward_path, result_path, summary) == 1.0


def test_mutate_patch_text_corrupts_added_return() -> None:
    sample_patch = (
        "diff --git a/src/click/types.py b/src/click/types.py\n"
        "--- a/src/click/types.py\n"
        "+++ b/src/click/types.py\n"
        "@@ -1,2 +1,5 @@\n"
        " class ParamType:\n"
        "+    def convert(self, value):\n"
        "+        return value.upper()\n"
    )
    mutated = mutate_patch_text(sample_patch)
    assert "mutated-broken-feature" in mutated
    assert "return value.upper()" not in mutated


def test_write_validation_reports(tmp_path: Path) -> None:
    task_dir = tmp_path / "tasks" / "click-axis1-sample"
    task_dir.mkdir(parents=True)
    report = TaskValidationReport(
        task_id="click-axis1-sample",
        task_dir=task_dir,
        nop=HarborTrialResult(mode="nop", exit_code=0, reward=0.0, passed=True, output_dir=tmp_path / "nop"),
        oracle=HarborTrialResult(mode="oracle", exit_code=0, reward=1.0, passed=True, output_dir=tmp_path / "oracle"),
        mutation=HarborTrialResult(
            mode="mutation", exit_code=0, reward=0.0, passed=True, output_dir=tmp_path / "mut"
        ),
        overall_pass=True,
    )
    md_path, json_path = write_validation_reports([report], tmp_path / "out")
    md_text = md_path.read_text(encoding="utf-8")
    assert "| `click-axis1-sample` | `0.0` | `1.0` | `0.0` | **PASS** |" in md_text
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed[0]["overall_pass"] is True
