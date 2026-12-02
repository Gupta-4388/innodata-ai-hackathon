"""Command-line interface for the Harbor Coding Task Factory."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

from task_factory.analyzer import analyze_repository, select_regression_tests
from task_factory.axes import get_axes
from task_factory.llm_client import GeminiTaskClient
from task_factory.models import PackagedTask, TaskValidationReport
from task_factory.packager import package_harbor_task
from task_factory.patch_guard import (
    GuardrailViolation,
    materialize_and_verify_patch,
    validate_proposal_guardrails,
)
from task_factory.repo_manager import clone_and_verify
from task_factory.validator import validate_task_directory, write_validation_reports

console = Console()


def run_generate(
    repo_url: str,
    tag: str,
    out_dir: Path,
    run_baseline_tests: bool = False,
    max_repair_attempts: int = 2,
) -> list[PackagedTask]:
    """Execute Steps 1–4: clone, analyze, propose 5 tasks, synthesize/guard, and package."""
    work_dir = out_dir / "_work"
    tasks_dir = out_dir / "tasks"
    tasks_dir.mkdir(parents=True, exist_ok=True)

    console.print(f"[bold cyan]1. Cloning and verifying {repo_url} @ {tag}...[/bold cyan]")
    snapshot = clone_and_verify(
        repo_url=repo_url,
        tag=tag,
        workspace_dir=work_dir,
        run_baseline_tests=run_baseline_tests,
    )
    console.print(f"   Verified 40-char base_commit: [green]{snapshot.base_commit}[/green] ({snapshot.license_name})")

    console.print("[bold cyan]2. Analyzing Python AST & upstream test inventory...[/bold cyan]")
    context = analyze_repository(snapshot)
    console.print(
        f"   Indexed {len(context.modules)} modules, {len(context.all_public_symbols)} public symbols, "
        f"{len(context.existing_test_node_ids)} regression test nodes."
    )

    client = GeminiTaskClient()
    console.print("[bold cyan]3. Generating 5 orthogonal new-feature proposals via Gemini...[/bold cyan]")
    proposals = client.propose_five_features(context)
    (out_dir / "proposals.json").write_text(
        json.dumps([p.model_dump(mode="json") for p in proposals], indent=2),
        encoding="utf-8",
    )

    axes_by_id = {axis.axis_id: axis for axis in get_axes()}
    packaged: list[PackagedTask] = []

    for proposal in proposals:
        axis = axes_by_id[proposal.axis_id]
        regression_tests = select_regression_tests(context, proposal.target_files, limit=8)
        console.print(
            f"[bold cyan]4.{proposal.axis_id} Synthesizing Axis {axis.axis_id} ({axis.slug}): "
            f"{proposal.slug}[/bold cyan]"
        )

        repair_feedback: str | None = None
        last_error: Exception | None = None

        for attempt in range(1, max_repair_attempts + 2):
            try:
                feature = client.synthesize_feature(
                    proposal=proposal,
                    axis=axis,
                    context=context,
                    repo_dir=snapshot.local_path,
                    regression_tests=regression_tests,
                    repair_feedback=repair_feedback,
                )
                validate_proposal_guardrails(feature, context)
                patch_text = materialize_and_verify_patch(
                    file_ops=feature.file_ops,
                    upstream_repo_dir=snapshot.local_path,
                    base_commit=snapshot.base_commit,
                    scratch_root=work_dir / "scratch",
                    slug=proposal.slug,
                )
                feature.solution_patch = patch_text
                pkg = package_harbor_task(
                    feature=feature,
                    repo_url=snapshot.repo_url,
                    base_commit=snapshot.base_commit,
                    license_name=snapshot.license_name,
                    output_tasks_dir=tasks_dir,
                )
                packaged.append(pkg)
                console.print(f"   [green]Packaged[/green] {pkg.task_dir}")
                last_error = None
                break
            except (GuardrailViolation, Exception) as exc:  # noqa: BLE001
                last_error = exc
                repair_feedback = f"Attempt {attempt} failed with: {exc}"
                console.print(f"   [yellow]Retry {attempt}[/yellow]: {exc}")

        if last_error is not None:
            raise RuntimeError(
                f"Failed to synthesize valid task for axis {proposal.axis_id} ({proposal.slug}): {last_error}"
            ) from last_error

    return packaged


def run_validate(
    tasks_dir: Path,
    out_dir: Path,
    run_mutation: bool = True,
) -> list[TaskValidationReport]:
    """Run Harbor nop, oracle, and mutation validation across all task folders."""
    task_dirs = sorted(p for p in tasks_dir.iterdir() if p.is_dir() and (p / "task.toml").is_file())
    if not task_dirs:
        raise FileNotFoundError(f"No Harbor task folders containing task.toml found under {tasks_dir}")

    reports: list[TaskValidationReport] = []
    for task_dir in task_dirs:
        console.print(f"[bold cyan]Validating {task_dir.name} (nop -> oracle -> mutation)...[/bold cyan]")
        report = validate_task_directory(
            task_dir=task_dir,
            out_dir=out_dir / "runs",
            run_mutation=run_mutation,
        )
        reports.append(report)

    md_path, json_path = write_validation_reports(reports, out_dir)
    _print_summary_table(reports)
    console.print(f"\nSaved validation report: [green]{md_path}[/green] & [green]{json_path}[/green]")
    return reports


def _print_summary_table(reports: list[TaskValidationReport]) -> None:
    table = Table(title="Harbor Validation Matrix")
    table.add_column("Task ID", style="cyan")
    table.add_column("nop", justify="center")
    table.add_column("oracle", justify="center")
    table.add_column("mutation", justify="center")
    table.add_column("Status", justify="center")

    for r in reports:
        mut = str(r.mutation.reward) if r.mutation else "skipped"
        status = "[green]PASS[/green]" if r.overall_pass else "[red]FAIL[/red]"
        table.add_row(r.task_id, str(r.nop.reward), str(r.oracle.reward), mut, status)

    console.print(table)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="task-factory",
        description="Automated Harbor v0.25.x Coding Task Factory",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("generate", "run-all"):
        p = sub.add_parser(name, help=f"{name} Harbor tasks")
        p.add_argument("--repo", default="https://github.com/pallets/click", help="Upstream Git repository URL")
        p.add_argument("--tag", default="8.3.1", help="Release tag to pin base_commit")
        p.add_argument("--out-dir", type=Path, default=Path("output"), help="Output directory")
        p.add_argument(
            "--verify-baseline",
            action="store_true",
            help="Run full upstream pytest locally before generation",
        )
        if name == "run-all":
            p.add_argument("--skip-mutation", action="store_true", help="Skip Docker mutation test")

    v = sub.add_parser("validate", help="Validate packaged Harbor tasks")
    v.add_argument("--tasks-dir", type=Path, default=Path("output/tasks"), help="Directory of Harbor tasks")
    v.add_argument("--out-dir", type=Path, default=Path("output/validation"), help="Validation output directory")
    v.add_argument("--skip-mutation", action="store_true", help="Skip Docker mutation test")

    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        run_generate(
            repo_url=args.repo,
            tag=args.tag,
            out_dir=args.out_dir,
            run_baseline_tests=args.verify_baseline,
        )
        return 0

    if args.command == "validate":
        reports = run_validate(
            tasks_dir=args.tasks_dir,
            out_dir=args.out_dir,
            run_mutation=not args.skip_mutation,
        )
        return 0 if all(r.overall_pass for r in reports) else 1

    if args.command == "run-all":
        run_generate(
            repo_url=args.repo,
            tag=args.tag,
            out_dir=args.out_dir,
            run_baseline_tests=args.verify_baseline,
        )
        reports = run_validate(
            tasks_dir=args.out_dir / "tasks",
            out_dir=args.out_dir / "validation",
            run_mutation=not args.skip_mutation,
        )
        write_validation_reports(reports, args.out_dir)
        return 0 if all(r.overall_pass for r in reports) else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
