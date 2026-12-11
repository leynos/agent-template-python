"""Validate direct helper-module error handling and edge cases.

The tests in this module exercise support helpers without rendering a full
Copier project.  They keep helper fallibility contracts explicit by checking
``pytest.fail`` conversion paths, generated-file schema helpers, and tooling
contract assertions directly.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from tests.conftest import MINIMUM_ACT_VERSION, _parse_act_version
from tests.helpers.ci_contracts import (
    assert_contents_read_only,
    mdtablefix_install_version,
)
from tests.helpers.generated_files import (
    parse_toml_file,
    parse_yaml_mapping,
    read_generated_text,
    require_mapping,
    require_sequence,
)
from tests.helpers.rendering import read_generated_file
from tests.helpers.tooling_contracts import (
    assert_ci_coverage_action_contract,
    assert_common_make_targets,
    assert_coverage_main_workflow_contract,
)
from tests.utilities import docker_environment

if TYPE_CHECKING:
    from pytest_copier.plugin import CopierProject


REPO_ROOT = Path(__file__).resolve().parent.parent
_TEST_ACTION_SHA: str = "0" * 40
_DEPENDABOT_UPDATED_TEST_ACTION_SHA: str = "1" * 40


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("act version 0.2.84", (0, 2, 84)),
        ("act version v0.2.84", (0, 2, 84)),
    ],
)
def test_parse_act_version_accepts_supported_formats(
    output: str,
    expected: tuple[int, int, int],
) -> None:
    """Parse act version output used by the local preflight.

    Parameters
    ----------
    output
        Text emitted by ``act --version``.
    expected
        Semantic version tuple expected from the parser.

    Returns
    -------
    None
        The test passes when supported act version output formats parse to the
        expected tuple.
    """
    assert _parse_act_version(output) == expected, (
        f"expected act version parser to parse {output!r}"
    )


def test_parse_act_version_rejects_unexpected_output() -> None:
    """Reject act version output that does not contain a semantic version.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when unexpected output returns ``None`` so the preflight
        can skip optional act-backed tests with a clear reason.
    """
    assert _parse_act_version("unexpected act output") is None, (
        "expected act version parser to reject output without a semantic version"
    )


def test_old_act_version_is_below_minimum() -> None:
    """Compare stale act versions against the Node24-capable minimum.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when act ``0.2.80`` is detected as older than the
        minimum version required for Node24 action runtime support.
    """
    parsed_version = _parse_act_version("act version 0.2.80")

    assert parsed_version is not None, "expected parser to read stale act version"
    assert parsed_version < MINIMUM_ACT_VERSION, (
        "expected act 0.2.80 to be below the Node24-capable minimum"
    )


def test_docker_environment_removes_github_auth_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remove host GitHub credentials from act subprocess environments.

    Parameters
    ----------
    monkeypatch
        Pytest fixture used to install representative host GitHub token
        variables.

    Returns
    -------
    None
        The test passes when ``docker_environment`` removes GitHub auth tokens
        so stale host credentials cannot break public action clones in ``act``.
    """
    monkeypatch.setenv("GITHUB_TOKEN", "stale-token")
    monkeypatch.setenv("GH_TOKEN", "stale-token")

    env = docker_environment()

    assert "GITHUB_TOKEN" not in env, (
        "expected docker_environment to remove host GITHUB_TOKEN"
    )
    assert "GH_TOKEN" not in env, "expected docker_environment to remove host GH_TOKEN"


def test_read_generated_text_converts_os_errors(tmp_path: Path) -> None:
    """Convert generated-file read errors into pytest failures.

    Parameters
    ----------
    tmp_path
        Temporary directory used to build a missing file path for
        ``read_generated_text``.

    Returns
    -------
    None
        The test passes when ``read_generated_text`` raises
        ``pytest.fail.Exception`` with path context instead of propagating the
        raw ``FileNotFoundError`` from ``Path.read_text``.
    """
    missing_path = tmp_path / "nonexistent_generated.txt"

    with pytest.raises(pytest.fail.Exception, match="could not read generated file"):
        read_generated_text(missing_path)


def test_parse_toml_file_reports_decode_errors(tmp_path: Path) -> None:
    """Convert generated TOML decode errors into pytest failures.

    Parameters
    ----------
    tmp_path
        Temporary directory used to write invalid TOML content.

    Returns
    -------
    None
        The test passes when invalid TOML raises ``pytest.fail.Exception`` with
        generated-file context.
    """
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("[project\nname = 'broken'\n", encoding="utf-8")

    with pytest.raises(pytest.fail.Exception, match="could not parse generated TOML"):
        parse_toml_file(pyproject)


def test_parse_yaml_mapping_reports_invalid_yaml() -> None:
    """Convert generated YAML parser errors into pytest failures.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when invalid YAML raises ``pytest.fail.Exception`` with
        the supplied label.
    """
    with pytest.raises(pytest.fail.Exception, match="could not parse generated CI"):
        parse_yaml_mapping("jobs: [unterminated", "CI")


def test_parse_yaml_mapping_requires_mapping_root() -> None:
    """Reject generated YAML documents that do not parse to mappings.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when a sequence root raises ``pytest.fail.Exception``.
    """
    with pytest.raises(
        pytest.fail.Exception,
        match="expected generated CI workflow to parse as a mapping",
    ):
        parse_yaml_mapping("- lint\n- test\n", "CI workflow")


def test_generated_file_schema_helpers_require_expected_shapes() -> None:
    """Fail with schema-path context for wrong nested value shapes.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when mapping and sequence helpers accept valid values
        and fail on missing or incorrectly typed values.
    """
    mapping: dict[str, Any] = {
        "jobs": {"lint-test": {}},
        "steps": [{"name": "Check"}],
    }

    assert require_mapping(mapping, "jobs", "CI workflow") == {"lint-test": {}}, (
        "expected require_mapping(mapping, 'jobs', 'CI workflow') to return a "
        "jobs mapping containing lint-test"
    )
    assert require_sequence(mapping, "steps", "CI lint-test job") == [
        {"name": "Check"}
    ], (
        "expected require_sequence(mapping, 'steps', 'CI lint-test job') to "
        "return steps sequence [{'name': 'Check'}]"
    )

    with pytest.raises(
        pytest.fail.Exception,
        match="expected CI workflow to include mapping key 'jobs'",
    ):
        require_mapping({"jobs": []}, "jobs", "CI workflow")

    with pytest.raises(
        pytest.fail.Exception,
        match="expected CI lint-test job to include sequence key 'steps'",
    ):
        require_sequence({"steps": {}}, "steps", "CI lint-test job")


def test_read_generated_file_uses_shared_error_contract(tmp_path: Path) -> None:
    """Read rendered files through the shared generated-file helper contract.

    Parameters
    ----------
    tmp_path
        Temporary rendered-project stand-in used as the project root.

    Returns
    -------
    None
        The test passes when existing files are read and missing files raise
        ``pytest.fail.Exception`` instead of raw filesystem exceptions.
    """
    generated = tmp_path / "docs" / "users-guide.md"
    generated.parent.mkdir()
    generated.write_text("generated docs\n", encoding="utf-8")
    project = cast("CopierProject", tmp_path)

    assert read_generated_file(project, "docs/users-guide.md") == "generated docs\n", (
        "expected read_generated_file(project, 'docs/users-guide.md') to return "
        "the generated docs text"
    )
    with pytest.raises(pytest.fail.Exception, match="could not read generated file"):
        read_generated_file(project, "missing.md")


def test_common_make_targets_reports_missing_contracts() -> None:
    """Report missing shared Makefile targets through assertion messages.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when the shared target assertion accepts a complete
        Makefile fragment and rejects a fragment missing required targets.
    """
    assert_common_make_targets(
        "lint-python: build\n"
        "lint: lint-python\n"
        "audit: build\n"
        "TYPOS_CONFIG_BUILDER_VERSION ?= v0.1.3\n"
        "spelling:\n"
        "\tuv tool run --from "
        '"git+https://github.com/leynos/typos-config-builder.git@v0.1.3" '
        "typos-config-builder gate --repository .\n"
        "clean:\n"
        "\trm -rf .uv-cache .uv-tools\n"
    )

    with pytest.raises(AssertionError, match="Makefile should expose lint-python"):
        assert_common_make_targets("lint: lint-python\n")


def test_ci_coverage_action_contract_validates_pure_python_edges() -> None:
    """Validate pure-Python CI coverage action edge cases.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when a valid pure-Python workflow is accepted and a
        workflow with persistent checkout credentials is rejected.
    """
    assert_ci_coverage_action_contract(
        ci_workflow=_ci_workflow(
            persist_credentials="false",
            coverage_inputs="          artefact-name-suffix: helper-pkg\n",
        ),
        package_name="helper_pkg",
        use_rust=False,
    )

    with pytest.raises(
        AssertionError,
        match="expected CI checkout steps to disable credential persistence",
    ):
        assert_ci_coverage_action_contract(
            ci_workflow=_ci_workflow(
                persist_credentials="true",
                coverage_inputs="          artefact-name-suffix: helper-pkg\n",
            ),
            package_name="helper_pkg",
            use_rust=False,
        )


def test_ci_coverage_action_contract_validates_rust_manifest_edge() -> None:
    """Validate Rust CI coverage action cargo-manifest requirements.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when the Rust workflow requires the extension
        ``cargo-manifest`` input on the shared coverage action.
    """
    with pytest.raises(
        AssertionError,
        match="expected Rust variant to pass the extension manifest to coverage",
    ):
        assert_ci_coverage_action_contract(
            ci_workflow=_ci_workflow(
                persist_credentials="false",
                coverage_inputs="          artefact-name-suffix: helper-pkg\n",
            ),
            package_name="helper_pkg",
            use_rust=True,
        )

    assert_ci_coverage_action_contract(
        ci_workflow=_ci_workflow(
            persist_credentials="false",
            coverage_inputs=(
                "          artefact-name-suffix: helper-pkg\n"
                "          cargo-manifest: rust_extension/Cargo.toml\n"
                "          all-targets: 'true'\n          all-features: 'true'\n"
                "          doctests: 'true'\n"
            ),
        ),
        package_name="helper_pkg",
        use_rust=True,
    )

    with pytest.raises(
        AssertionError,
        match="expected Rust variant coverage to enable doctests",
    ):
        assert_ci_coverage_action_contract(
            ci_workflow=_ci_workflow(
                persist_credentials="false",
                coverage_inputs=(
                    "          artefact-name-suffix: helper-pkg\n"
                    "          cargo-manifest: rust_extension/Cargo.toml\n"
                    "          all-targets: 'true'\n          all-features: 'true'\n"
                ),
            ),
            package_name="helper_pkg",
            use_rust=True,
        )


def test_ci_coverage_action_contract_accepts_any_pinned_sha_rejects_branch_ref() -> (
    None
):
    """Validate the coverage action contract is SHA-value-agnostic but shape-strict.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when a workflow pinned to a different 40-hex commit
        SHA is accepted (Dependabot owns the SHA value) and a workflow
        pinned to a mutable branch ref is rejected.
    """
    workflow = _ci_workflow(
        persist_credentials="false",
        coverage_inputs="          artefact-name-suffix: helper-pkg\n",
    )

    dependabot_bumped_workflow = workflow.replace(
        _TEST_ACTION_SHA,
        _DEPENDABOT_UPDATED_TEST_ACTION_SHA,
    )
    assert_ci_coverage_action_contract(
        ci_workflow=dependabot_bumped_workflow,
        package_name="helper_pkg",
        use_rust=False,
    )

    branch_ref_workflow = workflow.replace(f"@{_TEST_ACTION_SHA}", "@main")
    with pytest.raises(
        AssertionError,
        match="expected CI to use the shared coverage action pinned to a 40-hex",
    ):
        assert_ci_coverage_action_contract(
            ci_workflow=branch_ref_workflow,
            package_name="helper_pkg",
            use_rust=False,
        )


def test_parent_makefile_help_target_lists_available_targets() -> None:
    """Validate the parent repository ``help`` target output.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when ``make help`` advertises the parent ``help`` and
        quality-gate targets.
    """
    result = subprocess.run(
        ["make", "help"],
        check=True,
        capture_output=True,
        cwd=REPO_ROOT,
        encoding="utf-8",
    )

    assert "Available targets:" in result.stdout, (
        "expected parent Makefile help target to print an available-targets header"
    )
    assert "help" in result.stdout, (
        "expected parent Makefile help target to list the help target"
    )
    for target in ["check-fmt", "lint", "typecheck", "test"]:
        assert target in result.stdout, (
            f"expected parent Makefile help target to list the {target} target"
        )


def test_parent_makefile_test_target_uses_requisite_pytest_command() -> None:
    """Validate the parent repository ``test`` target command contract.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when the parent Makefile exposes ``test`` as phony,
        checks for ``uvx``, and runs pytest through the resolved executable with
        the required template-test packages.
    """
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")

    phony = {
        name
        for line in re.findall(r"^\.PHONY:(.*)$", makefile, re.MULTILINE)
        for name in line.split()
    }
    gate_targets = {"help", "check-fmt", "fmt", "lint", "spelling", "test", "typecheck"}
    assert gate_targets <= phony, (
        "expected parent Makefile to mark documented gate targets as phony"
    )
    assert "check-fmt: ## Verify template test formatting" in makefile, (
        "expected parent Makefile to expose a documented check-fmt target"
    )
    assert "$(UV) ruff format --check tests/" in makefile, (
        "expected parent Makefile check-fmt target to run Ruff formatting checks"
    )
    lint_line = re.search(r"^lint:([^\n]*)$", makefile, re.MULTILINE)
    assert (
        lint_line is not None and "## Run template test lint checks" in lint_line[1]
    ), "expected parent Makefile to expose a documented lint target"
    assert "$(UV) ruff check tests/" in makefile, (
        "expected parent Makefile lint target to run Ruff checks"
    )
    assert "interrogate" in lint_line[1].split("##")[0].split(), (
        "expected parent Makefile lint target to enforce docstring coverage"
    )
    assert "typecheck: ## Run template test type checks" in makefile, (
        "expected parent Makefile to expose a documented typecheck target"
    )
    assert (
        "$(UV) --with hypothesis --with pytest --with pytest-copier --with pyyaml --with syrupy "
        "--with make-parser ty@0.0.56 check tests/" in makefile
    ), (
        "expected parent Makefile typecheck target to run pinned ty with test dependencies"
    )
    assert "test: ## Run template tests" in makefile, (
        "expected parent Makefile to expose a documented test target"
    )
    assert "UV := $(shell command -v uvx 2>/dev/null)" in makefile, (
        "expected parent Makefile to resolve uvx before running tests"
    )
    assert "uvx is required to run template tests" in makefile, (
        "expected parent Makefile to fail early with a uvx installation message"
    )
    assert "WITH_ACT ?= 0" in makefile, (
        "expected parent Makefile to default act validation off"
    )
    assert "RUN_ACT_VALIDATION=1" in makefile, (
        "expected parent Makefile to map WITH_ACT to act validation"
    )
    assert (
        "$(ACT_TEST_ENV) $(UV) --with hypothesis --with pytest-copier --with pytest-xdist==3.8.0 "
        "--with pyyaml --with syrupy --with make-parser pytest "
        "-n $(PYTEST_XDIST_WORKERS) --dist loadgroup tests/" in makefile
    ), (
        "expected parent Makefile test target to run pytest under xdist through $(UV) "
        "with Hypothesis, pytest-copier, pyyaml, syrupy, make-parser, and act environment wiring"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="requires a POSIX shell shim")
def test_parent_makefile_typecheck_invokes_pinned_ty(tmp_path: Path) -> None:
    """Validate the parent ``make typecheck`` boundary runs pinned ty.

    Parameters
    ----------
    tmp_path : Path
        Temporary directory holding the fake ``uvx`` shim and its capture
        file.

    Returns
    -------
    None
        The test passes when ``make typecheck`` resolves ``uvx`` from PATH
        and invokes it with the pinned ``ty@0.0.56`` tool and the ``check``
        subcommand.
    """
    capture = tmp_path / "uvx-args.txt"
    shim = tmp_path / "uvx"
    shim.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {shlex.quote(str(capture))}\n",
        encoding="utf-8",
    )
    shim.chmod(0o755)
    environment = os.environ.copy()
    environment["PATH"] = f"{tmp_path}{os.pathsep}{environment['PATH']}"

    make_executable = shutil.which("make")
    assert make_executable is not None, "expected make to be available on PATH"

    result = subprocess.run(
        [make_executable, "typecheck"],
        cwd=REPO_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, (
        "expected make typecheck to succeed with the fake uvx shim: "
        f"{result.stdout}\n{result.stderr}"
    )
    invocation = capture.read_text(encoding="utf-8").splitlines()
    assert "ty@0.0.56" in invocation, (
        "expected make typecheck to invoke the pinned ty version through uvx"
    )
    assert "check" in invocation, (
        "expected make typecheck to run the ty check subcommand"
    )


def _coverage_main_workflow(*, guard: str, rust_setup: str = "") -> str:
    """Return a minimal generated coverage-main workflow for contract tests."""
    return f"""\
name: Coverage (main)
on:
  push:
    branches: [main]
  workflow_dispatch:
jobs:
  coverage-upload:
    permissions:
      contents: read
    steps:
{rust_setup}\
      - name: Generate coverage
        uses: leynos/shared-actions/.github/actions/generate-coverage@{_TEST_ACTION_SHA}
        with:
          output-path: coverage.xml
          format: cobertura
          artefact-name-suffix: helper-pkg
          publish-artefact: ${{{{ env.ACT != 'true' }}}}
          with-ratchet: 'true'
      - name: Upload coverage data to CodeScene
        if: {guard}
        uses: leynos/shared-actions/.github/actions/upload-codescene-coverage@{_TEST_ACTION_SHA}
        with:
          format: cobertura
          path: coverage.xml
"""


def test_coverage_main_workflow_contract_validates_guarded_upload() -> None:
    """Validate the push-to-main coverage upload workflow contract.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when a guarded pure-Python coverage-main workflow is
        accepted and an unguarded upload is rejected.
    """
    assert_coverage_main_workflow_contract(
        coverage_main_workflow=_coverage_main_workflow(
            guard="env.CS_ACCESS_TOKEN != ''"
        ),
        package_name="helper_pkg",
        use_rust=False,
    )

    with pytest.raises(
        AssertionError,
        match="expected the CodeScene upload to skip when the access token is absent",
    ):
        assert_coverage_main_workflow_contract(
            coverage_main_workflow=_coverage_main_workflow(guard="always()"),
            package_name="helper_pkg",
            use_rust=False,
        )


def test_coverage_main_workflow_contract_requires_rust_setup() -> None:
    """Validate the Rust variant coverage-main workflow contract.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when a Rust coverage-main workflow that omits Rust
        setup and the extension manifest is rejected.
    """
    with pytest.raises(
        AssertionError,
        match="expected Rust variant coverage-main to pass the extension manifest",
    ):
        assert_coverage_main_workflow_contract(
            coverage_main_workflow=_coverage_main_workflow(
                guard="env.CS_ACCESS_TOKEN != ''"
            ),
            package_name="helper_pkg",
            use_rust=True,
        )

    rust_setup = (
        "      - name: Set up Rust\n"
        "        uses: leynos/shared-actions/.github/actions/setup-rust"
        f"@{_TEST_ACTION_SHA}\n"
    )
    rust_manifest = "          cargo-manifest: rust_extension/Cargo.toml\n"
    rust_scope = (
        "          all-targets: 'true'\n          all-features: 'true'\n"
        "          doctests: 'true'\n"
    )
    workflow = _coverage_main_workflow(
        guard="env.CS_ACCESS_TOKEN != ''", rust_setup=rust_setup
    ).replace(
        "          with-ratchet: 'true'\n",
        "          with-ratchet: 'true'\n" + rust_manifest + rust_scope,
    )
    assert_coverage_main_workflow_contract(
        coverage_main_workflow=workflow,
        package_name="helper_pkg",
        use_rust=True,
    )


def test_coverage_main_workflow_contract_accepts_any_pinned_sha_rejects_branch_ref() -> (
    None
):
    """Validate the coverage-main contract is SHA-value-agnostic but shape-strict.

    Parameters
    ----------
    None
        This test does not use pytest fixtures.

    Returns
    -------
    None
        The test passes when a coverage-main workflow pinned to a different
        40-hex commit SHA is accepted (Dependabot owns the SHA value) and a
        workflow pinned to a mutable branch ref is rejected.
    """
    workflow = _coverage_main_workflow(guard="env.CS_ACCESS_TOKEN != ''")

    dependabot_bumped_workflow = workflow.replace(
        _TEST_ACTION_SHA,
        _DEPENDABOT_UPDATED_TEST_ACTION_SHA,
    )
    assert_coverage_main_workflow_contract(
        coverage_main_workflow=dependabot_bumped_workflow,
        package_name="helper_pkg",
        use_rust=False,
    )

    branch_ref_workflow = workflow.replace(
        f"generate-coverage@{_TEST_ACTION_SHA}",
        "generate-coverage@main",
    )
    with pytest.raises(
        AssertionError,
        match="expected coverage-main to use the shared coverage action pinned "
        "to a 40-hex",
    ):
        assert_coverage_main_workflow_contract(
            coverage_main_workflow=branch_ref_workflow,
            package_name="helper_pkg",
            use_rust=False,
        )

    upload_branch_ref_workflow = workflow.replace(
        f"upload-codescene-coverage@{_TEST_ACTION_SHA}",
        "upload-codescene-coverage@main",
    )
    with pytest.raises(
        AssertionError,
        match="expected coverage-main to use the shared upload action pinned "
        "to a 40-hex",
    ):
        assert_coverage_main_workflow_contract(
            coverage_main_workflow=upload_branch_ref_workflow,
            package_name="helper_pkg",
            use_rust=False,
        )


def _ci_workflow(*, persist_credentials: str, coverage_inputs: str) -> str:
    """Return a minimal generated CI workflow for coverage-contract tests."""
    return f"""\
name: CI
jobs:
  lint-test:
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: {persist_credentials}
      - name: Test and Measure Coverage
        if: ${{{{ github.event_name == 'pull_request' }}}}
        uses: leynos/shared-actions/.github/actions/generate-coverage@{_TEST_ACTION_SHA}
        with:
          output-path: coverage.xml
          format: cobertura
          publish-artefact: ${{{{ env.ACT != 'true' }}}}
          with-ratchet: 'true'
{coverage_inputs}\
"""


_MDTABLEFIX_ACTION = (
    "leynos/shared-actions/.github/actions/install-mdtablefix@" + "a" * 40
)


def _install_workflow(*versions: str | None) -> str:
    """Build a workflow text with one mdtablefix install step per version."""
    steps = []
    for version in versions:
        step = f"      - uses: {_MDTABLEFIX_ACTION}\n"
        if version is not None:
            step += f"        with:\n          version: '{version}'\n"
        steps.append(step)
    return "jobs:\n  build:\n    steps:\n" + "".join(steps)


def test_mdtablefix_install_version_reads_the_parsed_input() -> None:
    """A single install step yields its version whatever the quoting."""
    assert mdtablefix_install_version(_install_workflow("0.6.1"), "fixture") == "0.6.1"


@pytest.mark.parametrize(
    "workflow",
    [
        pytest.param(_install_workflow(None), id="missing-version"),
        pytest.param(_install_workflow(""), id="empty-version"),
        pytest.param(_install_workflow("0.6.1", "0.6.1"), id="duplicate-install"),
        pytest.param("jobs:\n  build:\n    steps: []\n", id="no-install"),
    ],
)
def test_mdtablefix_install_version_rejects_unusable_installs(workflow: str) -> None:
    """Missing, empty and duplicate installs fail rather than compare equal."""
    with pytest.raises(AssertionError):
        mdtablefix_install_version(workflow, "fixture")


@pytest.mark.parametrize(
    ("permissions", "holds"),
    [
        ("permissions:\n  contents: read\n", True),
        ("permissions:\n  contents: write\n", False),
        ("permissions:\n  contents: read\n  actions: write\n", False),
        ("", False),
    ],
)
def test_assert_contents_read_only_checks_the_parsed_mapping(
    permissions: str, holds: bool
) -> None:
    """Only a top-level permissions mapping of contents: read is accepted."""
    workflow = permissions + "jobs: {}\n"
    if holds:
        assert_contents_read_only(workflow, "fixture")
    else:
        with pytest.raises(AssertionError):
            assert_contents_read_only(workflow, "fixture")


class _CollectedItems:
    """Pytest plugin that keeps the items a collection run produced."""

    def __init__(self) -> None:
        """Start with no collected items."""
        self.items: list[pytest.Item] = []

    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        """Record the collected items.

        Parameters
        ----------
        items : list[pytest.Item]
            The items pytest collected, before any later plugin reorders them.
        """
        self.items = list(items)


def test_every_collected_act_test_runs_in_the_act_xdist_group() -> None:
    """Keep act-backed tests together on one xdist worker.

    act binds a fixed artefact-server port and the Docker daemon names its
    containers deterministically, so two act runs on parallel workers collide
    (runs 48776626154 and 48779492375). ``make test`` runs under
    ``--dist loadgroup``, which honours ``xdist_group`` marks, so every
    collected test marked ``act`` must also carry ``xdist_group("act")``. The
    check reads the markers of the collected items, so it sees marks applied by
    parametrization, class or module as well as direct decorators.

    Returns
    -------
    None
        The test passes when each collected ``act`` item carries an
        ``xdist_group`` mark whose only argument is ``"act"``, and at least one
        act item is collected.
    """
    collected = _CollectedItems()

    exit_code = pytest.main(
        [
            "--collect-only",
            "--quiet",
            "-p",
            "no:cacheprovider",
            str(Path(__file__).parent / "test_github_actions_integration.py"),
        ],
        plugins=[collected],
    )

    act_items = [item for item in collected.items if item.get_closest_marker("act")]
    ungrouped = [
        item.nodeid
        for item in act_items
        if [mark.args for mark in item.iter_markers("xdist_group")] != [("act",)]
    ]
    assert exit_code == pytest.ExitCode.OK, (
        f"expected the act test module to collect cleanly, got {exit_code!r}"
    )
    assert act_items, "expected at least one collected act-marked test to guard"
    assert not ungrouped, (
        f"expected every act-marked test to carry xdist_group('act'), missing on {ungrouped}"
    )


def _expanded_make_test_command(tmp_path: Path, workers: str | None) -> str:
    """Return the command ``make -n test`` would run, with a stub ``uvx``.

    Parameters
    ----------
    tmp_path : Path
        Directory that holds the stub ``uvx`` the Makefile resolves.
    workers : str | None
        The ``PYTEST_XDIST_WORKERS`` value to pass on the make command line,
        or ``None`` to leave the Makefile default.

    Returns
    -------
    str
        The standard output of ``make -n test``, which prints the recipe
        without running it.
    """
    shim = tmp_path / "uvx"
    shim.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    shim.chmod(0o755)
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTEST_XDIST_WORKERS", "WITH_ACT"}
    }
    environment["PATH"] = f"{tmp_path}{os.pathsep}{environment['PATH']}"
    make_executable = shutil.which("make")
    assert make_executable is not None, "expected make to be available on PATH"
    arguments = [make_executable, "-n", "test"]
    if workers is not None:
        arguments.append(f"PYTEST_XDIST_WORKERS={workers}")

    result = subprocess.run(
        arguments,
        cwd=REPO_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, (
        f"expected make -n test to succeed: {result.stdout}\n{result.stderr}"
    )
    return result.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="requires a POSIX shell shim")
@pytest.mark.parametrize(
    ("workers", "expected"),
    [
        (None, "pytest -n auto --dist loadgroup tests/"),
        ("0", "pytest -n 0 --dist loadgroup tests/"),
        ("2", "pytest -n 2 --dist loadgroup tests/"),
    ],
)
def test_make_test_expands_the_xdist_worker_count(
    tmp_path: Path, workers: str | None, expected: str
) -> None:
    """Expand ``make test`` to the worker count the caller chose.

    Parameters
    ----------
    tmp_path : Path
        Directory that holds the stub ``uvx``.
    workers : str | None
        The ``PYTEST_XDIST_WORKERS`` override, or ``None`` for the default.
    expected : str
        The pytest tail the expanded recipe must contain.

    Returns
    -------
    None
        The test passes when the default is ``auto``, ``0`` selects a serial
        run, and any other value reaches ``-n`` unchanged, each with
        ``pytest-xdist`` installed and ``--dist loadgroup`` kept.
    """
    command = _expanded_make_test_command(tmp_path, workers)

    assert "--with pytest-xdist==3.8.0" in command, (
        f"expected the expanded make test command to install pytest-xdist: {command}"
    )
    assert expected in command, (
        f"expected the expanded make test command to contain {expected!r}: {command}"
    )


def test_pytest_ini_registers_the_xdist_group_marker() -> None:
    """Register ``xdist_group`` so serial runs accept the mark.

    ``make test-act`` runs without pytest-xdist, which would otherwise leave
    the mark unregistered and fail under ``--strict-markers``.

    Returns
    -------
    None
        The test passes when ``pytest.ini`` declares the marker.
    """
    config = (Path(__file__).parent.parent / "pytest.ini").read_text(encoding="utf-8")

    assert "xdist_group:" in config, (
        "expected pytest.ini to register the xdist_group marker for serial runs"
    )
