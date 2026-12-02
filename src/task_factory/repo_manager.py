"""Git repository cloning, 40-char commit verification, and baseline pytest checks."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from task_factory.models import RepoSnapshot

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")


class RepoManagerError(RuntimeError):
    """Raised when repository cloning, commit pinning, or baseline verification fails."""


def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RepoManagerError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout[-2000:]}\nSTDERR:\n{proc.stderr[-2000:]}"
        )
    return proc


def clone_and_verify(
    repo_url: str,
    tag: str,
    workspace_dir: Path,
    run_baseline_tests: bool = False,
    force_refresh: bool = False,
) -> RepoSnapshot:
    """Clone `repo_url` cleanly, check out `tag`, and verify its 40-char base commit SHA."""
    workspace_dir.mkdir(parents=True, exist_ok=True)
    repo_dir = workspace_dir / "upstream_repo"

    if force_refresh and repo_dir.exists():
        shutil.rmtree(repo_dir)

    if not repo_dir.exists():
        _run(["git", "clone", "--filter=blob:none", "--tags", repo_url, str(repo_dir)], timeout=300)
    else:
        _run(["git", "fetch", "--tags", "--force", "origin"], cwd=repo_dir, timeout=180)
        _run(["git", "reset", "--hard", "HEAD"], cwd=repo_dir, timeout=60)
        _run(["git", "clean", "-fdx"], cwd=repo_dir, timeout=60)

    _run(["git", "checkout", "--detach", tag], cwd=repo_dir, timeout=60)
    sha_proc = _run(["git", "rev-parse", "--verify", f"{tag}^{{commit}}"], cwd=repo_dir, timeout=30)
    base_commit = sha_proc.stdout.strip().lower()

    if not SHA40_RE.match(base_commit):
        raise RepoManagerError(f"Resolved commit for tag '{tag}' is not a 40-char SHA: {base_commit!r}")

    license_name = detect_license(repo_dir)
    baseline_passed = False
    baseline_count = 0

    if run_baseline_tests:
        baseline_passed, baseline_count = verify_upstream_baseline(repo_dir)

    return RepoSnapshot(
        repo_url=repo_url,
        tag=tag,
        base_commit=base_commit,
        license_name=license_name,
        local_path=repo_dir.resolve(),
        baseline_tests_passed=baseline_passed,
        baseline_test_count=baseline_count,
    )


def detect_license(repo_dir: Path) -> str:
    """Detect license identifier from LICENSE file."""
    for name in ("LICENSE.txt", "LICENSE.rst", "LICENSE.md", "LICENSE"):
        candidate = repo_dir / name
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8", errors="replace")
            if "BSD" in text and "Redistribution and use in source and binary forms" in text:
                return "BSD-3-Clause"
            if "MIT License" in text:
                return "MIT"
            if "Apache License" in text:
                return "Apache-2.0"
    return "BSD-3-Clause"


def verify_upstream_baseline(repo_dir: Path) -> tuple[bool, int]:
    """Run upstream pytest inside an isolated venv or current Python interpreter."""
    env_dir = repo_dir.parent / ".baseline_venv"
    if not env_dir.exists():
        _run([sys.executable, "-m", "venv", str(env_dir)], timeout=120)

    if sys.platform == "win32":
        py_bin = env_dir / "Scripts" / "python.exe"
    else:
        py_bin = env_dir / "bin" / "python"

    _run([str(py_bin), "-m", "pip", "install", "--quiet", "-e", str(repo_dir), "pytest"], timeout=240)
    proc = subprocess.run(
        [str(py_bin), "-m", "pytest", "-q"],
        cwd=str(repo_dir),
        text=True,
        capture_output=True,
        timeout=240,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RepoManagerError(
            f"Upstream baseline pytest failed at {repo_dir}:\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}"
        )

    match = re.search(r"(\d+)\s+passed", proc.stdout)
    passed_count = int(match.group(1)) if match else 0
    return True, passed_count


def _rmtree_safe(path: Path) -> None:
    """Remove a directory tree including read-only .git objects on Windows."""
    def _handle_remove_readonly(func: object, target: str, _exc: object) -> None:
        os.chmod(target, stat.S_IWRITE)
        if callable(func):
            func(target)

    if path.exists():
        shutil.rmtree(path, onexc=_handle_remove_readonly)


def create_scratch_worktree(repo_dir: Path, base_commit: str, target_dir: Path) -> Path:
    """Create a clean isolated copy at `base_commit` without touching `repo_dir`."""
    _rmtree_safe(target_dir)
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        repo_dir,
        target_dir,
        ignore=shutil.ignore_patterns(".baseline_venv", "__pycache__"),
    )
    _run(["git", "checkout", "--detach", base_commit], cwd=target_dir, timeout=60)
    _run(["git", "reset", "--hard", base_commit], cwd=target_dir, timeout=60)
    _run(["git", "clean", "-fdx"], cwd=target_dir, timeout=60)
    return target_dir
