"""Pydantic data models for the Harbor v0.25.x Coding Task Factory."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class VariationAxis(BaseModel):
    """Defines one orthogonal feature generation axis."""

    axis_id: int = Field(..., ge=1, le=5)
    slug: str = Field(..., pattern=r"^[a-z0-9-]+$")
    name: str
    target_modules: list[str]
    focus: str
    non_overlap_rule: str
    example_directions: list[str]


class RepoSnapshot(BaseModel):
    """Verified repository checkout at an exact 40-char commit SHA."""

    repo_url: str
    tag: str
    base_commit: str = Field(..., pattern=r"^[0-9a-f]{40}$")
    license_name: str = "BSD-3-Clause"
    local_path: Path
    baseline_tests_passed: bool
    baseline_test_count: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ModuleSummary(BaseModel):
    """AST summary of a single Python source module."""

    rel_path: str
    line_count: int
    classes: list[str] = Field(default_factory=list)
    functions: list[str] = Field(default_factory=list)
    public_symbols: list[str] = Field(default_factory=list)
    docstring_excerpt: str = ""


class CodebaseContext(BaseModel):
    """Compact codebase representation injected into LLM prompts and guardrails."""

    repo_url: str
    tag: str
    base_commit: str = Field(..., pattern=r"^[0-9a-f]{40}$")
    license_name: str
    modules: list[ModuleSummary]
    all_public_symbols: list[str]
    existing_param_types: list[str]
    existing_test_node_ids: list[str]
    file_snippets: dict[str, str] = Field(default_factory=dict)


class FeatureProposal(BaseModel):
    """LLM-proposed new feature bound to one variation axis."""

    axis_id: int = Field(..., ge=1, le=5)
    axis_slug: str
    slug: str = Field(..., pattern=r"^[a-z0-9][a-z0-9-]{2,48}$")
    title: str = Field(..., min_length=8, max_length=120)
    problem_statement: str = Field(..., min_length=30)
    public_api_additions: list[str] = Field(..., min_length=1)
    target_files: list[str] = Field(..., min_length=1)
    edge_cases: list[str] = Field(..., min_length=2)
    why_orthogonal: str
    why_not_bugfix: str


class FilePatchOp(BaseModel):
    """Deterministic file edit operation applied inside a clean git worktree."""

    path: str = Field(..., description="POSIX relative path inside repository, e.g. src/click/core.py")
    mode: Literal["replace_block", "new_file"]
    search_block: str | None = Field(
        default=None,
        description="Exact verbatim substring in target file when mode=='replace_block'",
    )
    content: str = Field(..., description="Replacement text or full new file contents")

    @field_validator("path")
    @classmethod
    def _validate_rel_path(cls, value: str) -> str:
        normalized = value.replace("\\", "/").lstrip("/")
        if ".." in normalized.split("/"):
            raise ValueError(f"Path traversal forbidden: {value}")
        return normalized


class SynthesizedFeature(BaseModel):
    """Complete synthesized feature artifact prior to Harbor packaging."""

    proposal: FeatureProposal
    instruction_md: str = Field(..., min_length=80)
    file_ops: list[FilePatchOp] = Field(..., min_length=1)
    test_filename: str = Field(..., pattern=r"^tests/test_feature_[a-z0-9_]+\.py$")
    test_file_content: str = Field(..., min_length=80)
    fail_to_pass: list[str] = Field(..., min_length=2)
    pass_to_pass: list[str] = Field(..., min_length=3)
    difficulty: Literal["medium", "hard"] = "medium"
    tags: list[str] = Field(default_factory=list)
    solution_patch: str = ""


class PackagedTask(BaseModel):
    """Emitted Harbor v0.25.x task folder metadata."""

    task_id: str
    task_dir: Path
    axis_id: int
    axis_slug: str
    base_commit: str = Field(..., pattern=r"^[0-9a-f]{40}$")
    fail_to_pass_count: int
    pass_to_pass_count: int


class HarborTrialResult(BaseModel):
    """Parsed execution outcome for nop, oracle, or mutation run."""

    mode: Literal["nop", "oracle", "mutation"]
    exit_code: int
    reward: float | None = None
    passed: bool = False
    output_dir: Path
    reward_txt_path: Path | None = None
    result_json_path: Path | None = None
    verifier_summary: dict = Field(default_factory=dict)
    duration_sec: float = 0.0
    error: str | None = None


class TaskValidationReport(BaseModel):
    """Full validation evidence for one packaged Harbor task."""

    task_id: str
    task_dir: Path
    nop: HarborTrialResult
    oracle: HarborTrialResult
    mutation: HarborTrialResult | None = None
    overall_pass: bool
    notes: list[str] = Field(default_factory=list)
