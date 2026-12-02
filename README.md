# Harbor Coding Task Factory (`pallets/click`)

Automated **Track 1: Coding Task Factory** pipeline for the **Innodata AI Hackathon**. Given `https://github.com/pallets/click` and a release tag, the factory verifies a 40-character `base_commit`, analyzes the Python AST & test suite, synthesizes **5 substantively distinct new-feature tasks** across 5 orthogonal variation axes using Gemini (`google-genai`), packages each task to the **Harbor v0.25.x** contract, and runs the compulsory `nop` (`0.0`), `oracle` (`1.0`), and broken-patch mutation validation matrix.

## Prerequisites
- **OS:** Windows 11 (or Linux/macOS) with **Docker Desktop** running
- **Git:** `git >= 2.30`
- **Python:** `3.12` (3.11+ supported) via [`uv`](https://docs.astral.sh/uv/) (recommended) or `pip`
- **API Key:** Google Gemini API key (`GEMINI_API_KEY`)

## Reproducible Setup (Python 3.12)
```powershell
# 1. Create a Python 3.12 virtual environment and install dependencies (including harbor==0.25.*)
uv venv --python 3.12
.\.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"

# 2. Configure your Gemini API key from .env.example
Copy-Item .env.example .env
# Edit .env and set GEMINI_API_KEY=<your_key>
# Optional overrides already set to Free-Tier-safe defaults:
# TASK_FACTORY_PROPOSAL_MODEL=gemini-3.8-flash
# TASK_FACTORY_SYNTH_MODEL=gemini-3.8-flash
```

## Single-Command End-to-End Execution
```powershell
task-factory run-all --repo https://github.com/pallets/click --tag 8.3.1 --out-dir output
```

This single command performs:
1. **Clone & Verify:** Clones `pallets/click`, checks out tag `8.3.1`, resolves the exact 40-char `base_commit` SHA, and verifies upstream `pytest` passes.
2. **AST Analysis:** Extracts public classes, functions, CLI parameter types, and regression test node IDs (`pass_to_pass` pool).
3. **5-Axis Feature Synthesis:** Calls Gemini (`gemini-3.8-flash` by default, with automatic fallback to `gemini-3.5-flash` and `gemini-2.5-flash` on `429`/`404` and automatic self-repair retries) across 5 orthogonal axes.
4. **Guardrail Checks & Harbor v0.25.x Packaging:** Verifies patch cleanliness, AST validity, zero solution leakage, offline execution, and emits 5 complete task packages in `output/tasks/`.
5. **Validation Matrix:** Runs `harbor run -a nop`, `harbor run -a oracle`, and broken-patch mutation tests on every task, producing `output/validation_report.md` and `output/validation_report.json`.

## Individual Commands
```powershell
# Generate tasks only
task-factory generate --repo https://github.com/pallets/click --tag 8.3.1 --out-dir output

# Validate existing tasks via Harbor CLI + mutation testing
python scripts/validate_tasks.py --tasks-dir output/tasks --out-dir output/validation

# Run factory unit tests (offline, no Docker or API key required)
pytest tests/
```

## Generated Harbor v0.25.x Package Structure
Each generated task folder (`output/tasks/click-axis<1-5>-<slug>/`) contains:
```text
click-axis<1-5>-<slug>/
├── instruction.md              # Pure feature spec (only file visible to evaluated agent)
├── task.toml                   # Harbor v0.25 metadata, 40-char base_commit, offline limits
├── environment/
│   └── Dockerfile              # Reproducible Python 3.11 image pinned to base_commit
├── solution/
│   ├── solve.sh                # Oracle patch applier (hidden from agent container)
│   └── solution.patch          # Canonical unified diff
└── tests/
    ├── test.sh                 # Deterministic verifier writing 1.0 or 0.0 to /logs/verifier/reward.txt
    ├── test_feature_<slug>.py  # New feature pytest suite
    ├── fail_to_pass.json       # Feature test node IDs (must fail on nop, pass on oracle)
    └── pass_to_pass.json       # Regression test node IDs from upstream suite
```

## Documentation
- [AGENTS.md](AGENTS.md) — Agent rules, guardrails, and repo map
- [RESEARCH_LOG.md](RESEARCH_LOG.md) — Track comparison, primary sources, and falsification spikes
- [TECHNICAL_REPORT.md](TECHNICAL_REPORT.md) — Architecture, design decisions, variation axes, and model disclosures
- [DEMO_SCRIPT.md](DEMO_SCRIPT.md) — 2-minute demo walkthrough and judge Q&A
