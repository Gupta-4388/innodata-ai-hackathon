"""Pre-packaging static, leakage, AST, and git-apply guardrails."""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

from task_factory.models import CodebaseContext, FilePatchOp, SynthesizedFeature
from task_factory.repo_manager import create_scratch_worktree

FORBIDDEN_BUGFIX_RE = re.compile(
    r"\b(fix(es|ed|ing)?\s+(a\s+)?(bug|crash|regression|issue|typo)|bugfix|bug\s+fix)\b",
    re.IGNORECASE,
)

FORBIDDEN_INSTRUCTION_TERMS = (
    "solution/",
    "solve.sh",
    "solution.patch",
    "fail_to_pass",
    "pass_to_pass",
    "test_feature_",
    "/tests/",
    "/logs/verifier",
)

FORBIDDEN_TEST_NETWORK_IMPORTS = {
    "requests",
    "httpx",
    "urllib",
    "urllib3",
    "aiohttp",
    "socket",
    "http",
}


class GuardrailViolation(ValueError):
    """Raised when a synthesized feature violates quality, leakage, or patch rules."""


def validate_proposal_guardrails(feature: SynthesizedFeature, context: CodebaseContext) -> None:
    """Validate non-bugfix framing, non-leakage, file scope, and AST test invariants."""
    proposal = feature.proposal
    combined_desc = f"{proposal.title}\n{proposal.problem_statement}"
    if FORBIDDEN_BUGFIX_RE.search(combined_desc):
        raise GuardrailViolation(
            f"Proposal '{proposal.slug}' appears to frame a bug fix instead of a new feature."
        )

    existing_lower = {sym.lower() for sym in context.all_public_symbols}
    for addition in proposal.public_api_additions:
        clean_sym = addition.strip().split("(")[0].strip()
        if clean_sym.lower() in existing_lower and "." not in clean_sym:
            raise GuardrailViolation(
                f"Proposed top-level symbol '{clean_sym}' already exists upstream in Click."
            )

    instruction_lower = feature.instruction_md.lower()
    for forbidden in FORBIDDEN_INSTRUCTION_TERMS:
        if forbidden in instruction_lower:
            raise GuardrailViolation(
                f"instruction.md leaks forbidden reference '{forbidden}'."
            )

    for op in feature.file_ops:
        if not op.path.startswith("src/click/"):
            raise GuardrailViolation(
                f"Patch operation targets disallowed path '{op.path}'. Only 'src/click/*' is allowed."
            )
        if op.mode == "replace_block" and not op.search_block:
            raise GuardrailViolation(
                f"FilePatchOp for '{op.path}' uses mode='replace_block' without 'search_block'."
            )

    _validate_test_module(feature)


def _validate_test_module(feature: SynthesizedFeature) -> None:
    try:
        tree = ast.parse(feature.test_file_content, filename=feature.test_filename)
    except SyntaxError as exc:
        raise GuardrailViolation(f"Generated test file has SyntaxError: {exc}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_TEST_NETWORK_IMPORTS:
                    raise GuardrailViolation(
                        f"Network module import '{alias.name}' is forbidden in offline test suites."
                    )
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in FORBIDDEN_TEST_NETWORK_IMPORTS:
                raise GuardrailViolation(
                    f"Network module import '{node.module}' is forbidden in offline test suites."
                )

    defined_tests: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            defined_tests.add(f"{feature.test_filename}::{node.name}")

    missing = [nid for nid in feature.fail_to_pass if nid not in defined_tests]
    if missing:
        raise GuardrailViolation(
            f"fail_to_pass references missing/non-top-level test node IDs: {missing}. "
            f"Found top-level tests: {sorted(defined_tests)}"
        )


def materialize_and_verify_patch(
    file_ops: list[FilePatchOp],
    upstream_repo_dir: Path,
    base_commit: str,
    scratch_root: Path,
    slug: str,
) -> str:
    """Apply `file_ops` in a clean scratch worktree, syntax-check, and emit canonical `git diff`."""
    worktree = scratch_root / f"patch_check_{slug}"
    create_scratch_worktree(upstream_repo_dir, base_commit, worktree)

    try:
        for op in file_ops:
            target_file = worktree / op.path
            if op.mode == "new_file":
                if target_file.exists():
                    raise GuardrailViolation(f"Cannot create '{op.path}': file already exists upstream.")
                target_file.parent.mkdir(parents=True, exist_ok=True)
                target_file.write_text(op.content, encoding="utf-8", newline="\n")
            else:
                if not target_file.is_file():
                    raise GuardrailViolation(f"Target file '{op.path}' does not exist at base_commit.")
                original = target_file.read_text(encoding="utf-8")
                assert op.search_block is not None
                count = original.count(op.search_block)
                if count == 0:
                    raise GuardrailViolation(
                        f"search_block not found verbatim in '{op.path}'. Copy exact lines from source."
                    )
                if count > 1:
                    raise GuardrailViolation(
                        f"search_block matched {count} times in '{op.path}'; provide a unique block."
                    )
                updated = original.replace(op.search_block, op.content, 1)
                target_file.write_text(updated, encoding="utf-8", newline="\n")

            if target_file.suffix == ".py":
                try:
                    ast.parse(target_file.read_text(encoding="utf-8"), filename=op.path)
                except SyntaxError as exc:
                    raise GuardrailViolation(f"Patched file '{op.path}' has SyntaxError: {exc}") from exc

        subprocess.run(["git", "add", "-N", "."], cwd=str(worktree), check=True, capture_output=True)
        diff_proc = subprocess.run(
            ["git", "diff", "--binary", "HEAD"],
            cwd=str(worktree),
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        patch_text = diff_proc.stdout
        if not patch_text.strip():
            raise GuardrailViolation("Generated patch diff is empty.")

        # Verify clean `git apply --check` on a pristine second checkout
        verify_tree = scratch_root / f"apply_verify_{slug}"
        create_scratch_worktree(upstream_repo_dir, base_commit, verify_tree)
        try:
            patch_file = verify_tree / ".tmp_verify.patch"
            patch_file.write_text(patch_text, encoding="utf-8", newline="\n")
            apply_proc = subprocess.run(
                ["git", "apply", "--check", str(patch_file)],
                cwd=str(verify_tree),
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            if apply_proc.returncode != 0:
                raise GuardrailViolation(f"git apply --check failed: {apply_proc.stderr}")
        finally:
            shutil.rmtree(verify_tree, ignore_errors=True)

        return patch_text
    finally:
        shutil.rmtree(worktree, ignore_errors=True)
