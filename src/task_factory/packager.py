"""Harbor v0.25.x task folder emitter."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import tomli_w

from task_factory.models import PackagedTask, SynthesizedFeature

DOCKERFILE_TEMPLATE = """FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \\
    PYTHONUNBUFFERED=1 \\
    PIP_NO_CACHE_DIR=1

RUN apt-get update && \\
    apt-get install -y --no-install-recommends git ca-certificates && \\
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Clone exact upstream commit and scrub remote/future refs so the agent cannot inspect upstream history
RUN git clone --filter=blob:none {repo_url} /app && \\
    git checkout --detach {base_commit} && \\
    git remote remove origin && \\
    git tag -l | xargs -r git tag -d && \\
    git gc --prune=now --quiet && \\
    pip install --no-cache-dir -e . pytest
"""

SOLVE_SH_TEMPLATE = """#!/usr/bin/env bash
set -euo pipefail

cd /app

cat <<'__HARBOR_SOLUTION_PATCH__' > /tmp/solution.patch
{solution_patch}
__HARBOR_SOLUTION_PATCH__

git apply --whitespace=nowarn /tmp/solution.patch
rm -f /tmp/solution.patch
"""

TEST_SH_TEMPLATE = """#!/usr/bin/env bash
set -u

mkdir -p /logs/verifier
echo "0.0" > /logs/verifier/reward.txt

finalize_zero() {
    if [ ! -s /logs/verifier/reward.txt ]; then
        echo "0.0" > /logs/verifier/reward.txt
    fi
}
trap finalize_zero EXIT

cd /app

# Copy hidden tests into workspace only during verification
cp -f /tests/test_feature_*.py /app/tests/

python3 - <<'__HARBOR_VERIFY_PY__'
import json
import pathlib
import subprocess
import sys

summary = {
    "pass_to_pass": {"total": 0, "exit_code": None, "stdout": ""},
    "fail_to_pass": {"total": 0, "exit_code": None, "stdout": ""},
    "reward": 0.0,
}

p2p_nodes = json.loads(pathlib.Path("/tests/pass_to_pass.json").read_text(encoding="utf-8"))
f2p_nodes = json.loads(pathlib.Path("/tests/fail_to_pass.json").read_text(encoding="utf-8"))

summary["pass_to_pass"]["total"] = len(p2p_nodes)
summary["fail_to_pass"]["total"] = len(f2p_nodes)

def run_pytest(nodes: list[str]) -> tuple[int, str]:
    if not nodes:
        return 1, "No test node IDs configured."
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *nodes],
        cwd="/app",
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, (proc.stdout + "\\n" + proc.stderr)[-4000:]

p2p_rc, p2p_out = run_pytest(p2p_nodes)
f2p_rc, f2p_out = run_pytest(f2p_nodes)

summary["pass_to_pass"]["exit_code"] = p2p_rc
summary["pass_to_pass"]["stdout"] = p2p_out
summary["fail_to_pass"]["exit_code"] = f2p_rc
summary["fail_to_pass"]["stdout"] = f2p_out

reward = 1.0 if (p2p_rc == 0 and f2p_rc == 0) else 0.0
summary["reward"] = reward

pathlib.Path("/logs/verifier/reward.txt").write_text(f"{reward:.1f}\\n", encoding="utf-8")
pathlib.Path("/logs/verifier/verifier_summary.json").write_text(
    json.dumps(summary, indent=2), encoding="utf-8"
)
print(json.dumps({"reward": reward, "p2p_rc": p2p_rc, "f2p_rc": f2p_rc}))
sys.exit(0)
__HARBOR_VERIFY_PY__
"""


def package_harbor_task(
    feature: SynthesizedFeature,
    repo_url: str,
    base_commit: str,
    license_name: str,
    output_tasks_dir: Path,
) -> PackagedTask:
    """Emit a complete Harbor v0.25.x task folder on disk."""
    proposal = feature.proposal
    task_id = f"click-axis{proposal.axis_id}-{proposal.slug}"
    task_dir = output_tasks_dir / task_id
    if task_dir.exists():
        shutil.rmtree(task_dir)

    env_dir = task_dir / "environment"
    sol_dir = task_dir / "solution"
    tests_dir = task_dir / "tests"
    env_dir.mkdir(parents=True, exist_ok=True)
    sol_dir.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)

    # 1. instruction.md (only file visible to evaluated agent)
    _write_lf(task_dir / "instruction.md", feature.instruction_md.strip() + "\n")

    # 2. task.toml
    toml_payload = {
        "version": "1.0",
        "metadata": {
            "task_id": task_id,
            "author_name": "Innodata Track 1 Coding Task Factory",
            "difficulty": feature.difficulty,
            "category": "feature-engineering",
            "repo_url": repo_url,
            "base_commit": base_commit,
            "license": license_name,
            "variation_axis_id": proposal.axis_id,
            "variation_axis": proposal.axis_slug,
            "tags": feature.tags or ["python", "click", proposal.axis_slug],
        },
        "verifier": {
            "timeout_sec": 300.0,
        },
        "agent": {
            "timeout_sec": 900.0,
        },
        "environment": {
            "build_timeout_sec": 600.0,
            "cpus": 2,
            "memory_mb": 4096,
            "storage_mb": 10240,
            "allow_internet": False,
        },
    }
    _write_lf(task_dir / "task.toml", tomli_w.dumps(toml_payload))

    # 3. environment/Dockerfile
    dockerfile_content = DOCKERFILE_TEMPLATE.format(
        repo_url=repo_url,
        base_commit=base_commit,
    )
    _write_lf(env_dir / "Dockerfile", dockerfile_content)

    # 4. solution/solve.sh & solution/solution.patch
    patch_body = feature.solution_patch.rstrip("\n")
    solve_sh_content = SOLVE_SH_TEMPLATE.format(solution_patch=patch_body)
    _write_lf(sol_dir / "solve.sh", solve_sh_content)
    _write_lf(sol_dir / "solution.patch", patch_body + "\n")

    # 5. tests/*
    test_basename = Path(feature.test_filename).name
    _write_lf(tests_dir / test_basename, feature.test_file_content.rstrip("\n") + "\n")
    _write_lf(tests_dir / "fail_to_pass.json", json.dumps(feature.fail_to_pass, indent=2) + "\n")
    _write_lf(tests_dir / "pass_to_pass.json", json.dumps(feature.pass_to_pass, indent=2) + "\n")
    _write_lf(tests_dir / "test.sh", TEST_SH_TEMPLATE)

    return PackagedTask(
        task_id=task_id,
        task_dir=task_dir,
        axis_id=proposal.axis_id,
        axis_slug=proposal.axis_slug,
        base_commit=base_commit,
        fail_to_pass_count=len(feature.fail_to_pass),
        pass_to_pass_count=len(feature.pass_to_pass),
    )


def _write_lf(path: Path, text: str) -> None:
    """Always emit Unix LF line endings so bash/Dockerfile scripts never break on Windows."""
    path.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")
