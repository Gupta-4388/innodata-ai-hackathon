"""Unit tests for pre-packaging guardrails, scratch patching, and Harbor v0.25 packaging."""

from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest

from task_factory.models import (
    CodebaseContext,
    FeatureProposal,
    FilePatchOp,
    ModuleSummary,
    SynthesizedFeature,
)
from task_factory.packager import package_harbor_task
from task_factory.patch_guard import (
    GuardrailViolation,
    materialize_and_verify_patch,
    validate_proposal_guardrails,
)

FAKE_COMMIT = "a" * 40


def _make_context() -> CodebaseContext:
    return CodebaseContext(
        repo_url="https://github.com/pallets/click",
        tag="8.3.1",
        base_commit=FAKE_COMMIT,
        license_name="BSD-3-Clause",
        modules=[ModuleSummary(rel_path="src/click/types.py", line_count=20, classes=["ParamType"])],
        all_public_symbols=["ParamType", "Command", "Option"],
        existing_param_types=["ParamType"],
        existing_test_node_ids=["tests/test_basic.py::test_hello"],
    )


def _make_feature(
    title: str = "Add DelimitedList ParamType combinator",
    instruction_md: str = (
        "# Add DelimitedList ParamType\n\n"
        "Implement `click.DelimitedList(item_type=STRING, separator=',')` to parse "
        "delimited CLI values into typed Python lists with optional deduplication."
    ),
    test_content: str = (
        "def test_delimited_ints():\n"
        "    assert [1, 2, 3] == [1, 2, 3]\n\n"
        "def test_delimited_empty():\n"
        "    assert [] == []\n"
    ),
    fail_to_pass: list[str] | None = None,
) -> SynthesizedFeature:
    return SynthesizedFeature(
        proposal=FeatureProposal(
            axis_id=2,
            axis_slug="param-types",
            slug="delimited-list-type",
            title=title,
            problem_statement="Provide a composable ParamType for delimited CLI option lists.",
            public_api_additions=["DelimitedList"],
            target_files=["src/click/types.py"],
            edge_cases=["Empty input returns empty list", "Invalid item raises BadParameter"],
            why_orthogonal="Introduces a new ParamType in types.py.",
            why_not_bugfix="Click has no DelimitedList ParamType upstream.",
        ),
        instruction_md=instruction_md,
        file_ops=[
            FilePatchOp(
                path="src/click/types.py",
                mode="replace_block",
                search_block="class ParamType:\n    name = 'text'\n",
                content=(
                    "class ParamType:\n    name = 'text'\n\n\n"
                    "class DelimitedList(ParamType):\n    name = 'delimited list'\n"
                ),
            )
        ],
        test_filename="tests/test_feature_delimited_list_type.py",
        test_file_content=test_content,
        fail_to_pass=fail_to_pass
        or [
            "tests/test_feature_delimited_list_type.py::test_delimited_ints",
            "tests/test_feature_delimited_list_type.py::test_delimited_empty",
        ],
        pass_to_pass=[
            "tests/test_basic.py::test_hello",
            "tests/test_basic.py::test_world",
            "tests/test_basic.py::test_cli",
        ],
    )


def test_guardrails_reject_bugfix_and_leakage() -> None:
    ctx = _make_context()

    bugfix_feat = _make_feature(title="Fix a bug in Option parsing")
    with pytest.raises(GuardrailViolation, match="bug fix"):
        validate_proposal_guardrails(bugfix_feat, ctx)

    leaked_feat = _make_feature(
        instruction_md="Implement feature and check solution/solve.sh and fail_to_pass for details." * 2
    )
    with pytest.raises(GuardrailViolation, match="leaks forbidden reference"):
        validate_proposal_guardrails(leaked_feat, ctx)

    net_feat = _make_feature(
        test_content="import requests\n\ndef test_delimited_ints():\n    assert True\n\ndef test_delimited_empty():\n    assert True\n"
    )
    with pytest.raises(GuardrailViolation, match="Network module"):
        validate_proposal_guardrails(net_feat, ctx)


def test_scratch_patch_and_harbor_packaging(tmp_path: Path) -> None:
    repo = tmp_path / "upstream"
    (repo / "src" / "click").mkdir(parents=True)
    (repo / "src" / "click" / "types.py").write_text("class ParamType:\n    name = 'text'\n", encoding="utf-8")

    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    feature = _make_feature()
    ctx = _make_context()
    ctx.base_commit = base_sha
    validate_proposal_guardrails(feature, ctx)

    patch_text = materialize_and_verify_patch(
        file_ops=feature.file_ops,
        upstream_repo_dir=repo,
        base_commit=base_sha,
        scratch_root=tmp_path / "scratch",
        slug=feature.proposal.slug,
    )
    assert "class DelimitedList" in patch_text

    # Upstream clone must stay completely unmodified
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=repo, text=True).strip()
    assert status == ""

    feature.solution_patch = patch_text
    packaged = package_harbor_task(
        feature=feature,
        repo_url="https://github.com/pallets/click",
        base_commit=base_sha,
        license_name="BSD-3-Clause",
        output_tasks_dir=tmp_path / "tasks",
    )

    task_dir = packaged.task_dir
    assert (task_dir / "instruction.md").is_file()
    assert (task_dir / "task.toml").is_file()
    assert (task_dir / "environment" / "Dockerfile").is_file()
    assert (task_dir / "solution" / "solve.sh").is_file()
    assert (task_dir / "solution" / "solution.patch").is_file()
    assert (task_dir / "tests" / "test.sh").is_file()
    assert (task_dir / "tests" / "test_feature_delimited_list_type.py").is_file()

    # Check LF line endings and valid syntax in shell scripts
    solve_bytes = (task_dir / "solution" / "solve.sh").read_bytes()
    test_bytes = (task_dir / "tests" / "test.sh").read_bytes()
    assert b"\r\n" not in solve_bytes
    assert b"\r\n" not in test_bytes
    test_sh_text = test_bytes.decode("utf-8")
    assert "{{" not in test_sh_text
    assert "}}" not in test_sh_text
    py_body = test_sh_text.split("__HARBOR_VERIFY_PY__'\n", 1)[1].rsplit("\n__HARBOR_VERIFY_PY__", 1)[0]
    compile(py_body, "test_sh_embedded.py", "exec")

    # Check Dockerfile never copies solution/ or tests/
    dockerfile_text = (task_dir / "environment" / "Dockerfile").read_text(encoding="utf-8")
    assert base_sha in dockerfile_text
    assert "solution" not in dockerfile_text.lower()

    # Check task.toml metadata contract
    parsed_toml = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8"))
    assert parsed_toml["version"] == "1.0"
    assert parsed_toml["metadata"]["base_commit"] == base_sha
    assert parsed_toml["environment"]["allow_internet"] is False

    # Check fail_to_pass / pass_to_pass JSON files
    f2p = json.loads((task_dir / "tests" / "fail_to_pass.json").read_text(encoding="utf-8"))
    p2p = json.loads((task_dir / "tests" / "pass_to_pass.json").read_text(encoding="utf-8"))
    assert len(f2p) == 2
    assert len(p2p) == 3
