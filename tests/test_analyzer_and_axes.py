"""Unit tests for variation axes and AST codebase analyzer."""

from __future__ import annotations

import subprocess
from pathlib import Path

from task_factory.analyzer import analyze_repository, select_regression_tests
from task_factory.axes import get_axes
from task_factory.models import RepoSnapshot


def test_five_orthogonal_axes() -> None:
    axes = get_axes()
    assert len(axes) == 5
    assert [a.axis_id for a in axes] == [1, 2, 3, 4, 5]
    assert len({a.slug for a in axes}) == 5
    for axis in axes:
        assert axis.target_modules
        assert axis.non_overlap_rule


def test_analyze_repository_extracts_symbols_and_tests(tmp_path: Path) -> None:
    repo = tmp_path / "click_sample"
    (repo / "src" / "click").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)

    (repo / "src" / "click" / "__init__.py").write_text(
        '"""Click sample."""\nfrom .types import IntRange\n',
        encoding="utf-8",
    )
    (repo / "src" / "click" / "types.py").write_text(
        "class ParamType:\n    name = 'text'\n\n"
        "class IntRange(ParamType):\n    name = 'int range'\n",
        encoding="utf-8",
    )
    (repo / "src" / "click" / "core.py").write_text(
        "class Command:\n    def invoke(self, ctx):\n        return None\n\n"
        "def helper():\n    return 1\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_basic.py").write_text(
        "import pytest\n\n"
        "def test_plain_command():\n    assert True\n\n"
        "@pytest.mark.parametrize('x', [1, 2])\n"
        "def test_param_command(x):\n    assert x > 0\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    snapshot = RepoSnapshot(
        repo_url="https://github.com/pallets/click",
        tag="8.3.1",
        base_commit=sha,
        local_path=repo,
        baseline_tests_passed=True,
        baseline_test_count=1,
    )
    ctx = analyze_repository(snapshot)

    assert "IntRange" in ctx.existing_param_types
    assert "Command.invoke" in ctx.all_public_symbols
    assert "tests/test_basic.py::test_plain_command" in ctx.existing_test_node_ids
    assert all("test_param_command" not in nid for nid in ctx.existing_test_node_ids)

    selected = select_regression_tests(ctx, ["src/click/core.py"], limit=5)
    assert selected == ["tests/test_basic.py::test_plain_command"]
