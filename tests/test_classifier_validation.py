"""Prove the generated Trove classifier check rejects what PyPI would reject.

PyPI validates classifiers only at upload, so these tests drive the generated
``scripts/check_package_metadata.py`` exactly as the release workflow does
(``uv run --only-group dev``) in both template variants. The check runs
against the source declaration and against a synthetic wheel, because a build
backend cannot be relied on to catch a bad classifier: hatchling rejects
unknown classifiers at build time, but maturin does not, so the built-metadata
check is the backstop for the Rust variant. Because hatchling stops at the
first unknown classifier, ``make check-metadata`` and its CI step must also run
before any project build, which the last test proves.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
import yaml
from pytest_copier.plugin import CopierFixture, CopierProject

from tests.helpers.rendering import initialize_git_repository, render_project

VALID_CLASSIFIERS = ["Programming Language :: Python :: 3"]
FALCON = "Framework :: Falcon"
ANCHOR = "dependencies = []\n"


def _set_classifiers(project: CopierProject, classifiers: list[str]) -> None:
    """Declare ``classifiers`` in the rendered project's ``[project]`` table."""
    pyproject = project.path / "pyproject.toml"
    declaration = "classifiers = [" + ", ".join(f'"{c}"' for c in classifiers) + "]\n"
    # Drop any earlier declaration so repeated calls never duplicate the key.
    text = re.sub(r"(?m)^classifiers = .*\n", "", pyproject.read_text(encoding="utf-8"))
    assert ANCHOR in text, "expected the rendered [project] table to end its keys"
    pyproject.write_text(
        text.replace(ANCHOR, ANCHOR + declaration, 1), encoding="utf-8"
    )


def _write_wheel(directory: Path, classifiers: list[str]) -> Path:
    """Write a synthetic wheel whose ``METADATA`` carries ``classifiers``.

    Returns
    -------
    pathlib.Path
        The wheel file, placed in a per-artefact subdirectory as
        ``actions/download-artifact`` lays out release artefacts.
    """
    wheel_dir = directory / "wheels-pure"
    wheel_dir.mkdir(parents=True, exist_ok=True)
    path = wheel_dir / "pkg-0.1-py3-none-any.whl"
    headers = ["Metadata-Version: 2.4", "Name: pkg", "Version: 0.1"]
    headers += [f"Classifier: {name}" for name in classifiers]
    with zipfile.ZipFile(path, "w") as wheel:
        wheel.writestr("pkg-0.1.dist-info/METADATA", "\n".join(headers) + "\n")
    return path


def _check(project: CopierProject, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run the generated check as the release workflow does.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The captured result; the caller asserts on its exit status.
    """
    uv = shutil.which("uv")
    assert uv is not None, "expected uv to be available for generated projects"
    command = [uv, "run", "--only-group", "dev", "python"]
    command += ["scripts/check_package_metadata.py", *arguments]
    return subprocess.run(
        command,
        cwd=project.path,
        check=False,
        capture_output=True,
        text=True,
        timeout=600,
    )


@pytest.mark.parametrize("use_rust", [False, True], ids=["pure", "rust"])
def test_generated_project_rejects_invalid_classifiers(
    copier: CopierFixture,
    tmp_path: Path,
    *,
    use_rust: bool,
) -> None:
    """Source and built metadata fail on ``Framework :: Falcon`` and pass when valid.

    Parameters
    ----------
    copier
        ``pytest-copier`` fixture used to render the template.
    tmp_path
        Temporary directory where the rendered project is created.
    use_rust
        Whether the rendered variant includes the optional Rust extension.
    """
    variant = "rust" if use_rust else "pure"
    project = render_project(
        tmp_path / f"classifiers-{variant}",
        copier,
        project_name=f"classifiers-{variant}",
        package_name=f"classifiers_{variant}",
        use_rust=use_rust,
    )

    omitted = _check(project, "source")
    assert omitted.returncode == 0, f"omitted classifiers must pass: {omitted.stderr}"

    _set_classifiers(project, VALID_CLASSIFIERS)
    valid = _check(project, "source")
    assert valid.returncode == 0, f"valid classifiers must pass: {valid.stderr}"

    _set_classifiers(project, [FALCON])
    invalid = _check(project, "source")
    assert invalid.returncode == 1, "an unknown classifier must fail the source check"
    assert f"unknown classifier '{FALCON}'" in invalid.stderr, (
        f"expected a diagnostic naming the classifier, got: {invalid.stderr}"
    )

    dist_dir = project.path / "dist"
    _write_wheel(dist_dir, VALID_CLASSIFIERS)
    built_valid = _check(project, "dist", "dist")
    assert built_valid.returncode == 0, f"valid wheel must pass: {built_valid.stderr}"

    _write_wheel(dist_dir, [*VALID_CLASSIFIERS, FALCON])
    built_invalid = _check(project, "dist", "dist")
    assert built_invalid.returncode == 1, "invalid built metadata must be rejected"
    assert FALCON in built_invalid.stderr, (
        f"expected the built-metadata diagnostic to name it: {built_invalid.stderr}"
    )


def _make(project: CopierProject, *targets: str) -> subprocess.CompletedProcess[str]:
    """Run generated Make targets in the rendered project.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The captured result; the caller asserts on its exit status.
    """
    make = shutil.which("make")
    assert make is not None, "expected make to be available for generated projects"
    return subprocess.run(
        [make, *targets],
        cwd=project.path,
        check=False,
        capture_output=True,
        text=True,
        timeout=600,
    )


def test_make_targets_report_every_problem_before_any_build(
    copier: CopierFixture,
    tmp_path: Path,
) -> None:
    """``make check-metadata`` and ``make lint`` report every bad classifier.

    The pure-Python variant builds with hatchling, which stops at the first
    unknown classifier. The check must therefore run from the dev group alone,
    and before any build in ``lint`` and in CI, so every problem is reported.

    Parameters
    ----------
    copier
        ``pytest-copier`` fixture used to render the template.
    tmp_path
        Temporary directory where the rendered project is created.
    """
    project = render_project(
        tmp_path / "classifiers-make",
        copier,
        project_name="classifiers-make",
        package_name="classifiers_make",
    )
    bogus = "Bogus :: Not A Classifier"
    _set_classifiers(project, [FALCON, bogus, FALCON])
    # ``lint`` discovers Python sources with Git, as in a real checkout.
    initialize_git_repository(project)
    expected = [
        f"unknown classifier '{FALCON}'",
        f"unknown classifier '{bogus}'",
        f"duplicate classifier '{FALCON}'",
    ]
    for target in ("check-metadata", "lint"):
        result = _make(project, target)
        assert result.returncode != 0, f"invalid classifiers must fail make {target}"
        missing = [item for item in expected if item not in result.stderr]
        assert not missing, f"make {target} omitted {missing}: {result.stderr}"

    workflow = yaml.safe_load(
        (project.path / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    )
    names = [step.get("name") for step in workflow["jobs"]["lint-test"]["steps"]]
    assert names.index("Check package metadata") < names.index("Install code"), (
        "expected CI to check classifiers before the project build"
    )


def test_documented_local_build_check_passes(
    copier: CopierFixture,
    tmp_path: Path,
) -> None:
    """The documented ``make build-release check-dist-metadata`` sequence works.

    It runs in a freshly rendered project with no preinstalled build frontend,
    and checks both the sdist and the wheel that the build produces.

    Parameters
    ----------
    copier
        ``pytest-copier`` fixture used to render the template.
    tmp_path
        Temporary directory where the rendered project is created.
    """
    project = render_project(
        tmp_path / "classifiers-build",
        copier,
        project_name="classifiers-build",
        package_name="classifiers_build",
    )
    _set_classifiers(project, VALID_CLASSIFIERS)
    result = _make(project, "build-release", "check-dist-metadata")
    assert result.returncode == 0, f"documented sequence failed: {result.stderr}"
    dist = project.path / "dist"
    built = sorted(
        path.suffix for path in [*dist.glob("*.whl"), *dist.glob("*.tar.gz")]
    )
    assert built == [".gz", ".whl"], f"expected one sdist and one wheel in {dist}"
    assert "Checked classifiers in 2 distribution(s): all valid." in result.stdout, (
        f"expected both distributions to be checked: {result.stdout}"
    )
