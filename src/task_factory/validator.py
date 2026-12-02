"""Harbor v0.25.x nop/oracle runner and broken-patch mutation validator."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from task_factory.models import HarborTrialResult, TaskValidationReport


def validate_task_directory(
    task_dir: Path,
    out_dir: Path,
    run_mutation: bool = True,
    harbor_bin: str = "harbor",
    docker_bin: str = "docker",
) -> TaskValidationReport:
    """Run Harbor `nop`, Harbor `oracle`, and optional broken-patch mutation test on a task."""
    task_id = task_dir.name
    task_out = out_dir / task_id
    task_out.mkdir(parents=True, exist_ok=True)

    nop_res = _run_harbor_trial(task_dir=task_dir, mode="nop", out_dir=task_out / "nop", harbor_bin=harbor_bin)
    oracle_res = _run_harbor_trial(task_dir=task_dir, mode="oracle", out_dir=task_out / "oracle", harbor_bin=harbor_bin)

    mutation_res: HarborTrialResult | None = None
    if run_mutation:
        mutation_res = _run_mutation_trial(
            task_dir=task_dir,
            out_dir=task_out / "mutation",
            docker_bin=docker_bin,
        )

    notes: list[str] = []
    if not nop_res.passed:
        notes.append(f"nop check failed: expected reward 0.0, got {nop_res.reward!r} (error={nop_res.error})")
    if not oracle_res.passed:
        notes.append(f"oracle check failed: expected reward 1.0, got {oracle_res.reward!r} (error={oracle_res.error})")
    if mutation_res is not None and not mutation_res.passed:
        notes.append(
            f"mutation check failed: expected broken patch to score 0.0, got {mutation_res.reward!r} "
            f"(error={mutation_res.error})"
        )

    overall = nop_res.passed and oracle_res.passed and (mutation_res.passed if mutation_res else True)

    return TaskValidationReport(
        task_id=task_id,
        task_dir=task_dir,
        nop=nop_res,
        oracle=oracle_res,
        mutation=mutation_res,
        overall_pass=overall,
        notes=notes,
    )


def _run_harbor_trial(
    task_dir: Path,
    mode: str,
    out_dir: Path,
    harbor_bin: str,
) -> HarborTrialResult:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        harbor_bin,
        "run",
        "-p",
        str(task_dir),
        "-a",
        mode,
        "-k",
        "1",
        "-o",
        str(out_dir),
        "--no-delete",
        "-y",
    ]

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            text=True,
            capture_output=True,
            timeout=900,
            encoding="utf-8",
            errors="replace",
        )
        duration = round(time.monotonic() - t0, 2)
    except Exception as exc:  # noqa: BLE001
        return HarborTrialResult(
            mode=mode,  # type: ignore[arg-type]
            exit_code=-1,
            reward=None,
            passed=False,
            output_dir=out_dir,
            duration_sec=round(time.monotonic() - t0, 2),
            error=str(exc),
        )

    (out_dir / f"harbor_{mode}.stdout.log").write_text(proc.stdout, encoding="utf-8")
    (out_dir / f"harbor_{mode}.stderr.log").write_text(proc.stderr, encoding="utf-8")

    reward_txt_path, result_json_path, verifier_summary = _discover_harbor_artifacts(out_dir)
    reward = _extract_reward(reward_txt_path, result_json_path, verifier_summary)

    expected = 0.0 if mode == "nop" else 1.0
    passed = proc.returncode == 0 and reward is not None and abs(reward - expected) < 1e-6

    # Verify regression tests still passed during nop if verifier_summary is available
    if mode == "nop" and passed and verifier_summary:
        p2p_rc = verifier_summary.get("pass_to_pass", {}).get("exit_code")
        f2p_rc = verifier_summary.get("fail_to_pass", {}).get("exit_code")
        if p2p_rc is not None and p2p_rc != 0:
            passed = False
            return HarborTrialResult(
                mode="nop",
                exit_code=proc.returncode,
                reward=reward,
                passed=False,
                output_dir=out_dir,
                reward_txt_path=reward_txt_path,
                result_json_path=result_json_path,
                verifier_summary=verifier_summary,
                duration_sec=duration,
                error=f"pass_to_pass regression failed on nop baseline (rc={p2p_rc})",
            )
        if f2p_rc is not None and f2p_rc == 0:
            passed = False

    err_msg = None if passed else f"rc={proc.returncode}, reward={reward}"
    return HarborTrialResult(
        mode=mode,  # type: ignore[arg-type]
        exit_code=proc.returncode,
        reward=reward,
        passed=passed,
        output_dir=out_dir,
        reward_txt_path=reward_txt_path,
        result_json_path=result_json_path,
        verifier_summary=verifier_summary,
        duration_sec=duration,
        error=err_msg,
    )


def _discover_harbor_artifacts(out_dir: Path) -> tuple[Path | None, Path | None, dict]:
    reward_files = sorted(out_dir.rglob("reward.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    result_files = sorted(out_dir.rglob("result.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    summary_files = sorted(out_dir.rglob("verifier_summary.json"), key=lambda p: p.stat().st_mtime, reverse=True)

    reward_path = reward_files[0] if reward_files else None
    result_path = result_files[0] if result_files else None
    summary: dict = {}
    if summary_files:
        try:
            summary = json.loads(summary_files[0].read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            summary = {}
    return reward_path, result_path, summary


def _extract_reward(
    reward_txt_path: Path | None,
    result_json_path: Path | None,
    verifier_summary: dict,
) -> float | None:
    if reward_txt_path and reward_txt_path.is_file():
        raw = reward_txt_path.read_text(encoding="utf-8", errors="replace").strip()
        try:
            return float(raw)
        except ValueError:
            pass

    if verifier_summary and "reward" in verifier_summary:
        try:
            return float(verifier_summary["reward"])
        except (TypeError, ValueError):
            pass

    if result_json_path and result_json_path.is_file():
        try:
            data = json.loads(result_json_path.read_text(encoding="utf-8"))
            return _search_reward_in_json(data)
        except Exception:  # noqa: BLE001
            return None
    return None


def _search_reward_in_json(obj: object) -> float | None:
    if isinstance(obj, dict):
        if "reward" in obj and isinstance(obj["reward"], (int, float)):
            return float(obj["reward"])
        if "rewards" in obj and isinstance(obj["rewards"], dict):
            for val in obj["rewards"].values():
                if isinstance(val, (int, float)):
                    return float(val)
        for val in obj.values():
            found = _search_reward_in_json(val)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _search_reward_in_json(item)
            if found is not None:
                return found
    return None


def mutate_patch_text(patch_text: str) -> str:
    """Create a broken/partial mutation of `solution.patch` to prove tests catch defective code."""
    lines = patch_text.splitlines()
    mutated: list[str] = []
    injected = False

    for line in lines:
        if line.startswith("+") and not line.startswith("+++"):
            stripped = line[1:].lstrip()
            indent = line[1 : len(line) - len(stripped)]
            # Corrupt the first added return or assignment statement cleanly in valid Python syntax
            if not injected and stripped.startswith("return "):
                mutated.append(f"+{indent}raise RuntimeError('mutated-broken-feature')")
                injected = True
                continue
            if not injected and "=" in stripped and not stripped.startswith(("def ", "class ", "@", "#")):
                lhs = stripped.split("=", 1)[0].strip()
                if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", lhs):
                    mutated.append(f"+{indent}{lhs} = None  # mutated")
                    injected = True
                    continue
        mutated.append(line)

    if not injected:
        # Fallback: replace one added non-header body line with a no-op while preserving hunk line counts
        plus_indices = [
            i
            for i, ln in enumerate(mutated)
            if ln.startswith("+") and not ln.startswith("+++") and ln[1:].strip()
        ]
        if plus_indices:
            target_idx = plus_indices[len(plus_indices) // 2]
            orig_body = mutated[target_idx][1:]
            stripped = orig_body.lstrip()
            indent = orig_body[: len(orig_body) - len(stripped)]
            mutated[target_idx] = f"+{indent}pass  # mutated-fallback"

    return "\n".join(mutated) + "\n"


def _run_mutation_trial(
    task_dir: Path,
    out_dir: Path,
    docker_bin: str,
) -> HarborTrialResult:
    """Build task image, apply mutated patch, run /tests/test.sh, verify reward == 0.0."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    patch_path = task_dir / "solution" / "solution.patch"
    if not patch_path.is_file():
        return HarborTrialResult(
            mode="mutation",
            exit_code=-1,
            reward=None,
            passed=False,
            output_dir=out_dir,
            error="Missing solution/solution.patch",
        )

    mutated_patch = mutate_patch_text(patch_path.read_text(encoding="utf-8"))
    mutated_file = out_dir / "mutated.patch"
    mutated_file.write_text(mutated_patch, encoding="utf-8", newline="\n")

    image_tag = f"harbor-mut-{task_dir.name.lower()}"[:64]
    t0 = time.monotonic()

    try:
        build_proc = subprocess.run(
            [docker_bin, "build", "-t", image_tag, str(task_dir / "environment")],
            text=True,
            capture_output=True,
            timeout=600,
            encoding="utf-8",
            errors="replace",
        )
        if build_proc.returncode != 0:
            return HarborTrialResult(
                mode="mutation",
                exit_code=build_proc.returncode,
                reward=None,
                passed=False,
                output_dir=out_dir,
                duration_sec=round(time.monotonic() - t0, 2),
                error=f"docker build failed: {build_proc.stderr[-1000:]}",
            )

        logs_dir = out_dir / "verifier_logs"
        logs_dir.mkdir(parents=True, exist_ok=True)

        run_cmd = [
            docker_bin,
            "run",
            "--rm",
            "--network=none",
            "-v",
            f"{(task_dir / 'tests').resolve()}:/tests:ro",
            "-v",
            f"{mutated_file.resolve()}:/tmp/mutated.patch:ro",
            "-v",
            f"{logs_dir.resolve()}:/logs/verifier",
            image_tag,
            "bash",
            "-lc",
            "cd /app && (git apply --whitespace=nowarn /tmp/mutated.patch || true) && bash /tests/test.sh",
        ]
        run_proc = subprocess.run(
            run_cmd,
            text=True,
            capture_output=True,
            timeout=300,
            encoding="utf-8",
            errors="replace",
        )
        duration = round(time.monotonic() - t0, 2)
        (out_dir / "mutation.stdout.log").write_text(run_proc.stdout, encoding="utf-8")
        (out_dir / "mutation.stderr.log").write_text(run_proc.stderr, encoding="utf-8")

        reward_path = logs_dir / "reward.txt"
        summary_path = logs_dir / "verifier_summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
        reward = float(reward_path.read_text(encoding="utf-8").strip()) if reward_path.is_file() else None
        passed = reward is not None and abs(reward - 0.0) < 1e-6

        return HarborTrialResult(
            mode="mutation",
            exit_code=run_proc.returncode,
            reward=reward,
            passed=passed,
            output_dir=out_dir,
            reward_txt_path=reward_path if reward_path.is_file() else None,
            verifier_summary=summary,
            duration_sec=duration,
            error=None if passed else f"Mutation was NOT caught by tests (reward={reward})",
        )
    except Exception as exc:  # noqa: BLE001
        return HarborTrialResult(
            mode="mutation",
            exit_code=-1,
            reward=None,
            passed=False,
            output_dir=out_dir,
            duration_sec=round(time.monotonic() - t0, 2),
            error=str(exc),
        )
    finally:
        subprocess.run([docker_bin, "rmi", "-f", image_tag], capture_output=True, text=True)


def write_validation_reports(reports: list[TaskValidationReport], out_dir: Path) -> tuple[Path, Path]:
    """Write structured JSON and human-readable Markdown validation evidence."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "validation_report.json"
    md_path = out_dir / "validation_report.md"

    json_path.write_text(
        json.dumps([r.model_dump(mode="json") for r in reports], indent=2),
        encoding="utf-8",
    )

    lines = [
        "# Harbor v0.25.x Validation & Mutation Report",
        "",
        "| Task ID | `nop` Reward | `oracle` Reward | Mutation Reward | Overall |",
        "| :--- | :---: | :---: | :---: | :---: |",
    ]
    for r in reports:
        mut_str = f"{r.mutation.reward}" if r.mutation else "skipped"
        status = "PASS" if r.overall_pass else "FAIL"
        lines.append(
            f"| `{r.task_id}` | `{r.nop.reward}` | `{r.oracle.reward}` | `{mut_str}` | **{status}** |"
        )

    lines.append("")
    lines.append("## Detailed Trial Notes")
    for r in reports:
        lines.append(f"### `{r.task_id}`")
        lines.append(f"- **nop:** exit={r.nop.exit_code}, reward={r.nop.reward}, duration={r.nop.duration_sec}s")
        lines.append(f"- **oracle:** exit={r.oracle.exit_code}, reward={r.oracle.reward}, duration={r.oracle.duration_sec}s")
        if r.mutation:
            lines.append(
                f"- **mutation:** exit={r.mutation.exit_code}, reward={r.mutation.reward}, "
                f"duration={r.mutation.duration_sec}s"
            )
        if r.notes:
            for note in r.notes:
                lines.append(f"- **Note:** {note}")
        lines.append("")

    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, json_path
