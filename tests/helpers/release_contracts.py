"""Validate rendered release workflow contracts.

Release workflow assertions live here to keep release-specific job wiring and
asset-upload checks separate from CI, Makefile, and wheel-action contracts.
The helper imports the shared checkout credential assertion from
``tests.helpers.ci_contracts``.
"""

from __future__ import annotations

import collections.abc as cabc

from tests.helpers.ci_contracts import _checkout_steps_disable_credentials
from tests.helpers.generated_files import (
    parse_yaml_mapping,
    require_mapping,
    require_sequence,
)


def _assert_release_workflow_contracts(
    *, release_workflow: str, use_rust: bool
) -> None:
    """Assert generated release workflow contracts."""
    parsed_release_workflow = parse_yaml_mapping(release_workflow, "release workflow")
    jobs = require_mapping(parsed_release_workflow, "jobs", "release workflow")
    release = require_mapping(jobs, "release", "release workflow jobs")
    release_steps = require_sequence(release, "steps", "release job")
    assert _checkout_steps_disable_credentials(release_steps), (
        "expected generated release workflow to disable checkout credentials"
    )
    assert "softprops/action-gh-release@v2" in release_workflow, (
        "expected release workflow to create a GitHub release"
    )
    assert "actions/download-artifact@v4" in release_workflow, (
        "expected release workflow to download wheel artefacts"
    )
    assert "--clobber" in release_workflow, (
        "expected release workflow to overwrite existing wheel assets on rerun"
    )
    _assert_classifiers_checked_before_publication(release_steps)
    if use_rust:
        assert "build-wheels" in jobs, (
            "expected Rust variant release workflow to build platform wheels"
        )
        build_wheels = require_mapping(jobs, "build-wheels", "release workflow jobs")
        assert build_wheels.get("uses") == "./.github/workflows/build-wheels.yml", (
            "expected Rust variant release workflow to call build-wheels.yml"
        )
        assert release.get("needs") == ["build-wheels"], (
            "expected Rust variant release job to wait for platform wheels"
        )
        assert "pure-wheel" not in jobs, (
            "expected Rust variant release workflow to skip pure wheel job"
        )
    else:
        assert "pure-wheel" in jobs, (
            "expected pure-Python release workflow to build one pure wheel"
        )
        assert release.get("needs") == ["pure-wheel"], (
            "expected pure-Python release job to wait for the pure wheel"
        )
        assert "build-wheels" not in jobs, (
            "expected pure-Python release workflow to skip platform wheel matrix"
        )


def _step_index(steps: cabc.Sequence[object], key: str, fragment: str) -> int:
    """Return the index of the first step whose ``key`` contains ``fragment``.

    Parameters
    ----------
    steps : collections.abc.Sequence[object]
        Parsed job steps in execution order.
    key : str
        Step field to search, such as ``uses`` or ``run``.
    fragment : str
        Text the field must contain.

    Returns
    -------
    int
        Position of the first matching step.

    Raises
    ------
    AssertionError
        Raised when no step matches.
    """
    for index, step in enumerate(steps):
        if isinstance(step, dict) and fragment in str(step.get(key, "")):
            return index
    message = f"expected a release step whose {key} contains {fragment!r}"
    raise AssertionError(message)


def _assert_classifiers_checked_before_publication(
    steps: cabc.Sequence[object],
) -> None:
    """Assert the release job validates built metadata before any publish step.

    The check must read the downloaded artefacts, so it follows the download
    and Python/uv setup, and it precedes both the GitHub release creation and
    the asset upload so a rejected classifier publishes nothing.

    Parameters
    ----------
    steps : collections.abc.Sequence[object]
        Parsed ``release`` job steps in execution order.

    Raises
    ------
    AssertionError
        Raised when the check is missing or runs after a publish step.
    """
    check = _step_index(steps, "run", "scripts/check_package_metadata.py dist dist")
    prerequisites = [
        _step_index(steps, "uses", "actions/download-artifact"),
        _step_index(steps, "uses", "astral-sh/setup-uv"),
        _step_index(steps, "uses", "actions/setup-python"),
    ]
    release = _step_index(steps, "uses", "softprops/action-gh-release")
    upload = _step_index(steps, "run", "gh release upload")
    assert max(prerequisites) < check < release < upload, (
        "expected artefacts and tooling before the classifier check, and the "
        "check before the GitHub release and the asset upload"
    )
