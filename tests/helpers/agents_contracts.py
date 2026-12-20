"""Validate rendered AGENTS.md contracts against generated Makefiles.

This module contains assistant-guidance assertions for rendered projects.  It
uses ``tests.helpers.makefile_contracts`` to parse generated Makefiles so the
documented targets and command flags are checked against the actual recipes.
"""

from __future__ import annotations

import re

from tests.helpers.makefile_contracts import _parse_makefile_rules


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
        "Where a comment describes a requirement that types, ownership, "
        "encapsulation, validation, tests, or static analysis could enforce, "
        "prefer a proportionate enforcement mechanism.",
        "Every actionable `TODO`, `FIXME`, `HACK`, `XXX`, or equivalent marker "
        "must reference an open issue in the repository's issue tracker.",
        "An external issue reference does not replace a local tracking issue.",
        "Required diagnostic suppressions must carry a specific justification, "
        "not a spurious `TODO` or `FIXME`.",
        "Temporary suppressions must reference a local issue tracking their removal.",
        "Remove obsolete markers and retire resolved workarounds when the supported "
        "dependency and toolchain ranges permit.",
        "Reconcile closed or superseded local issues against the implementation.",
        "Do not expand an unrelated change merely to eliminate comments.",
        "Confirm that they comply with the comments and deferred-work policy.",
        "Pylint disables, type-checker ignores, and dead-code allowlists.",
    )
    for clause in required_clauses:
        assert clause in normalized, (
            f"expected generated AGENTS.md to include policy clause {clause!r}"
        )
    assert "## Comments and deferred work" in agents, (
        "expected generated AGENTS.md to include the deferred-work policy"
    )
    rust_suppression_policy = (
        "Apply the comments and deferred-work policy to every diagnostic "
        "suppression: give enduring exceptions a specific reason and link "
        "temporary exceptions to an open local issue.",
        'Use a narrowly scoped `#[allow(lint, reason = "...")]` only as a last '
        "resort when a verified toolchain or macro limitation prevents an "
        "expectation.",
    )
    for clause in rust_suppression_policy:
        assert (clause in normalized) is use_rust, (
            f"expected Rust-specific policy {clause!r} only in the extension variant"
        )


def _assert_agents_make_targets_mirror_makefile(
    *, agents: str, makefile: str, package_name: str, use_rust: bool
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
        package_name=package_name,
        use_rust=use_rust,
    )


def _assert_documented_command_flags(
    *,
    agents: str,
    makefile_rules: dict[str, list[str]],
    package_name: str,
    use_rust: bool,
) -> None:
    """Assert documented make command flags are present in parsed recipes."""
    command_contracts = {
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
    if use_rust:
        command_contracts.update(
            {
                "check-fmt": [
                    *command_contracts["check-fmt"],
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
                    *command_contracts["test"],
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
                    *command_contracts["audit"],
                    ("AGENTS.md", "cargo audit"),
                    ("Makefile", "$(MAKE) rust-audit"),
                ],
                "rust-audit": [
                    ("Makefile", "cd rust_extension"),
                    ("Makefile", ") audit"),
                ],
            }
        )
    for target, checks in command_contracts.items():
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
