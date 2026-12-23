"""Exercise guidance contracts with isolated changes to rendered Markdown."""

from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader

from tests.helpers.agents_contracts import (
    _assert_comments_and_deferred_work_contract,
    assert_related_guidance,
)


@pytest.fixture
def guidance(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Path, bool]:
    """Render only the documents consumed by the guidance contracts.

    Parameters
    ----------
    request
        Indirect pytest parameter selecting the Rust extension.
    tmp_path
        Temporary root for the rendered documents.

    Returns
    -------
    tuple[Path, bool]
        Document root and extension flag.
    """
    rust = request.param
    templates = Path(__file__).parents[1] / "template"
    env = Environment(loader=FileSystemLoader(templates))
    for name in (
        "AGENTS.md.jinja",
        "docs/developers-guide.md.jinja",
        ".rules/python-00.md",
        ".rules/python-typing.md",
    ):
        output = tmp_path / name.removesuffix(".jinja")
        output.parent.mkdir(exist_ok=True)
        text = env.get_template(name).render(use_rust=rust, python_version="3.12")
        output.write_text(text, encoding="utf-8")
    return tmp_path, rust


@pytest.mark.parametrize("guidance", [False, True], indirect=True)
def test_guidance_variant(guidance: tuple[Path, bool]) -> None:
    """Both contracts accept only the selected extension variant."""
    project, rust = guidance
    agents = (project / "AGENTS.md").read_text(encoding="utf-8")
    _assert_comments_and_deferred_work_contract(agents, use_rust=rust)
    assert_related_guidance(project, use_rust=rust)
    with pytest.raises(AssertionError, match="Rust-specific policy"):
        _assert_comments_and_deferred_work_contract(agents, use_rust=not rust)
    with pytest.raises(AssertionError):
        assert_related_guidance(project, use_rust=not rust)


@pytest.mark.parametrize("guidance", [False, True], indirect=True)
def test_policy_heading_required(guidance: tuple[Path, bool]) -> None:
    """Policy text outside the named section cannot satisfy the contract."""
    project, rust = guidance
    agents = (project / "AGENTS.md").read_text(encoding="utf-8")
    misplaced = agents.replace("## Comments and deferred work", "## Other")
    with pytest.raises(
        AssertionError, match="missing section: Comments and deferred work"
    ):
        _assert_comments_and_deferred_work_contract(misplaced, use_rust=rust)


@pytest.mark.parametrize("guidance", [False, True], indirect=True)
def test_runtime_fallback_rejected(guidance: tuple[Path, bool]) -> None:
    """A runtime fallback is invalid even without a type checker ignore."""
    project, rust = guidance
    path = project / ".rules/python-typing.md"
    text = path.read_text(encoding="utf-8").replace(
        "self.value = value", "self.value = value if value is not None else int()"
    )
    path.write_text(text, encoding="utf-8")
    with pytest.raises(AssertionError, match="runtime fallback"):
        assert_related_guidance(project, use_rust=rust)


@pytest.mark.parametrize("guidance", [True], indirect=True)
def test_broader_allow_rejected(guidance: tuple[Path, bool]) -> None:
    """A possible limitation does not justify replacing an expectation."""
    project, _ = guidance
    agents = (project / "AGENTS.md").read_text(encoding="utf-8")
    weakened = agents.replace("verified toolchain", "possible toolchain")
    with pytest.raises(AssertionError, match="Rust-specific policy"):
        _assert_comments_and_deferred_work_contract(weakened, use_rust=True)
    guide = project / "docs/developers-guide.md"
    text = guide.read_text(encoding="utf-8")
    guide.write_text(
        text.replace("verified toolchain", "possible toolchain"), encoding="utf-8"
    )
    with pytest.raises(AssertionError):
        assert_related_guidance(project, use_rust=True)


@pytest.mark.parametrize("guidance", [False, True], indirect=True)
def test_policy_clause_required(guidance: tuple[Path, bool]) -> None:
    """A heading alone cannot compensate for a deleted policy requirement."""
    project, rust = guidance
    agents = (project / "AGENTS.md").read_text(encoding="utf-8")
    clause = "Refactor avoidable complexity rather than documenting it."
    assert clause in agents, "missing policy clause before mutation"
    with pytest.raises(AssertionError, match="missing policy clause"):
        _assert_comments_and_deferred_work_contract(
            agents.replace(clause, ""), use_rust=rust
        )


@pytest.mark.parametrize("guidance", [False, True], indirect=True)
def test_misplaced_ignore_rule_rejected(guidance: tuple[Path, bool]) -> None:
    """The ignore rule must appear under tooling even if repeated elsewhere."""
    project, rust = guidance
    path = project / ".rules/python-00.md"
    text = path.read_text(encoding="utf-8")
    clause = "Use the narrowest supported rule and scope for necessary ignores."
    assert clause in text, "missing ignore rule before mutation"
    path.write_text(text.replace(clause, "") + "\n" + clause, encoding="utf-8")
    with pytest.raises(AssertionError):
        assert_related_guidance(project, use_rust=rust)


@pytest.mark.parametrize("guidance", [False], indirect=True)
@pytest.mark.parametrize(
    ("phrase", "message"),
    [
        ("configure Ruff", "missing Ruff baseline guidance"),
        ("If Ruff still reports", "missing Ruff false-positive guidance"),
    ],
)
def test_missing_ruff_guidance(
    guidance: tuple[Path, bool], phrase: str, message: str
) -> None:
    """Missing clauses must fail as contract assertions before ordering checks."""
    project, rust = guidance
    path = project / ".rules/python-typing.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace(phrase, ""), encoding="utf-8")
    with pytest.raises(AssertionError, match=message):
        assert_related_guidance(project, use_rust=rust)
