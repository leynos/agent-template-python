"""Validate rendered AGENTS.md contracts against generated Makefiles.

This module contains assistant-guidance assertions for rendered projects.  It
uses ``tests.helpers.makefile_contracts`` to parse generated Makefiles so the
documented targets and command flags are checked against the actual recipes.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.helpers.generated_files import read_generated_text
from tests.helpers.makefile_contracts import _parse_makefile_rules

_ALLOW_EXCEPTION = (
    'Use a narrowly scoped `#[allow(lint, reason = "...")]` only as a last '
    "resort when a verified toolchain or macro limitation prevents an "
    "expectation."
)


def _assert_agents_contracts(agents: str, *, use_rust: bool) -> None:
    """Assert generated assistant guidance documents the testing contracts."""
    assert "meaningful, reviewer-useful contracts" in agents, (
        "expected generated AGENTS.md to require meaningful snapshot contracts"
    )
    assert "generic dumps" in agents, (
        "expected generated AGENTS.md to warn against generic snapshots"
    )
    assert "semantic assertions" in agents, (
        "expected generated AGENTS.md to pair snapshots with semantic assertions"
    )
    assert "normalize nondeterministic fields" in agents, (
        "expected generated AGENTS.md to require nondeterministic field redaction"
    )
    assert "brittle snapshots" in agents, (
        "expected generated AGENTS.md to warn against brittle snapshot churn"
    )
    _assert_comments_and_deferred_work_contract(agents, use_rust=use_rust)
    assert "Keep pytest tests in the top-level `tests/` tree" in agents, (
        "expected generated AGENTS.md to keep pytest discovery compatible with "
        "xdist-backed coverage"
    )


def _assert_comments_and_deferred_work_contract(agents: str, *, use_rust: bool) -> None:
    """Check complete normative clauses independently of line wrapping."""
    normalized = " ".join(agents.split())
    required_clauses = (
        "Refactor avoidable complexity rather than documenting it.",
        "Do not narrate the implementation or rationalize remediable deficiencies.",
        (
            "Where a comment describes a requirement that types, ownership, "
            "encapsulation, validation, tests, or static analysis could enforce, "
            "prefer a proportionate enforcement mechanism."
        ),
        (
            "Every actionable `TODO`, `FIXME`, `HACK`, `XXX`, or equivalent marker "
            "must reference an open issue in the repository's issue tracker."
        ),
        "An external issue reference does not replace a local tracking issue.",
        (
            "Required diagnostic suppressions must carry a specific justification, "
            "not a spurious `TODO` or `FIXME`."
        ),
        "Temporary suppressions must reference a local issue tracking their removal.",
        (
            "Remove obsolete markers and retire resolved workarounds when the supported "
            "dependency and toolchain ranges permit."
        ),
        "Reconcile closed or superseded local issues against the implementation.",
        "Do not expand an unrelated change merely to eliminate comments.",
    )
    review_clauses = (
        "Confirm that they comply with the comments and deferred-work policy.",
        "Pylint disables, type-checker ignores, and dead-code allowlists.",
    )
    policy = _section(agents, "Comments and deferred work")
    for clause in required_clauses:
        assert clause in policy, f"missing policy clause {clause!r}"
    for clause in review_clauses:
        assert clause in normalized, f"missing review clause {clause!r}"
    rust_suppression_policy = (
        (
            "Apply the comments and deferred-work policy to every diagnostic "
            "suppression: give enduring exceptions a specific reason and link "
            "temporary exceptions to an open local issue."
        ),
        _ALLOW_EXCEPTION,
    )
    for clause in rust_suppression_policy:
        assert (clause in normalized) is use_rust, (
            f"expected Rust-specific policy {clause!r} only in the extension variant"
        )


def _assert_agents_make_targets_mirror_makefile(
    *, agents: str, makefile: str, use_rust: bool
) -> None:
    """Assert AGENTS.md make target references match parsed Makefile commands."""
    documented_targets = _documented_make_targets(agents)
    makefile_rules = _parse_makefile_rules(makefile)
    makefile_targets = set(makefile_rules)
    missing_targets = sorted(documented_targets - makefile_targets)
    assert not missing_targets, (
        "expected every make target documented in generated AGENTS.md to exist "
        f"in the generated Makefile, missing: {missing_targets}"
    )
    required_documented_targets = {
        "audit",
        "check-fmt",
        "fmt",
        "lint",
        "markdownlint",
        "nixie",
        "spelling",
        "test",
        "typecheck",
    }
    missing_documented_targets = sorted(
        required_documented_targets - documented_targets
    )
    assert not missing_documented_targets, (
        "expected generated AGENTS.md to document the generated Makefile quality "
        f"gate targets, missing: {missing_documented_targets}"
    )
    _assert_documented_command_flags(
        agents=agents,
        makefile_rules=makefile_rules,
        use_rust=use_rust,
    )


_COMMON_COMMANDS = {
    "check-fmt": [
        ("AGENTS.md", "ruff format --check $(PYTHON_TARGETS)"),
        ("Makefile", "ruff format --check"),
    ],
    "lint-python": [
        ("AGENTS.md", "ruff check $(PYTHON_TARGETS)"),
        ("AGENTS.md", "interrogate --fail-under 100 $(PYTHON_TARGETS)"),
        ("Makefile", "ruff check"),
        ("Makefile", "interrogate --fail-under 100"),
    ],
    "typecheck": [
        ("AGENTS.md", "ty check $(PYTHON_TARGETS)"),
        ("Makefile", "ty check"),
    ],
    "audit": [
        ("AGENTS.md", "pip-audit"),
        ("Makefile", "pip-audit"),
    ],
    "spelling": [
        ("AGENTS.md", "make spelling"),
        ("Makefile", "gate --repository ."),
    ],
    "test": [
        ("AGENTS.md", "pytest -v -n $(PYTEST_XDIST_WORKERS)"),
        ("Makefile", "pytest -v -n auto"),
    ],
}

_RUST_COMMANDS = {
    "check-fmt": [
        (
            "AGENTS.md",
            "cargo fmt --manifest-path rust_extension/Cargo.toml",
        ),
        ("AGENTS.md", "--all -- --check"),
        ("Makefile", "fmt --manifest-path rust_extension/Cargo.toml"),
        ("Makefile", "--all -- --check"),
    ],
    "lint-rust": [
        ("AGENTS.md", "cargo doc --no-deps"),
        (
            "AGENTS.md",
            "cargo clippy --manifest-path rust_extension/Cargo.toml",
        ),
        ("AGENTS.md", "--all-targets --all-features -- -D warnings"),
        ("AGENTS.md", "whitaker --all -- --all-targets --all-features"),
        ("Makefile", "doc --no-deps"),
        ("Makefile", "clippy --manifest-path rust_extension/Cargo.toml"),
        ("Makefile", "--all-targets --all-features -- -D warnings"),
        ("Makefile", "--all -- --all-targets --all-features"),
    ],
    "test": [
        ("AGENTS.md", "nextest --version"),
        (
            "AGENTS.md",
            "cargo $(TEST_CMD) --manifest-path rust_extension/Cargo.toml",
        ),
        (
            "AGENTS.md",
            "cargo test --doc --manifest-path rust_extension/Cargo.toml",
        ),
        ("Makefile", "--manifest-path rust_extension/Cargo.toml"),
        ("Makefile", "--all-targets --all-features"),
        (
            "Makefile",
            "test --doc --manifest-path rust_extension/Cargo.toml",
        ),
    ],
    "audit": [
        ("AGENTS.md", "cargo audit"),
        ("Makefile", "$(MAKE) rust-audit"),
    ],
    "rust-audit": [
        ("Makefile", "cd rust_extension"),
        ("Makefile", ") audit"),
    ],
}


def _assert_documented_command_flags(
    *,
    agents: str,
    makefile_rules: dict[str, list[str]],
    use_rust: bool,
) -> None:
    """Assert documented make command flags are present in parsed recipes."""
    rust_checks = _RUST_COMMANDS.items() if use_rust else ()
    for target, checks in (*_COMMON_COMMANDS.items(), *rust_checks):
        assert target in makefile_rules, (
            "expected generated Makefile rules to include target "
            f"{target!r} from command_contracts"
        )
        commands = "\n".join(makefile_rules[target])
        for source, fragment in checks:
            haystack = agents if source == "AGENTS.md" else commands
            assert fragment in haystack, (
                f"expected generated {source} {target!r} command contract to "
                f"include {fragment!r}"
            )


def _documented_make_targets(agents: str) -> set[str]:
    """Return make targets referenced in rendered AGENTS.md guidance."""
    return set(re.findall(r"`make ([a-zA-Z][a-zA-Z_-]*)", agents))


def _section(document: str, title: str) -> str:
    """Extract a named level-two section independently of line wrapping."""
    _, heading, rest = document.partition(f"\n## {title}\n")
    assert heading, f"missing section: {title}"
    return " ".join(rest.split("\n## ", 1)[0].split())


def assert_related_guidance(project: Path, *, use_rust: bool) -> None:
    """Check that the developer guide and Python rules agree with AGENTS.md.

    Parameters
    ----------
    project
        Root of the rendered project.
    use_rust
        Whether the guide must include Rust diagnostic guidance.

    Raises
    ------
    AssertionError
        If the rendered guidance violates the policy or typing contracts.
    """
    guide = read_generated_text(project / "docs" / "developers-guide.md")
    policy = _section(guide, "Comments and deferred work")
    link = "(../AGENTS.md#comments-and-deferred-work)"
    assert link in policy, "developer guide must link to the policy"
    assert "Reuse open local issues" in policy, (
        "missing instruction to reuse open local issues"
    )
    assert "Temporary exceptions must reference an open local issue" in policy, (
        "temporary exceptions must reference an open local issue"
    )
    assert ("prefer item-scoped `#[expect]`" in policy) is use_rust, (
        "expect guidance must match the extension variant"
    )
    assert ("#[allow" in policy) is use_rust, (
        "allow guidance must match the extension variant"
    )
    if use_rust:
        assert _ALLOW_EXCEPTION in policy, "missing verified limitation for allow"

    rules = project / ".rules"
    general = read_generated_text(rules / "python-00.md")
    types = _section(general, "Python Typing Practices")
    assert "Use `cast()` only when the underlying invariant is established." in types, (
        "missing invariant requirement for cast"
    )
    tooling = _section(general, "Tooling and Runtime Practices")
    assert link in tooling, "tooling section must link to the policy"
    assert (
        "Use the narrowest supported rule and scope for necessary ignores." in tooling
    ), "missing narrow ignore requirement"
    documentation = _section(general, "Documentation")
    assert link in documentation, "documentation section must link to the policy"
    assert "enforce invariants through types, validation, or tests." in documentation, (
        "missing invariant enforcement guidance"
    )

    _assert_typing_advice(read_generated_text(rules / "python-typing.md"))


def _assert_typing_advice(typing: str) -> None:
    """Check the generic example and compatibility advice in the typing rules."""
    example = typing.partition("class Box[T = int]:")[2].split("```", 1)[0]
    constructor = example.split("default_box:", 1)[0].strip()
    assert constructor.splitlines() == [
        "def __init__(self, value: T | None = None) -> None:",
        "        self.value = value",
    ], "Box must preserve the supplied value without a runtime fallback"
    assert "type: ignore" not in example, "Box must not suppress type errors"
    advice = " ".join(typing.split())
    baseline = advice.find("configure Ruff for the supported Python baseline.")
    exception = advice.find("If Ruff still reports a false positive")
    assert baseline >= 0, "missing Ruff baseline guidance"
    assert exception >= 0, "missing Ruff false-positive guidance"
    assert baseline < exception, (
        "configure the Ruff baseline before suppressing diagnostics"
    )
    assert "link the local issue tracking its removal." in advice, (
        "missing removal issue requirement"
    )
