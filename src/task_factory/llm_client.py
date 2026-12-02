"""Google Gemini structured generation client for proposals and feature synthesis."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Literal, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from task_factory.axes import get_axes
from task_factory.models import (
    CodebaseContext,
    FeatureProposal,
    FilePatchOp,
    SynthesizedFeature,
    VariationAxis,
)

T = TypeVar("T", bound=BaseModel)

logger = logging.getLogger(__name__)

DEFAULT_PROPOSAL_MODEL = "gemini-3.8-flash"
DEFAULT_SYNTH_MODEL = "gemini-3.8-flash"
FALLBACK_MODELS: tuple[str, ...] = (
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-2.5-flash",
)
BACKOFF_SCHEDULE_SEC: tuple[float, ...] = (2.0, 5.0)
_ZERO_LIMIT_RE = re.compile(r"limit\s*:\s*0\b", re.IGNORECASE)


class _ProposalBatch(BaseModel):
    proposals: list[FeatureProposal] = Field(..., min_length=5, max_length=5)


class _SynthesizedFeaturePayload(BaseModel):
    """Structured LLM output for a single feature (merged with deterministic metadata)."""

    instruction_md: str = Field(..., min_length=80)
    file_ops: list[FilePatchOp] = Field(..., min_length=1)
    test_filename: str = Field(..., pattern=r"^tests/test_feature_[a-z0-9_]+\.py$")
    test_file_content: str = Field(..., min_length=80)
    fail_to_pass: list[str] = Field(..., min_length=2)
    difficulty: Literal["medium", "hard"] = "medium"
    tags: list[str] = Field(default_factory=list)


class GeminiSynthesisError(RuntimeError):
    """Raised when Gemini fails to return valid structured output."""


class GeminiTaskClient:
    """Thin structured-output wrapper over `google-genai`."""

    def __init__(
        self,
        api_key: str | None = None,
        proposal_model: str | None = None,
        synth_model: str | None = None,
        max_retries: int = 3,
        fallback_models: tuple[str, ...] | list[str] | None = None,
    ) -> None:
        resolved_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not resolved_key:
            raise GeminiSynthesisError(
                "Neither GEMINI_API_KEY nor GOOGLE_API_KEY is set. "
                "Copy .env.example to .env or export GEMINI_API_KEY."
            )
        self.client = genai.Client(api_key=resolved_key)
        self.proposal_model = (
            proposal_model
            or os.getenv("TASK_FACTORY_PROPOSAL_MODEL")
            or DEFAULT_PROPOSAL_MODEL
        )
        self.synth_model = (
            synth_model
            or os.getenv("TASK_FACTORY_SYNTH_MODEL")
            or DEFAULT_SYNTH_MODEL
        )
        self.max_retries = max_retries
        self.fallback_models = tuple(fallback_models) if fallback_models is not None else FALLBACK_MODELS
        self.last_used_model: str | None = None

    def propose_five_features(self, context: CodebaseContext) -> list[FeatureProposal]:
        """Generate 5 orthogonal new-feature proposals bound to the 5 variation axes."""
        axes = get_axes()
        axes_text = "\n\n".join(
            f"Axis {a.axis_id} (`{a.slug}` — {a.name}):\n"
            f"- Target modules: {', '.join(a.target_modules)}\n"
            f"- Focus: {a.focus}\n"
            f"- Non-overlap rule: {a.non_overlap_rule}\n"
            f"- Example directions: {'; '.join(a.example_directions)}"
            for a in axes
        )

        modules_summary = "\n".join(
            f"- {m.rel_path} ({m.line_count} lines): classes={m.classes[:12]}, funcs={m.functions[:12]}"
            for m in context.modules
        )

        prompt = (
            "You are designing 5 benchmark coding tasks for the Harbor evaluation framework "
            f"targeting `{context.repo_url}` at pinned tag `{context.tag}` "
            f"(commit `{context.base_commit}`).\n\n"
            "STRICT RULES:\n"
            "1. Propose **brand-new, genuinely useful user-facing features** that do NOT exist "
            "upstream in Click at this commit. Bug fixes, regressions, refactors, or doc-only changes "
            "are strictly forbidden.\n"
            "2. Produce EXACTLY 5 proposals: one per variation axis (axis_id 1 through 5), using the "
            "exact `axis_id` and `axis_slug` defined below.\n"
            "3. Every proposal must be substantively distinct, self-contained, testable offline via "
            "`click.testing.CliRunner` and `pytest`, and must not collide with any existing symbol.\n"
            "4. Keep `slug` strictly lowercase kebab-case (`^[a-z0-9][a-z0-9-]{2,48}$`).\n\n"
            f"EXISTING PUBLIC PARAM TYPES:\n{', '.join(context.existing_param_types)}\n\n"
            f"EXISTING PUBLIC SYMBOLS (partial list — do not duplicate):\n"
            f"{', '.join(context.all_public_symbols[:180])}\n\n"
            f"MODULES:\n{modules_summary}\n\n"
            f"VARIATION AXES:\n{axes_text}\n"
        )

        batch = self._generate_structured(
            model=self.proposal_model,
            prompt=prompt,
            schema=_ProposalBatch,
            temperature=0.35,
        )
        proposals = sorted(batch.proposals, key=lambda p: p.axis_id)
        if [p.axis_id for p in proposals] != [1, 2, 3, 4, 5]:
            raise GeminiSynthesisError(
                f"Expected proposals for axes [1,2,3,4,5], got {[p.axis_id for p in proposals]}"
            )
        return proposals

    def synthesize_feature(
        self,
        proposal: FeatureProposal,
        axis: VariationAxis,
        context: CodebaseContext,
        repo_dir: Path,
        regression_tests: list[str],
        repair_feedback: str | None = None,
    ) -> SynthesizedFeature:
        """Synthesize instruction.md, exact file edits, and pytest suite for one proposal."""
        target_file_contents = _read_target_files(repo_dir, proposal.target_files)
        test_module_name = f"tests/test_feature_{proposal.slug.replace('-', '_')}.py"

        feedback_section = ""
        if repair_feedback:
            feedback_section = (
                "\n\nPREVIOUS ATTEMPT FAILED VERIFICATION. FIX THESE EXACT ERRORS:\n"
                f"{repair_feedback}\n"
            )

        prompt = (
            "You are implementing a complete, deterministic Harbor v0.25.x coding task for "
            f"`pallets/click` at commit `{context.base_commit}`.\n\n"
            f"FEATURE PROPOSAL (Axis {axis.axis_id}: {axis.name}):\n"
            f"{proposal.model_dump_json(indent=2)}\n\n"
            "REQUIREMENTS:\n"
            "1. `instruction_md`: Clear, self-contained specification of the new feature, exact API "
            "names, parameter signatures, edge cases, and expected CLI/exception behavior. "
            "CRITICAL: NEVER mention `solution/`, `solve.sh`, `tests/`, `fail_to_pass`, "
            "`pass_to_pass`, or any test filenames/node IDs inside `instruction_md`.\n"
            "2. `file_ops`: List of `FilePatchOp` objects ONLY touching files under `src/click/`. "
            "Prefer `mode='replace_block'` with an EXACT verbatim `search_block` copied from the "
            "target file text below, and `content` as the replacement block. Ensure clean Python "
            "typing compatible with Python 3.11+ and Click's existing style, and zero regression to "
            "existing Click tests.\n"
            f"3. `test_filename`: MUST be `{test_module_name}`.\n"
            "4. `test_file_content`: Standalone `pytest` module testing all normal paths, edge cases, "
            "and error cases of the new feature (using `click.testing.CliRunner` and direct API "
            "imports). Tests must run 100% offline with zero network calls and no sleeps.\n"
            "5. `fail_to_pass`: Exact pytest node IDs from `test_file_content`, e.g. "
            f"`{test_module_name}::test_...` (at least 3 distinct top-level non-parametrized `def test_*` functions).\n"
            f"6. `pass_to_pass`: Must be EXACTLY this list of verified upstream node IDs:\n"
            f"{json.dumps(regression_tests, indent=2)}\n"
            f"{feedback_section}\n"
            "TARGET SOURCE FILES (VERBATIM — copy `search_block` verbatim from here):\n"
            f"{target_file_contents}\n"
        )

        payload = self._generate_structured(
            model=self.synth_model,
            prompt=prompt,
            schema=_SynthesizedFeaturePayload,
            temperature=0.15,
        )
        return SynthesizedFeature(
            proposal=proposal,
            instruction_md=payload.instruction_md,
            file_ops=payload.file_ops,
            test_filename=payload.test_filename,
            test_file_content=payload.test_file_content,
            fail_to_pass=payload.fail_to_pass,
            pass_to_pass=list(regression_tests),
            difficulty=payload.difficulty,
            tags=payload.tags,
        )

    def _build_model_chain(self, primary_model: str) -> list[str]:
        chain: list[str] = []
        for candidate in (primary_model, *self.fallback_models):
            if candidate and candidate not in chain:
                chain.append(candidate)
        return chain

    def _generate_structured(
        self,
        model: str,
        prompt: str,
        schema: type[T],
        temperature: float,
    ) -> T:
        model_chain = self._build_model_chain(model)
        last_error: Exception | None = None

        for candidate_model in model_chain:
            for attempt in range(1, self.max_retries + 1):
                try:
                    response = self.client.models.generate_content(
                        model=candidate_model,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            temperature=temperature,
                            response_mime_type="application/json",
                            response_schema=schema,
                        ),
                    )
                    raw_text = response.text or ""
                    parsed = schema.model_validate_json(raw_text)
                    self.last_used_model = candidate_model
                    logger.info("Gemini structured call succeeded with model '%s'.", candidate_model)
                    return parsed
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    if _should_fallback_immediately(exc):
                        logger.warning(
                            "Gemini model '%s' unavailable/quota-exhausted (%s); falling back to next model.",
                            candidate_model,
                            exc,
                        )
                        break
                    if attempt < self.max_retries:
                        delay = BACKOFF_SCHEDULE_SEC[min(attempt - 1, len(BACKOFF_SCHEDULE_SEC) - 1)]
                        logger.warning(
                            "Gemini model '%s' attempt %d/%d failed (%s); backing off %.1fs.",
                            candidate_model,
                            attempt,
                            self.max_retries,
                            exc,
                            delay,
                        )
                        time.sleep(delay)
                    else:
                        logger.warning(
                            "Gemini model '%s' exhausted %d attempts (%s); falling back to next model.",
                            candidate_model,
                            self.max_retries,
                            exc,
                        )

        raise GeminiSynthesisError(
            f"Gemini structured call failed across models {model_chain}: {last_error}"
        )


def _should_fallback_immediately(exc: Exception) -> bool:
    """Return True when retrying the same model is futile (404 or 429 limit: 0)."""
    msg = str(exc)
    upper = msg.upper()
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)

    is_404 = code == 404 or "404" in msg or "NOT_FOUND" in upper
    if is_404:
        return True

    is_429 = code == 429 or "429" in msg or "RESOURCE_EXHAUSTED" in upper
    if is_429 and _ZERO_LIMIT_RE.search(msg):
        return True

    return False


def _read_target_files(repo_dir: Path, target_files: list[str], max_total_chars: int = 90_000) -> str:
    sections: list[str] = []
    remaining = max_total_chars

    for rel_path in target_files:
        norm = rel_path.replace("\\", "/").lstrip("/")
        full_path = repo_dir / norm
        if not full_path.is_file():
            continue
        text = full_path.read_text(encoding="utf-8", errors="replace")
        if len(text) > remaining:
            text = text[:remaining] + "\n# ... [truncated due to context budget] ..."
        sections.append(f"=== FILE: {norm} ===\n{text}\n=== END FILE: {norm} ===")
        remaining -= len(text)
        if remaining <= 2000:
            break

    return "\n\n".join(sections)
