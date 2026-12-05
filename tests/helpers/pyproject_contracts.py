"""Validate rendered pyproject packaging contracts.

This module contains pyproject-specific assertions extracted from
``tests.helpers.tooling_contracts``.  The top-level tooling-contract
orchestrator imports this private helper so packaging checks remain isolated
from Makefile and workflow assertions while sharing the generated-file parsing
helpers.
"""

from __future__ import annotations

from typing import Any

from tests.helpers.generated_files import require_mapping

# The generated dev group, pinned where the template pins a version.
# ``trove-classifiers`` supplies the classifier check's locked vocabulary.
EXPECTED_DEV_DEPENDENCIES = frozenset(
    {
        "pytest",
        "interrogate",
        "pip-audit",
        "ruff==0.16.8",
        "cyclopts==4.25.2",
        "pyyaml==6.0.3",
        "types-pyyaml",
        "pyright",
        "ty==0.0.56",
        "pytest-timeout",
        "pytest-xdist",
        "trove-classifiers==2026.9.21.13",
    }
)


def _assert_pyproject_contracts(
    *,
    package_name: str,
    pyproject: dict[str, Any],
    use_rust: bool,
    python_version: str,
) -> None:
    """Assert generated Python packaging contracts."""
    project = require_mapping(pyproject, "project", "pyproject.toml")
    assert project.get("name"), "expected generated project metadata to include a name"
    assert project.get("requires-python") == f">={python_version}", (
        "expected generated pyproject.toml to use the requested Python version"
    )
    dependency_groups = require_mapping(
        pyproject,
        "dependency-groups",
        "pyproject.toml",
    )
    dev_dependencies = dependency_groups.get("dev")
    assert isinstance(dev_dependencies, list), (
        "expected generated pyproject.toml to include a dev dependency group"
    )
    expected_dev_dependencies = EXPECTED_DEV_DEPENDENCIES
    assert set(dev_dependencies) == expected_dev_dependencies, (
        "expected generated dev dependencies to match the pinned contract"
    )
    assert len(dev_dependencies) == len(expected_dev_dependencies), (
        "expected generated dev dependencies to contain no duplicates"
    )
    assert_classifier_vocabulary_is_dev_only(pyproject)
    pytest_options = require_mapping(
        require_mapping(pyproject, "tool", "pyproject.toml"),
        "pytest",
        "pyproject.toml tool",
    )
    pytest_ini_options = require_mapping(
        pytest_options,
        "ini_options",
        "pyproject.toml tool.pytest",
    )
    assert pytest_ini_options.get("testpaths") == ["tests"], (
        "expected generated pytest discovery to be limited to the tests tree"
    )
    pylint_messages = require_mapping(
        require_mapping(
            require_mapping(pyproject, "tool", "pyproject.toml"),
            "pylint",
            "pyproject.toml tool",
        ),
        "messages control",
        "pyproject.toml tool.pylint",
    )
    # A disabled syntax-error lets a module the interpreter cannot parse pass
    # with no messages at all, so it is never linted.
    assert "syntax-error" not in pylint_messages.get("disable", []), (
        "expected generated Pylint policy to report unparsable modules"
    )

    build_system = require_mapping(pyproject, "build-system", "pyproject.toml")
    if use_rust:
        assert build_system.get("build-backend") == "maturin", (
            "expected Rust variant to use maturin as the build backend"
        )
        maturin = require_mapping(pyproject, "tool", "pyproject.toml").get("maturin")
        assert isinstance(maturin, dict), (
            "expected Rust variant to include tool.maturin configuration"
        )
        assert maturin.get("manifest-path") == "rust_extension/Cargo.toml", (
            "expected Rust variant to point maturin at the extension manifest"
        )
        assert maturin.get("module-name") == f"{package_name}._{package_name}_rs", (
            "expected Rust variant to render the package-specific module name"
        )
    else:
        assert build_system.get("build-backend") == "hatchling.build", (
            "expected pure-Python variant to use hatchling as the build backend"
        )
        assert "maturin" not in pyproject.get("tool", {}), (
            "expected pure-Python variant to omit maturin configuration"
        )


def assert_classifier_vocabulary_is_dev_only(pyproject: dict[str, Any]) -> None:
    """Assert ``trove-classifiers`` never becomes a runtime dependency.

    The classifier check reads its vocabulary from the lockfile-managed dev
    group; generated packages must not ship it to their users.

    Parameters
    ----------
    pyproject : dict[str, Any]
        Parsed generated ``pyproject.toml``.
    """
    project = require_mapping(pyproject, "project", "pyproject.toml")
    runtime = project.get("dependencies", [])
    assert isinstance(runtime, list), "expected [project].dependencies to be a list"
    assert not any("trove-classifiers" in str(item) for item in runtime), (
        "expected the classifier vocabulary to stay out of runtime dependencies"
    )
