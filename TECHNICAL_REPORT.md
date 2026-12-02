# Technical Report — Harbor v0.25.x Coding Task Factory (`pallets/click`)

## 1. Executive Summary & Track Selection
We selected **Track 1: Coding Task Factory** targeting **`https://github.com/pallets/click`** (release tag **`8.3.1`**, verified 40-character `base_commit`: **`1d038f270701498433cb432f54db89f95f07a845`**, BSD-3-Clause). Compared against Track 2 (Visual Task Factory) and the alternative Track 1 repositories (`colinhacks/zod` in TypeScript/`pnpm` and `open-source-parsers/jsoncpp` in C++/CMake), `pallets/click` provides:
- Deterministic Python AST introspection (`ast.parse`) for symbol extraction and upstream collision detection.
- Lightweight `python:3.11-slim` Docker builds with fast `pip install -e .` and sub-second `pytest` test loops—ideal for running multiple `nop`, `oracle`, and mutation validation passes on Windows 11 + Docker Desktop.
- Clean architectural boundaries (`core.py`, `types.py`, `formatting.py`, `testing.py`, `decorators.py`) that map naturally onto 5 orthogonal variation axes.

## 2. System Architecture
```text
+-------------------------------------------------------------------------+
|                   1. REPOSITORY INGESTION & PINNING                     |
|  repo_manager.py: git clone -> checkout 8.3.1 -> verify 40-char SHA     |
|  (1d038f270701498433cb432f54db89f95f07a845) -> detect LICENSE           |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|                   2. AST ANALYZER & TEST INVENTORY                      |
|  analyzer.py: ast.parse(src/click/*.py) -> public symbols & ParamTypes  |
|  -> ast.parse(tests/test_*.py) -> deterministic pass_to_pass node IDs   |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|                3. FIVE ORTHOGONAL VARIATION AXES (axes.py)             |
|  Axis 1: param-lifecycle  — Parameter Constraints & Lifecycle           |
|  Axis 2: param-types      — Composable & Structured ParamTypes          |
|  Axis 3: group-routing    — Group Command Dispatch & Aliases            |
|  Axis 4: formatting-output— Help Formatting & Diagnostics               |
|  Axis 5: context-testing  — Context Lifecycle & CliRunner Ergonomics    |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|            4. GEMINI SYNTHESIS + SELF-REPAIR LOOP (llm_client.py)       |
|  - Proposal & synthesis default: gemini-3.8-flash                       |
|  - Auto fallback on 429/404: gemini-3.8-flash -> 3.5-flash -> 2.5-flash |
|  - Backoff (2.0s -> 5.0s) on RPM limits + 2 guardrail repair retries    |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|         5. PRE-PACKAGING GUARDRAILS & WORKTREE DIFF (patch_guard.py)    |
|  - Reject bug-fix framing & upstream symbol collisions                  |
|  - Reject instruction.md leakage & network imports in tests             |
|  - Apply file_ops in isolated scratch copy -> canonical `git diff`      |
|  - Verify `git apply --check` on second clean checkout                  |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|              6. HARBOR v0.25.x PACKAGER (packager.py)                   |
|  Emits: instruction.md, task.toml, environment/Dockerfile,              |
|  solution/solve.sh, solution/solution.patch, tests/{test.sh, *.py,      |
|  fail_to_pass.json, pass_to_pass.json} with forced Unix LF line endings |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|        7. VALIDATION & MUTATION MATRIX (validator.py / validate_tasks)  |
|  - harbor run -a nop    -> asserts reward == 0.0 (p2p pass, f2p fail)   |
|  - harbor run -a oracle -> asserts reward == 1.0 (all tests pass)       |
|  - Docker broken-patch mutation -> asserts reward == 0.0                |
|  - Outputs: output/validation_report.md + validation_report.json        |
+-------------------------------------------------------------------------+
```

## 3. Orthogonal Variation Axes & Task Status
| Axis ID | Axis Slug | Target Modules | Non-Overlap Scope | Generated Task Status |
| :---: | :--- | :--- | :--- | :--- |
| `1` | `param-lifecycle` | `src/click/core.py`, `src/click/exceptions.py` | Option/Argument validation & constraints only | *Pending `task-factory run-all`* |
| `2` | `param-types` | `src/click/types.py`, `src/click/__init__.py` | New `ParamType` class exported from `click` | *Pending `task-factory run-all`* |
| `3` | `group-routing` | `src/click/core.py`, `src/click/decorators.py` | `Group.resolve_command` routing & aliases | *Pending `task-factory run-all`* |
| `4` | `formatting-output` | `src/click/formatting.py`, `src/click/termui.py` | `HelpFormatter` / diagnostics rendering | *Pending `task-factory run-all`* |
| `5` | `context-testing` | `src/click/core.py`, `src/click/testing.py` | `Context` lifecycle hooks / `CliRunner` metrics | *Pending `task-factory run-all`* |

> **Validation Status Note:** As of `2026-12-01`, `output/_work/upstream_repo` is verified at `pallets/click` tag `8.3.1` (`1d038f270701498433cb432f54db89f95f07a845`), and the offline factory unit test suite passes (`12 passed` via `pytest tests/`). Live task generation and Harbor Docker validation (`output/tasks/` and `output/validation_report.md`) have not yet been executed after the Gemini Free Tier fallback update; run `task-factory run-all --repo https://github.com/pallets/click --tag 8.3.1 --out-dir output` with Docker Desktop running to populate the 5 tasks and validation metrics.

## 4. Key Failure Modes Caught by `patch_guard.py` & Pipeline Hardening
1. **Bug-Fix Framing & Upstream Symbol Collisions:** `validate_proposal_guardrails` rejects proposals matching `FORBIDDEN_BUGFIX_RE` (`fix bug`, `regression`, `crash`, `typo`) and blocks any new top-level API symbol already present in `analyzer.py`'s `all_public_symbols` inventory.
2. **Instruction Leakage & Hidden Test Exposure:** `validate_proposal_guardrails` forbids `solution/`, `solve.sh`, `solution.patch`, `fail_to_pass`, `pass_to_pass`, `test_feature_`, `/tests/`, and `/logs/verifier` inside `instruction.md`. `environment/Dockerfile` strips `origin` and git tags and never copies `solution/` or `tests/`.
3. **Network-Dependent Verifier Tests:** `patch_guard.py` AST-scans `test_file_content` to block `requests`, `httpx`, `urllib`, `urllib3`, `aiohttp`, `socket`, and `http`, matching `task.toml` `allow_internet = false`.
4. **Invalid `fail_to_pass` Node IDs & Syntax Errors:** `patch_guard.py` parses both patched `src/click/*.py` files and `tests/test_feature_*.py` with `ast.parse`, and verifies every `fail_to_pass` node ID matches a top-level non-parametrized `def test_*` function.
5. **Corrupt LLM Unified Diffs & Windows Line-Ending Breaks:** `llm_client.py` emits structured verbatim `FilePatchOp` edits rather than raw line-numbered diffs; `patch_guard.py` materializes canonical `git diff --binary HEAD` in a `shutil.copytree` scratch checkout (avoiding Windows MSYS2 `git clone --no-hardlinks` IPC errors) and validates `git apply --check`. `packager.py` enforces Unix `\n` (`LF`) endings on `solve.sh` and `test.sh`, and `test.sh` uses an `EXIT` trap so `/logs/verifier/reward.txt` never yields `null`.
6. **Gemini Free Tier `429` / `404` & Key Precedence:** `llm_client.py` defaults to `gemini-3.8-flash`, automatically falls back through `["gemini-3.8-flash", "gemini-3.5-flash", "gemini-2.5-flash"]` on `429 (limit: 0)` or `404`, backs off `2.0s -> 5.0s` on transient `RPM` errors, and passes `GEMINI_API_KEY` before `GOOGLE_API_KEY` directly to `genai.Client`.

## 5. Model & Tool Declarations
- **Proposal & Synthesis Model:** `gemini-3.8-flash` (with automatic `429`/`404` fallback to `gemini-3.5-flash` and `gemini-2.5-flash`) via `google-genai>=1.0.0` structured JSON output (`response_schema`).
- **Evaluation Harness:** `harbor==0.25.0` (`harbor>=0.25.0,<0.26.0`) with Docker `29.9.3` (`python:3.11-slim` task container image).
- **Host Runtime & Tooling:** Python `3.12.16` (`uv 0.13.10`), Git `2.56.1.windows.1`, `pydantic>=2.7.0`, `tomli-w>=1.0.0`, `python-dotenv>=1.0.1`, `rich>=13.7.0`, `pytest>=8.0.0`.
