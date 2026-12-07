"""Prove the classifier-validation migration guide's examples are true.

``docs/migrating-to-classifier-validation.md`` shows Before and After
fragments and the exact diagnostics a maintainer will meet. Each example is
loaded from the published guide and checked against the template: the
dependency pin and Make targets must match what the template generates, and
each diagnostic must be what the shipped checker prints for the documented
input.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import tomllib

from tests.helpers.documented_examples import (
    DocumentedExample,
    DocumentedExampleError,
    load_examples,
    parse_examples,
)

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "migrating-to-classifier-validation.md"
SCRIPT = ROOT / "template" / "scripts" / "check_package_metadata.py"
EXAMPLES = load_examples(GUIDE)
# The template's release recipe before ``uv build``: both artefacts, built by a
# frontend that the generated dev group never declared.
PREVIOUS_BUILD_RELEASE = "\t$(UV_ENV) $(UV) run python -m build --sdist --wheel"


def _pin(package: str) -> str:
    """Return the exact ``package==version`` pin from the template's dev group."""
    text = (ROOT / "template" / "pyproject.toml.jinja").read_text(encoding="utf-8")
    match = re.search(rf'"({re.escape(package)}==[^"]+)"', text)
    assert match is not None, f"expected the template to pin {package}"
    return match.group(1)


def _example(identifier: str) -> DocumentedExample:
    """Return a published example, failing clearly if it is missing."""
    assert identifier in EXAMPLES, f"expected the guide to publish {identifier!r}"
    return EXAMPLES[identifier]


def _check(tmp_path: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run the template's checker with its pinned dependencies.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The captured result; the caller asserts on its exit status.
    """
    uv = shutil.which("uv")
    assert uv is not None, "expected uv to be available"
    command = [uv, "run", "--no-project"]
    for package in ("trove-classifiers", "cyclopts"):
        command += ["--with", _pin(package)]
    command += ["python", str(SCRIPT), *arguments]
    return subprocess.run(
        command, cwd=tmp_path, check=False, capture_output=True, text=True, timeout=600
    )


def _check_classifiers(
    tmp_path: Path, classifiers: list[str]
) -> subprocess.CompletedProcess[str]:
    """Run the source check on a ``pyproject.toml`` declaring ``classifiers``.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The captured result.
    """
    listed = ", ".join(f'"{name}"' for name in classifiers)
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "pkg"\nclassifiers = [{listed}]\n', encoding="utf-8"
    )
    return _check(tmp_path, "source")


def _diagnostic(identifier: str) -> str:
    """Return a published diagnostic example as one line."""
    return _example(identifier).body.strip()


def test_dev_group_examples_match_the_template_pin() -> None:
    """The After dependency group carries the template's exact pin."""
    before = tomllib.loads(_example("dev-group-before").body)
    after = tomllib.loads(_example("dev-group-after").body)
    pin = _pin("trove-classifiers")
    message = "the Before group must not yet pin trove-classifiers"
    assert pin not in before["dependency-groups"]["dev"], message
    message = f"the After group must pin {pin}"
    assert pin in after["dependency-groups"]["dev"], message


def test_classifier_examples_fail_and_pass_with_the_documented_diagnostics(
    tmp_path: Path,
) -> None:
    """Before fails with the documented diagnostics; After passes."""
    before = tomllib.loads(_example("classifiers-before").body)["classifiers"]
    after = tomllib.loads(_example("classifiers-after").body)["classifiers"]

    failing = _check_classifiers(tmp_path, before)
    assert failing.returncode == 1, f"Before must fail: {failing.stderr}"
    for identifier in ("diagnostic-unknown", "diagnostic-duplicate"):
        expected = _diagnostic(identifier)
        assert expected in failing.stderr.splitlines(), (
            f"expected {expected!r} in {failing.stderr}"
        )

    passing = _check_classifiers(tmp_path, after)
    assert passing.returncode == 0, f"After must pass: {passing.stderr}"


def test_deprecated_diagnostic_is_what_the_checker_prints(tmp_path: Path) -> None:
    """The deprecated-classifier diagnostic names the published replacement."""
    expected = _diagnostic("diagnostic-deprecated")
    name = re.search(r"deprecated classifier '([^']+)'", expected)
    assert name is not None, "the example must quote a deprecated classifier"
    result = _check_classifiers(tmp_path, [name.group(1)])
    assert expected in result.stderr.splitlines(), f"got {result.stderr}"


def test_no_distributions_diagnostic_is_what_the_checker_prints(
    tmp_path: Path,
) -> None:
    """Checking an empty directory prints the published diagnostic."""
    (tmp_path / "dist").mkdir()
    result = _check(tmp_path, "dist", "dist")
    expected = _diagnostic("diagnostic-no-distributions")
    assert expected in result.stderr.splitlines(), f"got {result.stderr}"


def _make_lines(identifier: str) -> dict[str, str]:
    """Return a published Makefile example's lines, keyed by target or recipe."""
    lines: dict[str, str] = {}
    target = ""
    for line in _example(identifier).body.splitlines():
        if line.startswith("\t"):
            lines[f"{target} recipe"] = line
        else:
            target = line.split(":", 1)[0]
            lines[target] = line
    return lines


def test_makefile_after_example_matches_the_template() -> None:
    """Each After Makefile line appears in the template's generated Makefile."""
    template = (ROOT / "template" / "Makefile.jinja").read_text(encoding="utf-8")
    # Render the pure-Python variant's lines and drop help comments.
    rendered = re.sub(r"\{% if use_rust %\}.*?\{% endif %\}", "", template)
    lines = {line.split(" ##")[0].rstrip() for line in rendered.splitlines()}
    for line in _example("makefile-after").body.splitlines():
        assert line in lines, f"{line!r} is not in the template Makefile"


def test_makefile_before_example_differs_only_as_documented() -> None:
    """Before lacks only ``check-metadata`` and uses the undeclared frontend.

    Removing ``check-metadata`` from the After targets must give the Before
    targets exactly, and the Before release recipe must call
    ``python -m build``, which the generated dev group does not declare; that
    is why the template moved to ``uv build``.
    """
    before, after = _make_lines("makefile-before"), _make_lines("makefile-after")
    assert before.keys() == after.keys(), "Before and After must show the same lines"
    for target in ("all", "lint"):
        expected = after[target].replace(" check-metadata", "")
        assert before[target] == expected, (
            f"{target} must differ only by check-metadata"
        )
    recipe = before["build-release recipe"]
    assert recipe == PREVIOUS_BUILD_RELEASE, f"unexpected Before recipe {recipe!r}"
    pyproject = (ROOT / "template" / "pyproject.toml.jinja").read_text(encoding="utf-8")
    message = "the dev group must not declare the build frontend"
    assert '"build"' not in pyproject, message
    assert " build --out-dir" in after["build-release recipe"], "After uses uv build"


def test_every_published_example_is_tested() -> None:
    """The guide publishes exactly the examples these tests exercise."""
    tested = {
        "dev-group-before",
        "dev-group-after",
        "classifiers-before",
        "classifiers-after",
        "makefile-before",
        "makefile-after",
        "diagnostic-unknown",
        "diagnostic-deprecated",
        "diagnostic-duplicate",
        "diagnostic-no-distributions",
    }
    message = "every marked example needs a test, and every test an example"
    assert set(EXAMPLES) == tested, message


@pytest.mark.parametrize(
    ("text", "diagnostic"),
    [
        pytest.param("```text\nx\n```\n", "doc.md:1: fence is missing", id="unmarked"),
        pytest.param(
            "   ```text\nx\n   ```\n",
            "doc.md:1: fence is missing",
            id="unmarked-indented",
        ),
        pytest.param(
            "<!-- tested-example: a -->\n```text\nx\n",
            "doc.md:2: fence is not terminated",
            id="unterminated",
        ),
        pytest.param(
            "<!-- tested-example: a -->\nprose\n",
            "doc.md:1: marker is not followed by a fence",
            id="marker-without-fence",
        ),
        pytest.param(
            "<!-- tested-example: a -->\n",
            "doc.md:1: marker has no fence",
            id="marker-at-end",
        ),
        pytest.param(
            "<!-- tested-example:  -->\n```text\nx\n```\n",
            "doc.md:1: invalid tested-example identifier ''",
            id="missing-identifier",
        ),
        pytest.param(
            "<!-- tested-example: a -->\n```text\nx\n```\n"
            "<!-- tested-example: a -->\n```text\ny\n```\n",
            "doc.md:6: duplicate identifier 'a'",
            id="duplicate",
        ),
    ],
)
def test_loader_rejects_contract_breaches(text: str, diagnostic: str) -> None:
    """Each breach of the marker contract is reported with its location."""
    with pytest.raises(DocumentedExampleError, match=re.escape(diagnostic)):
        parse_examples("doc.md", text)


def test_loader_keeps_exact_bodies_across_blank_lines() -> None:
    """A blank line may separate a marker from its fence; bodies stay exact."""
    examples = parse_examples(
        "doc.md", "<!-- tested-example: a -->\n\n```toml\nx = 1\n\ny = 2\n```\n"
    )
    assert examples["a"].body == "x = 1\n\ny = 2\n", "the body must be exact"
    assert (examples["a"].language, examples["a"].line) == ("toml", 3), (
        "the example must keep its language and opening line"
    )
