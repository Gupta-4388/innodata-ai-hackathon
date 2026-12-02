"""AST codebase analyzer and upstream pytest node ID extractor."""

from __future__ import annotations

import ast
from pathlib import Path

from task_factory.models import CodebaseContext, ModuleSummary, RepoSnapshot


def analyze_repository(snapshot: RepoSnapshot, max_snippet_chars: int = 9000) -> CodebaseContext:
    """Parse `src/click/*.py` and `tests/test_*.py` to build compact codebase context."""
    repo_dir = snapshot.local_path
    src_root = repo_dir / "src" / "click"
    if not src_root.is_dir():
        raise FileNotFoundError(f"Expected src/click directory under {repo_dir}")

    modules: list[ModuleSummary] = []
    all_public_symbols: set[str] = set()
    existing_param_types: set[str] = set()
    file_snippets: dict[str, str] = {}

    priority_files = {
        "src/click/core.py",
        "src/click/types.py",
        "src/click/formatting.py",
        "src/click/testing.py",
        "src/click/decorators.py",
        "src/click/exceptions.py",
        "src/click/__init__.py",
    }

    for py_file in sorted(src_root.glob("*.py")):
        rel_path = py_file.relative_to(repo_dir).as_posix()
        source = py_file.read_text(encoding="utf-8", errors="replace")
        summary, param_types = _summarize_python_module(rel_path, source)
        modules.append(summary)
        all_public_symbols.update(summary.public_symbols)
        existing_param_types.update(param_types)

        if rel_path in priority_files:
            file_snippets[rel_path] = _extract_key_excerpt(source, max_chars=max_snippet_chars)

    test_node_ids = _extract_pytest_node_ids(repo_dir / "tests", repo_dir)

    return CodebaseContext(
        repo_url=snapshot.repo_url,
        tag=snapshot.tag,
        base_commit=snapshot.base_commit,
        license_name=snapshot.license_name,
        modules=modules,
        all_public_symbols=sorted(all_public_symbols),
        existing_param_types=sorted(existing_param_types),
        existing_test_node_ids=test_node_ids,
        file_snippets=file_snippets,
    )


def _summarize_python_module(rel_path: str, source: str) -> tuple[ModuleSummary, set[str]]:
    tree = ast.parse(source, filename=rel_path)
    classes: list[str] = []
    functions: list[str] = []
    public_symbols: list[str] = []
    param_types: set[str] = set()

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            classes.append(node.name)
            if not node.name.startswith("_"):
                public_symbols.append(node.name)
            for base in node.bases:
                base_name = _expr_name(base)
                if "ParamType" in base_name:
                    param_types.add(node.name)
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and not child.name.startswith("_"):
                    public_symbols.append(f"{node.name}.{child.name}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(node.name)
            if not node.name.startswith("_"):
                public_symbols.append(node.name)

    doc = (ast.get_docstring(tree) or "").strip().splitlines()
    excerpt = doc[0][:160] if doc else ""

    return (
        ModuleSummary(
            rel_path=rel_path,
            line_count=len(source.splitlines()),
            classes=classes,
            functions=functions,
            public_symbols=sorted(set(public_symbols)),
            docstring_excerpt=excerpt,
        ),
        param_types,
    )


def _expr_name(expr: ast.expr) -> str:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return f"{_expr_name(expr.value)}.{expr.attr}"
    return ""


def _extract_key_excerpt(source: str, max_chars: int) -> str:
    """Keep top-level structure and class/method signatures compact for LLM context."""
    lines = source.splitlines()
    if len(source) <= max_chars:
        return source

    selected: list[str] = []
    for idx, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if (
            stripped.startswith(("class ", "def ", "async def ", "@"))
            or idx <= 60
        ):
            selected.append(f"{idx:4d}: {line}")
    joined = "\n".join(selected)
    return joined[:max_chars]


def _extract_pytest_node_ids(tests_dir: Path, repo_dir: Path) -> list[str]:
    """Collect simple top-level non-parametrized `test_*` functions for safe pass_to_pass selection."""
    if not tests_dir.is_dir():
        return []

    node_ids: list[str] = []
    for test_file in sorted(tests_dir.glob("test_*.py")):
        rel_path = test_file.relative_to(repo_dir).as_posix()
        try:
            tree = ast.parse(test_file.read_text(encoding="utf-8", errors="replace"), filename=rel_path)
        except SyntaxError:
            continue

        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
                # Skip parametrized tests so exact node IDs don't require [param] suffixes
                is_parametrized = any(
                    "parametrize" in ast.unparse(dec) for dec in node.decorator_list
                )
                if not is_parametrized:
                    node_ids.append(f"{rel_path}::{node.name}")

    return node_ids


def select_regression_tests(
    context: CodebaseContext,
    preferred_modules: list[str],
    limit: int = 8,
) -> list[str]:
    """Deterministically pick relevant regression tests from upstream Click test suite."""
    stems = {Path(m).stem.replace("test_", "") for m in preferred_modules}
    prioritized: list[str] = []
    fallback: list[str] = []

    for node_id in context.existing_test_node_ids:
        filename = node_id.split("::", 1)[0]
        if any(stem in filename for stem in stems if stem not in {"__init__", "core"}):
            prioritized.append(node_id)
        elif "test_basic.py" in filename or "test_context.py" in filename or "test_options.py" in filename:
            prioritized.append(node_id)
        else:
            fallback.append(node_id)

    combined = prioritized + fallback
    return combined[:limit]
