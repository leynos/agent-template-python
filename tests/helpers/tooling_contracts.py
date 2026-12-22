"""Orchestrate rendered tooling contracts for generated project variants.

This module reads the rendered project and delegates
domain-specific assertions to focused helper modules:
``pyproject_contracts``, ``agents_contracts``, ``makefile_contracts``,
``ci_contracts``, ``release_contracts``, and ``wheel_contracts``.  Top-level
template tests import from here, while each delegated module stays small enough
to own one contract domain.
"""

from __future__ import annotations

from pathlib import Path

from tests.helpers.agents_contracts import (
    _assert_agents_contracts,
    _assert_agents_make_targets_mirror_makefile,
    assert_related_guidance,
)
from tests.helpers.ci_contracts import (
    _assert_ci_workflow_contracts,
    _parse_ci_workflow,
    assert_ci_coverage_action_contract,
    assert_coverage_main_workflow_contract,
)
from tests.helpers.generated_files import parse_toml_file, read_generated_text
from tests.helpers.makefile_contracts import (
    _assert_makefile_contracts,
    assert_common_make_targets,
)
from tests.helpers.pyproject_contracts import _assert_pyproject_contracts
from tests.helpers.release_contracts import _assert_release_workflow_contracts
from tests.helpers.wheel_contracts import _assert_wheel_workflow_contracts

__all__ = [
    "assert_ci_coverage_action_contract",
    "assert_common_make_targets",
    "assert_coverage_main_workflow_contract",
    "assert_generated_tooling_contracts",
]


def assert_generated_tooling_contracts(
    *,
    project: Path,
    package_name: str,
    use_rust: bool,
    python_version: str,
) -> None:
    """Check tooling in the rendered project against its Copier answers.

    Parameters
    ----------
    project
        Root of the rendered project.
    package_name
        Expected import package name.
    use_rust
        Whether the Rust extension is enabled.
    python_version
        Minimum Python version selected in Copier.

    Raises
    ------
    AssertionError
        If a generated file violates its tooling contract.
    """
    agents = read_generated_text(project / "AGENTS.md")
    makefile = read_generated_text(project / "Makefile")
    _assert_pyproject_contracts(
        package_name=package_name,
        pyproject=parse_toml_file(project / "pyproject.toml"),
        use_rust=use_rust,
        python_version=python_version,
    )
    _assert_agents_contracts(agents, use_rust=use_rust)
    assert_related_guidance(project, use_rust=use_rust)
    _assert_agents_make_targets_mirror_makefile(
        agents=agents,
        makefile=makefile,
        use_rust=use_rust,
    )
    _assert_makefile_contracts(makefile=makefile, use_rust=use_rust)
    _assert_project_workflows(project / ".github", package_name, use_rust=use_rust)


def _assert_project_workflows(
    github: Path, package_name: str, *, use_rust: bool
) -> None:
    """Validate the rendered workflows and the composite actions they use."""
    workflows = github / "workflows"
    actions = github / "actions"
    assert not (workflows / "act-validation.yml").exists(), (
        "expected generated projects to ship no act-validation workflow; the "
        "template's own tests exercise the rendered workflows through act"
    )
    ci_workflow = read_generated_text(workflows / "ci.yml")
    _assert_ci_workflow_contracts(
        parsed_ci_workflow=_parse_ci_workflow(ci_workflow),
        ci_workflow=ci_workflow,
        use_rust=use_rust,
    )
    assert_coverage_main_workflow_contract(
        coverage_main_workflow=read_generated_text(workflows / "coverage-main.yml"),
        package_name=package_name,
        use_rust=use_rust,
    )
    _assert_release_workflow_contracts(
        release_workflow=read_generated_text(workflows / "release.yml"),
        use_rust=use_rust,
    )
    _assert_wheel_workflow_contracts(
        build_wheels_workflow=read_generated_text(workflows / "build-wheels.yml"),
        build_wheels_action=read_generated_text(
            actions / "build-wheels" / "action.yml"
        ),
        pure_wheel_action=read_generated_text(
            actions / "pure-python-wheel" / "action.yml"
        ),
    )
