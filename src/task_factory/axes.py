"""Five orthogonal variation axes for generating distinct pallets/click features."""

from __future__ import annotations

from task_factory.models import VariationAxis

VARIATION_AXES: tuple[VariationAxis, ...] = (
    VariationAxis(
        axis_id=1,
        slug="param-lifecycle",
        name="Parameter Constraints & Mutual-Exclusion Lifecycle",
        target_modules=["src/click/core.py", "src/click/exceptions.py"],
        focus=(
            "Introduce new declarative parameter validation or cross-parameter dependency/"
            "constraint capabilities on Option/Argument/Parameter (e.g., mutual exclusion "
            "groups, conditional requirement predicates, or deprecation/alias warning policies)."
        ),
        non_overlap_rule=(
            "Must modify Parameter/Option/Argument parsing or validation in core.py; "
            "must NOT add new ParamType subclasses, formatting helpers, or shell completion backends."
        ),
        example_directions=[
            "Declarative Option mutual-exclusion groups (mutually_exclusive_group)",
            "Conditional required_if / requires_all parameter dependency rules",
            "Structured parameter deprecation policy with replacement hints",
        ],
    ),
    VariationAxis(
        axis_id=2,
        slug="param-types",
        name="Composable & Structured ParamType Converters",
        target_modules=["src/click/types.py", "src/click/__init__.py"],
        focus=(
            "Introduce a genuinely new first-class ParamType subclass or type combinator "
            "(e.g., structured key=value mapping type, constrained numeric/duration range "
            "validator, or composable Union/DelimitedList ParamType) exported from click."
        ),
        non_overlap_rule=(
            "Must introduce a new ParamType class in types.py (and export in __init__.py); "
            "must NOT alter Command/Group dispatch, help formatting, or Context lifecycle."
        ),
        example_directions=[
            "DelimitedList ParamType with item type conversion, deduplication, and bounds",
            "KeyValueMapping ParamType parsing k=v pairs with typed value coercion",
            "UnionType ParamType trying ordered sub-types with aggregated error reporting",
        ],
    ),
    VariationAxis(
        axis_id=3,
        slug="group-routing",
        name="Group Command Dispatch, Resolution & Aliases",
        target_modules=["src/click/core.py", "src/click/decorators.py"],
        focus=(
            "Introduce a new command-routing, dynamic resolution, or alias/fallback "
            "capability on click.Group (e.g., prefix matching / command aliases with "
            "ambiguity diagnostics, command deprecation/hidden-alias routing, or fallback default command)."
        ),
        non_overlap_rule=(
            "Must focus on Group.resolve_command / command lookup & routing; "
            "must NOT overlap with Option constraints (Axis 1) or HelpFormatter output (Axis 4)."
        ),
        example_directions=[
            "Declarative command alias mapping on Group with collision checks",
            "Configurable shortest-unique-prefix command matching on Group",
            "Group default/fallback subcommand invocation when no subcommand is given",
        ],
    ),
    VariationAxis(
        axis_id=4,
        slug="formatting-output",
        name="Help Formatting, Diagnostics & Structured Output",
        target_modules=["src/click/formatting.py", "src/click/core.py", "src/click/termui.py"],
        focus=(
            "Introduce a new user-facing formatting, help-section grouping, or diagnostic "
            "rendering capability (e.g., custom help panel/category grouping for options/commands, "
            "structured JSON/machine-readable help or usage schema export, or diff-style error suggestions)."
        ),
        non_overlap_rule=(
            "Must center on HelpFormatter / get_help / format_help / termui rendering; "
            "must NOT overlap with parameter parsing logic (Axis 1) or Group command resolution (Axis 3)."
        ),
        example_directions=[
            "Option/command help_group / panel section grouping in HelpFormatter",
            "Programmatic Command.to_help_dict() / structured help schema metadata export",
            "Configurable did-you-mean fuzzy suggestion threshold on UsageError/NoSuchOption",
        ],
    ),
    VariationAxis(
        axis_id=5,
        slug="context-testing",
        name="Context Lifecycle, Cleanup Hooks & CliRunner Ergonomics",
        target_modules=["src/click/core.py", "src/click/testing.py"],
        focus=(
            "Introduce a new Context execution lifecycle, state-scoping, or CliRunner "
            "inspection/testing capability (e.g., Context typed metadata/dependency injection "
            "helpers, before/after command execution hooks, or CliRunner structured event/transcript capture)."
        ),
        non_overlap_rule=(
            "Must center on Context / invoke / call_on_close / CliRunner; "
            "must NOT overlap with ParamType (Axis 2), Group routing (Axis 3), or HelpFormatter (Axis 4)."
        ),
        example_directions=[
            "Context lifecycle hooks (on_before_invoke / on_after_invoke) inherited by subcontexts",
            "Context scoped resource/config snapshot stack (push_obj / scoped_meta)",
            "CliRunner structured invocation metrics & exception/exit-trace capture on Result",
        ],
    ),
)


def get_axes() -> list[VariationAxis]:
    """Return all 5 orthogonal variation axes in deterministic order."""
    return list(VARIATION_AXES)
