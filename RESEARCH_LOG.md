# Research Log — Innodata AI Hackathon (Track 1 vs Track 2)

- **Finalist Presentation Date:** 2026-12-20
- **Selected Track:** Track 1 — Coding Task Factory (`https://github.com/pallets/click`)
- **Judging Criteria:** Implementation & Repeatability, Validity & Validation Evidence, Task Quality & Novelty

## 1. Candidate Triage (Hamming Test + Schulman Outcome)

| Candidate | Real-World Bottleneck? | Desired End Outcome (Demo) | Rubric Fit | Riskiest Unknown | Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Track 1: `pallets/click`** | High — Coding-agent evals saturate quickly on stale GitHub PRs; fresh, non-bugfix Harbor tasks with zero leakage are scarce. | 1 command generates 5 distinct Click feature tasks + passes `nop=0.0`, `oracle=1.0`, and mutation checks in Harbor `v0.25.*`. | Highest — Pure Python AST + `pytest` maximizes repeatability, speed, and validation coverage. | LLM-synthesized git diffs failing `git apply` or breaking existing Click tests. | **PICK (#1)** |
| Track 1: `colinhacks/zod` | High — TypeScript schema library. | 5 Harbor tasks built with `pnpm` + `vitest`. | Medium — `pnpm install && pnpm build` + Node image overhead slows Docker iteration on Windows. | `pnpm` lockfile/offline cache issues inside isolated Docker builds. | Reject (Backup) |
| Track 1: `open-source-parsers/jsoncpp` | High — C++ parser. | 5 Harbor tasks built with CMake + `ctest`. | Lower — Long C++ compile cycles, brittle patch generation in C++, slow mutation loops. | CMake compilation failures and subtle UB in generated C++ patches. | Reject |
| Track 2: Visual Task Factory | High — VLM spatial/chart reasoning benchmarks leak into training corpora. | Programmatic SVG/PNG generator + multi-VLM eval matrix. | Strong, but grading rubric rewards deterministic Dockerized `nop`/`oracle` evidence; Track 2 requires evaluating multiple external VLM APIs and calibrating perceptual difficulty. | Subjectivity in question ambiguity or VLM API quota bottlenecks. | Reject |

## 2. Primary Sources & Constraints Checked
- **Harbor Framework (`harbor==0.25.*`):**
  - Required directory layout: `instruction.md`, `task.toml`, `environment/Dockerfile`, `solution/solve.sh`, `tests/test.sh`, `tests/fail_to_pass.json`, `tests/pass_to_pass.json`.
  - Verifier contract: Harbor mounts/copies `tests/` after agent execution, runs `tests/test.sh`, and reads `/logs/verifier/reward.txt` (`0.0` or `1.0`). Missing `reward.txt` or unhandled exit before writing `reward.txt` produces `null` reward.
  - Validation CLI:
    - `harbor run -p <task_dir> -a nop -k 1 -o <out_dir> --no-delete -y` -> `0.0`
    - `harbor run -p <task_dir> -a oracle -k 1 -o <out_dir> --no-delete -y` -> `1.0`
- **`pallets/click` (`8.1.8` / `8.2.1` / `8.3.1`):**
  - Pure Python, lightweight dependencies, fast `pip install -e .` and `pytest` execution (~seconds), clean AST structure (`src/click/*.py`), BSD-3-Clause license.
- **Local Machine Baseline Observed (2026-12-01):**
  - Windows 11, `uv 0.13.10`, `git 2.56.1`, `Docker CLI 29.9.3` (Docker Desktop daemon must be running outside sandbox before executing `harbor run`).

## 3. Adversarial Critique (Checker Mode)
- **Fatal Flaw 1 — Brittle LLM Unified Diffs:** Raw unified diffs from LLMs frequently fail `git apply` due to wrong line numbers or hunk counts.
  - *Mitigation:* Synthesize structured file edits or full-file replacements / patches verified in a temporary worktree with `git diff` regeneration (`git diff > solution.patch`) + retry loop feeding exact `git apply` / `pytest` errors back to Gemini.
- **Fatal Flaw 2 — Overlapping or Bug-Fix Tasks:** Without structural constraints, an LLM generates 5 variations of "add another CLI flag" or fixes an existing bug.
  - *Mitigation:* Hardcode 5 orthogonal variation axes covering separate Click subsystems + AST symbol collision check against upstream `src/click/` + keyword blocklist for bug-fix framing.
- **Fatal Flaw 3 — Harbor `null` Reward on Error:** If `pytest` crashes on syntax error and `set -e` aborts `test.sh` before writing `/logs/verifier/reward.txt`, Harbor logs `null`.
  - *Mitigation:* Wrap `test.sh` with `trap` / explicit fallback so `/logs/verifier/reward.txt` is always initialized to `0.0` and only overwritten with `1.0` after explicit `fail_to_pass` + `pass_to_pass` verification.

## 4. Pre-Registered Falsification Spikes (To Execute Live With Docker Desktop + GEMINI_API_KEY)
- **Spike 1:** Verify `pallets/click` clone at tag `8.3.1` resolves a valid 40-char SHA and passes upstream `pytest` inside `python:3.11-slim` in `< 30s`.
- **Spike 2:** Generate 1 Harbor task on Axis 1 (Parameter/Option Behavior), verify `git apply --check`, run `harbor run -a nop` (expect `0.0`) and `harbor run -a oracle` (expect `1.0`), and run a broken-patch mutation (expect `0.0`).
- **Spike 3:** Scale to all 5 axes and record token usage, retry counts, and `validation_report.md`.
