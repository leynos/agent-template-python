"""Validate the generated GitHub Actions workflow through act.

This module renders template variants, initializes them as temporary Git
repositories, and runs the generated CI workflow locally with ``act``.  It is a
black-box integration check for the workflow contract: generated projects should
use the shared coverage action, exercise Python tests, and exercise Rust checks
when the Rust extension is enabled.

The tests are marked ``act`` and depend on the ``act_ready`` fixture from
``tests.conftest``.  They are skipped by default unless local workflow
validation is explicitly enabled and a Docker-compatible runtime is available.

Examples
--------
Run the act-backed workflow checks when local prerequisites are installed::

    RUN_ACT_VALIDATION=1 python -m pytest -m act -v

Run this module's collection without enabling act validation::

    python -m pytest tests/test_github_actions_integration.py -v
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pytest_copier.plugin import CopierFixture, CopierProject

from tests.utilities import container_daemon_socket, docker_environment

EVENT = Path(__file__).parent / "fixtures" / "pull_request.event.json"
ACT_IMAGE = "ubuntu-latest=catthehacker/ubuntu:act-latest"
GENERATE_COVERAGE_STEP = "Test and Measure Coverage"


def prepare_git_repository(project: CopierProject) -> None:
    """Initialize a rendered project as a Git repository for act.

    Parameters
    ----------
    project
        Rendered ``pytest-copier`` project that should be committed before act
        runs the pull-request workflow.

    Returns
    -------
    None
        The helper returns after creating the initial commit.

    Raises
    ------
    subprocess.CalledProcessError
        Raised if any Git setup command fails.

    Examples
    --------
    Prepare a generated project before calling ``run_act``::

        prepare_git_repository(project)
    """
    commands = [
        ["git", "init"],
        ["git", "config", "user.email", "act@example.invalid"],
        ["git", "config", "user.name", "Act Validation"],
        ["git", "add", "."],
        ["git", "commit", "-m", "Initial template render"],
    ]
    for command in commands:
        subprocess.run(command, cwd=project.path, check=True, capture_output=True)


COVERAGE_JOB_STEPS = (
    "Check out repository",
    "Set up Python",
    "Install uv",
    "Set up Rust",
    "Install code",
    GENERATE_COVERAGE_STEP,
)
STEP_HEADER = re.compile(r"^ {6}- name: (?P<name>.+?)\s*$")


def trim_ci_workflow(workflow: str) -> str:
    """Reduce a rendered CI workflow to the steps the coverage job needs.

    The outer ``make test`` already renders each variant and runs its formatting,
    lint, type-check and test targets once (``make all``); the dependency audit
    and Markdown lint run in the rendered project's own CI on GitHub.  A real
    act run only has to prove that the shared coverage action's inputs and
    outputs work end to end (it does not verify every output), so the tool
    installation, lint and audit steps are dropped.

    Parameters
    ----------
    workflow
        Rendered ``ci.yml`` text.

    Returns
    -------
    str
        The workflow with every step outside ``COVERAGE_JOB_STEPS`` removed.
        Text without step headers is returned unchanged.

    Raises
    ------
    AssertionError
        Raised when a step the coverage job needs is missing, which means the
        template renamed it and this list must follow.

    Examples
    --------
    Keep only the coverage steps before running act::

        trimmed = trim_ci_workflow(ci_yml.read_text(encoding="utf-8"))
    """
    kept: list[str] = []
    seen: set[str] = set()
    keep_block = True
    for line in workflow.splitlines(keepends=True):
        header = STEP_HEADER.match(line)
        if header:
            name = header.group("name").strip("'\"")
            seen.add(name)
            keep_block = name in COVERAGE_JOB_STEPS
        if keep_block:
            kept.append(line)
    if not seen:
        return workflow
    missing = [name for name in COVERAGE_JOB_STEPS if name not in seen]
    required = [name for name in missing if name != "Set up Rust"]
    assert not required, f"rendered ci.yml lacks coverage-job steps: {required}"
    return "".join(kept)


def free_tcp_port() -> int:
    """Return a TCP port on 127.0.0.1 that was free a moment ago.

    act's artefact server defaults to port 34567, so two act runs on parallel
    xdist workers cannot both bind it. Binding port 0 lets the kernel pick a
    free port, which ``run_act`` then passes to act explicitly. The port is
    released before act binds it, so another process could in principle take it
    in between; the window is a few milliseconds.

    Returns
    -------
    int
        A port number the kernel chose for the loopback interface.

    Raises
    ------
    OSError
        Raised when the loopback interface refuses the bind.

    Examples
    --------
    Pick a port for one act run::

        port = free_tcp_port()
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def uniquify_workflow_name(workflow: str) -> str:
    """Give a rendered workflow a name no other act run shares.

    act names its job container ``act-<workflow name>-<job name>`` followed by
    a hash of that string, and derives the container's volumes from it. Every
    test renders the same ``ci.yml`` and runs the same job, so concurrent runs
    would ask Docker for one container name. Suffixing the top-level ``name:``
    with a random token makes the name, and so the hash, unique per run.

    Parameters
    ----------
    workflow
        Rendered ``ci.yml`` text with a top-level ``name:`` key.

    Returns
    -------
    str
        The workflow with ``name:`` suffixed by ``-<random token>``.

    Raises
    ------
    AssertionError
        Raised when the workflow has no top-level ``name:`` line, because act
        would then name the container after the file instead.

    Examples
    --------
    Make a rendered workflow's container names unique before running act::

        unique = uniquify_workflow_name(ci_yml.read_text(encoding="utf-8"))
    """
    token = uuid.uuid4().hex[:8]
    renamed, count = re.subn(
        r"^name:[ \t]*(?P<name>.*?)[ \t]*$",
        lambda match: f"name: {match.group('name')} {token}",
        workflow,
        count=1,
        flags=re.MULTILINE,
    )
    assert count == 1, "rendered ci.yml lacks a top-level name: line"
    return renamed


UNIQUE_WORKFLOW_NAME = re.compile(r"^name:.* [0-9a-f]{8}[ \\t]*$", re.MULTILINE)


def require_unique_workflow_name(project: CopierProject) -> None:
    """Refuse to run act on a rendered workflow whose name is shared.

    act derives the job container name from the workflow name, so a caller
    that forgets ``uniquify_workflow_name`` would silently reintroduce the
    container-name collision. A project without a rendered ``ci.yml`` is not
    checked.

    Parameters
    ----------
    project
        Rendered project whose ``.github/workflows/ci.yml`` act will run.

    Raises
    ------
    AssertionError
        Raised when ``ci.yml`` exists and its top-level name has no random
        suffix from ``uniquify_workflow_name``.

    Examples
    --------
    Check before launching act::

        require_unique_workflow_name(project)
    """
    workflow = project.path / ".github" / "workflows" / "ci.yml"
    if not workflow.is_file():
        return
    assert UNIQUE_WORKFLOW_NAME.search(workflow.read_text(encoding="utf-8")), (
        "ci.yml has a shared workflow name; call uniquify_workflow_name first"
    )


def act_isolation_flags(cache_dir: Path) -> list[str]:
    """Return the act flags that keep parallel runs from sharing resources.

    The flags give one run its own artefact-server port on loopback, cache
    server path, action-clone directory and tool-cache directory. act mounts
    one named volume, ``act-toolcache``, at /opt/hostedtoolcache in every job
    container and offers no option to change it; two jobs running
    ``setup-python`` for one version would install into it at once and one
    would see a half-written standard library (``No module named 'uuid'``, run
    48956272569), so each run gets a subdirectory of it.

    Parameters
    ----------
    cache_dir
        Directory owned by this run for act's cache server and action clones.

    Returns
    -------
    list[str]
        Command-line arguments to splice into the act command.

    Raises
    ------
    OSError
        Raised if no loopback port can be bound.

    Examples
    --------
    Splice the flags into an act command::

        command = ["act", "pull_request", *act_isolation_flags(tmp_path / "act")]
    """
    tool_cache = f"/opt/hostedtoolcache/{uuid.uuid4().hex[:8]}"
    return [
        "--artifact-server-addr",
        "127.0.0.1",
        "--artifact-server-port",
        str(free_tcp_port()),
        "--cache-server-path",
        str(cache_dir),
        "--action-cache-path",
        str(cache_dir / "actions"),
        "--env",
        f"RUNNER_TOOL_CACHE={tool_cache}",
        "--env",
        f"AGENT_TOOLSDIRECTORY={tool_cache}",
    ]


def run_act(
    project: CopierProject,
    *,
    artifact_dir: Path,
    cache_dir: Path,
    dry_run: bool = False,
) -> tuple[int, str]:
    """Run the generated CI workflow through act.

    Parameters
    ----------
    project
        Rendered project whose ``.github/workflows/ci.yml`` file should be
        executed.
    artifact_dir
        Directory where act should write workflow artefacts.
    cache_dir
        Directory for act's cache server and its cloned actions. act defaults
        to one shared ``~/.cache/actcache`` database and one shared
        ``~/.cache/act`` clone directory, so concurrent runs would clone into
        the same directories (``Unable to checkout ...: EOF``, run
        48957105431); each run gets its own.
    dry_run
        Whether to pass ``--dryrun``, so act resolves the workflow, its jobs
        and the actions they use without executing any step.

    Returns
    -------
    tuple[int, str]
        Process return code and combined standard output/error logs, also
        retained in ``artifact_dir / "act.log"``.

    Raises
    ------
    subprocess.TimeoutExpired
        Raised if act exceeds the configured subprocess timeout, after partial
        output is retained in ``artifact_dir / "act.log"``.
    OSError
        Raised if no loopback port can be bound for act's artefact server.
    AssertionError
        Raised if the rendered ``ci.yml`` still has a shared workflow name.

    Examples
    --------
    Run act for a prepared rendered project::

        code, logs = run_act(
            project,
            artifact_dir=tmp_path / "artefacts",
            cache_dir=tmp_path / "act-cache",
        )

    Each call takes its own isolation flags from ``act_isolation_flags``, so
    calls can run concurrently on parallel xdist workers. The rendered
    workflow's name must already be unique (``uniquify_workflow_name``); the
    call refuses a ``ci.yml`` whose name is not.
    """
    artifact_dir.mkdir(parents=True, exist_ok=True)
    env = docker_environment()
    require_unique_workflow_name(project)
    command = [
        "act",
        "pull_request",
        "-j",
        "lint-test",
        "-e",
        str(EVENT),
        "-P",
        ACT_IMAGE,
        "--artifact-server-path",
        str(artifact_dir),
        *act_isolation_flags(cache_dir),
        "--json",
        "-b",
    ]
    if dry_run:
        command.append("--dryrun")
    docker_host = container_daemon_socket(env)
    if docker_host is not None:
        command.extend(["--container-daemon-socket", docker_host])
    act_github_token = env.get("ACT_GITHUB_TOKEN")
    if act_github_token:
        command.extend(["-s", f"GITHUB_TOKEN={act_github_token}"])
    try:
        completed = subprocess.run(
            command,
            cwd=project.path,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=1200,
        )
    except subprocess.TimeoutExpired as exc:
        output = exc.output
        partial_logs = (
            output.decode("utf-8", errors="replace")
            if isinstance(output, bytes)
            else output or ""
        )
        (artifact_dir / "act.log").write_text(partial_logs, encoding="utf-8")
        raise
    logs = completed.stdout
    (artifact_dir / "act.log").write_text(logs, encoding="utf-8")
    return completed.returncode, logs


@pytest.mark.parametrize(
    ("env", "expected_secret"),
    [
        ({}, None),
        ({"ACT_GITHUB_TOKEN": "nested-token"}, "GITHUB_TOKEN=nested-token"),
    ],
)
def test_run_act_forwards_only_explicit_act_github_token(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    env: dict[str, str],
    expected_secret: str | None,
) -> None:
    """Forward only explicit nested-act GitHub tokens.

    Parameters
    ----------
    monkeypatch
        Pytest fixture used to replace subprocess and environment helpers.
    tmp_path
        Temporary directory used as the fake rendered project and artefact
        location.
    env
        Sanitized act subprocess environment returned by ``docker_environment``.
    expected_secret
        Expected ``GITHUB_TOKEN`` secret argument, or ``None`` when no secret
        should be passed to act.

    Returns
    -------
    None
        The test passes when ``run_act`` forwards ``ACT_GITHUB_TOKEN`` as an act
        secret and does not synthesize a secret when it is absent.
    """
    captured_command: list[str] = []

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        """Capture the act subprocess command without executing it."""
        captured_command.extend(command)
        return subprocess.CompletedProcess(command, 0, "stdout", None)

    monkeypatch.setattr(
        "tests.test_github_actions_integration.docker_environment",
        lambda: env,
    )
    monkeypatch.setattr(
        "tests.test_github_actions_integration.container_daemon_socket",
        lambda _: None,
    )
    monkeypatch.setattr(subprocess, "run", fake_run)
    project = cast("CopierProject", SimpleNamespace(path=tmp_path))

    run_act(
        project,
        artifact_dir=tmp_path / "artefacts",
        cache_dir=tmp_path / "act-cache",
    )
    assert (tmp_path / "artefacts" / "act.log").read_text(encoding="utf-8") == (
        "stdout"
    )

    if expected_secret is None:
        assert "-s" not in captured_command, (
            "expected run_act not to pass act secrets without ACT_GITHUB_TOKEN"
        )
        assert not any(
            argument.startswith("GITHUB_TOKEN=") for argument in captured_command
        ), "expected run_act not to synthesize a GITHUB_TOKEN secret"
    else:
        assert "-s" in captured_command, (
            "expected run_act to pass an act secret when ACT_GITHUB_TOKEN is set"
        )
        secret_index = captured_command.index("-s") + 1
        assert captured_command[secret_index] == expected_secret, (
            "expected run_act to forward ACT_GITHUB_TOKEN as GITHUB_TOKEN secret"
        )


def test_free_tcp_port_returns_a_bindable_loopback_port() -> None:
    """Return loopback ports the kernel chose, each bindable straight away.

    Returns
    -------
    None
        The test passes when every port is unprivileged and bindable, and
        repeated calls do not all return one hard-coded number.
    """
    ports = [free_tcp_port() for _ in range(8)]

    assert len(set(ports)) > 1, f"expected kernel-chosen ports, got {ports}"
    for port in ports:
        assert 1024 <= port <= 65535, f"expected an unprivileged port, got {port}"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", ports[-1]))


def test_uniquify_workflow_name_suffixes_only_the_workflow_name() -> None:
    """Make each rendered workflow's name differ while keeping the rest intact.

    Returns
    -------
    None
        The test passes when two renamings differ, keep the original name as a
        prefix, and leave other ``name:`` keys (job and step names) untouched.
    """
    workflow = "name: CI\n\njobs:\n  lint-test:\n    name: Lint\n"

    first = uniquify_workflow_name(workflow)
    second = uniquify_workflow_name(workflow)

    assert first != second, "expected each renaming to be unique"
    assert re.match(r"name: CI [0-9a-f]{8}\n", first), (
        f"expected a suffixed top-level name, got {first!r}"
    )
    assert first.endswith("\n    name: Lint\n"), (
        "expected nested name: keys to stay unchanged"
    )


_WORKFLOW_NAMES = st.text(
    alphabet=st.sampled_from("abcXYZ019 -_"),
    min_size=1,
    max_size=24,
).filter(lambda text: text.strip() == text)


@given(top=_WORKFLOW_NAMES, nested=_WORKFLOW_NAMES)
def test_uniquify_workflow_name_property(top: str, nested: str) -> None:
    """Suffix only the first top-level name, whatever the names contain.

    Parameters
    ----------
    top
        Generated top-level workflow name.
    nested
        Generated job name that must stay untouched.

    Returns
    -------
    None
        The test passes when the original name stays a prefix, the suffix is
        eight hex digits, nested ``name:`` keys are unchanged, and two
        renamings differ.
    """
    workflow = f"name: {top}\njobs:\n  lint-test:\n    name: {nested}\n"

    first = uniquify_workflow_name(workflow)
    second = uniquify_workflow_name(workflow)

    assert re.match(rf"name: {re.escape(top)} [0-9a-f]{{8}}\n", first), first
    assert first.endswith(f"\n    name: {nested}\n"), first
    assert first != second, "expected each renaming to be unique"


def test_uniquify_workflow_name_rejects_a_workflow_without_a_name() -> None:
    """Refuse a workflow whose container name act would not derive from ``name:``.

    Returns
    -------
    None
        The test passes when the missing name raises ``AssertionError``.
    """
    with pytest.raises(AssertionError, match="top-level name"):
        uniquify_workflow_name("on: push\njobs: {}\n")


def _flag_values(command: list[str], flag: str) -> list[str]:
    """Return every argument that follows ``flag`` in an act command."""
    return [command[index + 1] for index, token in enumerate(command) if token == flag]


def test_run_act_gives_each_run_its_own_ports_and_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Pass act a loopback artefact server on its own port and private caches.

    Parameters
    ----------
    monkeypatch
        Pytest fixture used to replace subprocess and environment helpers.
    tmp_path
        Temporary directory used as the fake rendered project.

    Returns
    -------
    None
        The test passes when each of two calls carries the artefact-server
        address, the port ``free_tcp_port`` returned for that call, the caller's
        cache and action-clone paths, and a tool-cache directory that is a
        child of ``/opt/hostedtoolcache``, is named by both environment
        variables and differs between the calls.
    """
    commands: list[list[str]] = []

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        """Record the act subprocess command without executing it."""
        commands.append(list(command))
        return subprocess.CompletedProcess(command, 0, "", None)

    monkeypatch.setattr(
        "tests.test_github_actions_integration.docker_environment", dict
    )
    monkeypatch.setattr(
        "tests.test_github_actions_integration.container_daemon_socket",
        lambda _: None,
    )
    monkeypatch.setattr(subprocess, "run", fake_run)
    ports = iter([45678, 45679])
    monkeypatch.setattr(
        "tests.test_github_actions_integration.free_tcp_port", lambda: next(ports)
    )
    project = cast("CopierProject", SimpleNamespace(path=tmp_path))
    cache_dir = tmp_path / "act-cache"

    run_act(project, artifact_dir=tmp_path / "artefacts", cache_dir=cache_dir)
    run_act(project, artifact_dir=tmp_path / "artefacts-2", cache_dir=cache_dir)

    assert len(commands) == 2, f"expected two act invocations, got {commands}"
    assert [_flag_values(c, "--artifact-server-port") for c in commands] == [
        ["45678"],
        ["45679"],
    ], "expected each run to take its own port from free_tcp_port"
    tool_caches: list[str] = []
    for command in commands:
        assert _flag_values(command, "--artifact-server-addr") == ["127.0.0.1"], (
            "expected the artefact server to bind loopback"
        )
        assert _flag_values(command, "--cache-server-path") == [str(cache_dir)], (
            "expected act's cache server to use the per-run cache path"
        )
        assert _flag_values(command, "--action-cache-path") == [
            str(cache_dir / "actions")
        ], "expected act to clone actions into a per-run directory"
        variables = dict(
            entry.split("=", 1)
            for entry in _flag_values(command, "--env")
            if entry.startswith(("RUNNER_TOOL_CACHE=", "AGENT_TOOLSDIRECTORY="))
        )
        assert set(variables) == {"RUNNER_TOOL_CACHE", "AGENT_TOOLSDIRECTORY"}, (
            f"expected both tool-cache variables, got {variables}"
        )
        assert len(set(variables.values())) == 1, (
            f"expected both variables to name one directory, got {variables}"
        )
        (tool_cache,) = set(variables.values())
        assert tool_cache.startswith("/opt/hostedtoolcache/"), (
            f"expected a child of act's tool-cache volume, got {tool_cache}"
        )
        assert tool_cache != "/opt/hostedtoolcache/", (
            "expected a named subdirectory, not the volume root"
        )
        tool_caches.append(tool_cache)
    assert tool_caches[0] != tool_caches[1], (
        f"expected each run to get its own tool-cache directory, got {tool_caches}"
    )


def test_run_act_refuses_a_shared_workflow_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Refuse a rendered ``ci.yml`` that skipped ``uniquify_workflow_name``.

    Parameters
    ----------
    monkeypatch
        Pytest fixture used to replace subprocess and environment helpers.
    tmp_path
        Temporary directory used as the fake rendered project.

    Returns
    -------
    None
        The test passes when ``run_act`` raises for a bare name, never starts
        act, and accepts the same workflow once it has been made unique.
    """
    launched: list[list[str]] = []

    def fake_run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        """Record the act subprocess command without executing it."""
        launched.append(list(command))
        return subprocess.CompletedProcess(command, 0, "", None)

    monkeypatch.setattr(
        "tests.test_github_actions_integration.docker_environment", dict
    )
    monkeypatch.setattr(
        "tests.test_github_actions_integration.container_daemon_socket",
        lambda _: None,
    )
    monkeypatch.setattr(subprocess, "run", fake_run)
    workflow = tmp_path / ".github" / "workflows" / "ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("name: CI\njobs: {}\n", encoding="utf-8")
    project = cast("CopierProject", SimpleNamespace(path=tmp_path))
    artefacts_dir = tmp_path / "artefacts"
    cache = tmp_path / "act-cache"

    with pytest.raises(AssertionError, match="uniquify_workflow_name"):
        run_act(project, artifact_dir=artefacts_dir, cache_dir=cache)
    assert not launched, "expected act not to start on a shared workflow name"

    workflow.write_text(
        uniquify_workflow_name(workflow.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    run_act(project, artifact_dir=artefacts_dir, cache_dir=cache)
    assert len(launched) == 1, "expected act to start once the name is unique"


def iter_json_log_events(logs: str) -> list[dict[str, object]]:
    """Return JSON event objects from an act log stream.

    Parameters
    ----------
    logs
        Combined act output containing JSON and non-JSON log lines.

    Returns
    -------
    list[dict[str, object]]
        Parsed JSON object lines.  Non-object JSON values and malformed lines
        are ignored.

    Raises
    ------
    None
        Malformed JSON lines are skipped.

    Examples
    --------
    Extract structured act events before checking step output::

        events = iter_json_log_events(logs)
    """
    events: list[dict[str, object]] = []
    for line in logs.splitlines():
        if not line.lstrip().startswith("{"):
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def event_text(event: dict[str, object], *keys: str) -> str:
    """Return the first non-empty event field as text.

    Parameters
    ----------
    event
        Parsed act JSON event.
    *keys
        Candidate field names to inspect in order.

    Returns
    -------
    str
        String value for the first truthy field, or an empty string when none
        of the requested fields is present.

    Raises
    ------
    None
        Missing fields are treated as empty values.

    Examples
    --------
    Prefer explicit output fields while tolerating act schema differences::

        text = event_text(event, "Output", "output", "message")
    """
    for key in keys:
        value = event.get(key)
        if value:
            return str(value)
    return ""


def assert_ci_exercised_expected_steps(logs: str, *, use_rust: bool) -> None:
    """Assert that act logs include the expected test and coverage steps.

    Parameters
    ----------
    logs
        Combined act output from ``run_act``.
    use_rust
        Whether the rendered project should include Rust-extension workflow
        steps.

    Returns
    -------
    None
        The helper returns after all expected workflow observations are present.

    Raises
    ------
    AssertionError
        Raised when coverage, Python tests, or required Rust checks are missing
        from the act logs.

    Examples
    --------
    Verify the observed steps after an act run::

        assert_ci_exercised_expected_steps(logs, use_rust=True)
    """
    saw_coverage = False
    saw_python = False
    saw_rust = not use_rust
    for event in iter_json_log_events(logs):
        output = event_text(event, "Output", "output", "message", "msg")
        step = event_text(event, "name", "step_name", "Step", "step")
        in_coverage_step = GENERATE_COVERAGE_STEP in step
        step_ids = event.get("stepID", event.get("stepid", []))
        completed_id = step_ids[-1:] if isinstance(step_ids, list) else []
        succeeded = (
            in_coverage_step
            and event.get("stage") == "Main"
            and event.get("stepResult") == "success"
        )
        saw_coverage = saw_coverage or (
            in_coverage_step
            and ("coverage.xml" in output or "Current coverage" in output)
        )
        saw_python = saw_python or (succeeded and completed_id == ["python"])
        saw_rust = saw_rust or (succeeded and completed_id == ["rust"])

    assert saw_coverage, f"coverage action step was not observed:\n{logs}"
    assert saw_python, f"successful Python tests were not observed:\n{logs}"
    assert saw_rust, f"successful Rust tests were not observed:\n{logs}"


def act_failure_diagnostic(code: int, logs: str) -> str:
    """Describe the first failed Act step and retain the full log stream.

    Parameters
    ----------
    code
        Non-zero Act process return code.
    logs
        Combined Act JSON and unstructured output.

    Returns
    -------
    str
        Return code, structured failure identity, nearby output, and full logs.

    Examples
    --------
    Include the diagnostic in an assertion::

        message = act_failure_diagnostic(127, logs)
    """
    events = iter_json_log_events(logs)
    failure = next(
        (
            index
            for index, event in enumerate(events)
            if event.get("stepResult") == "failure"
        ),
        None,
    )
    heading = f"Act exited with return code {code}."
    if failure is None:
        heading += " No stepResult=failure event was recorded."
    else:
        event = events[failure]
        heading += (
            f" First failed step: stage={event.get('stage', '<unknown>')};"
            f" step={event_text(event, 'step', 'Step', 'name', 'step_name')};"
            f" stepID={event.get('stepID', event.get('stepid', []))}."
        )
        nearby = events[max(0, failure - 8) : failure + 3]
        heading += "\nNearby Act output:\n" + "\n".join(
            event_text(item, "Output", "output", "message", "msg") for item in nearby
        )
    return f"{heading}\nComplete Act logs:\n{logs}"


def assert_coverage_xml(project: CopierProject | Path) -> None:
    """Require a readable Cobertura coverage document.

    Parameters
    ----------
    project
        Project directory containing the generated coverage report.

    Returns
    -------
    None
        Returns when the XML is a coverage document with package data.

    Raises
    ------
    AssertionError
        Raised for missing, malformed, or non-coverage XML.

    Examples
    --------
    Validate the generated report before accepting an Act exception::

        assert_coverage_xml(project)
    """
    report = project / "coverage.xml"
    assert report.is_file(), "act workflow should write coverage.xml"
    try:
        root = ET.parse(report).getroot()
    except (ET.ParseError, OSError) as exc:
        raise AssertionError(f"coverage.xml is not valid XML: {exc}") from exc
    assert root.tag == "coverage" and root.find("packages/package") is not None, (
        "coverage.xml should contain a Cobertura coverage document with package data"
    )


def is_archive_failure(events: list[dict[str, object]]) -> bool:
    """Recognize only the known coverage output/archive failure sequence.

    Parameters
    ----------
    events
        Ordered Act events including nested and composite failure results.

    Returns
    -------
    bool
        Whether all failed steps belong to the coverage output/archive phase
        and its two known errors were emitted in that composite action.

    Examples
    --------
    Check failure identity before inspecting successful coverage evidence::

        archive_failure = is_archive_failure(iter_json_log_events(logs))
    """
    failures = [event for event in events if event.get("stepResult") == "failure"]
    if not failures:
        return False
    first = failures[0]
    first_ids = first.get("stepID", first.get("stepid", []))
    first_output = event_text(first, "Output", "output", "message", "msg")
    if not (
        isinstance(first_ids, list)
        and (first_ids[-1:] == ["out"] or "Archive coverage" in first_output)
    ):
        return False
    for event in failures:
        step_ids = event.get("stepID", event.get("stepid", []))
        output = event_text(event, "Output", "output", "message", "msg")
        if (
            event.get("stage") != "Main"
            or GENERATE_COVERAGE_STEP not in event_text(event, "step", "Step")
            or not isinstance(step_ids, list)
            or step_ids[:1] != first_ids[:1]
            or not (
                step_ids[-1:] == ["out"]
                or "Archive coverage" in output
                or len(step_ids) == 1
            )
        ):
            return False
    messages = "\n".join(
        event_text(event, "Output", "output", "message", "msg")
        for event in events
        if event.get("stage") == "Main"
        and GENERATE_COVERAGE_STEP in event_text(event, "step", "Step")
    )
    return (
        "Parameter INPUT_ARTEFACT_NAME_SUFFIX specified multiple times" in messages
        and "Provided artifact name input during validation is empty" in messages
    )


def assert_act_result(
    project: CopierProject | Path, code: int, logs: str, *, use_rust: bool
) -> None:
    """Assert the act workflow result for a rendered project.

    Parameters
    ----------
    project
        Rendered project whose workflow should have produced ``coverage.xml``.
    code
        Return code from the act subprocess.
    logs
        Combined act output from ``run_act``.
    use_rust
        Whether Rust workflow steps are expected in the logs.

    Returns
    -------
    None
        The helper returns when the workflow passed or xfails for the known act
        composite-output issue after required checks succeeded.

    Raises
    ------
    AssertionError
        Raised when required artefacts, log evidence, or a zero return code are
        missing.

    Examples
    --------
    Assert the act result after running the workflow::

        assert_act_result(project, code, logs, use_rust=False)
    """
    if code != 0:
        diagnostic = act_failure_diagnostic(code, logs)
        events = iter_json_log_events(logs)
        if not is_archive_failure(events):
            raise AssertionError(diagnostic)
        first_failure = next(
            index
            for index, event in enumerate(events)
            if event.get("stepResult") == "failure"
        )
        successful_logs = "\n".join(
            json.dumps(event) for event in events[:first_failure]
        )
        try:
            assert_ci_exercised_expected_steps(successful_logs, use_rust=use_rust)
            assert_coverage_xml(project)
        except AssertionError as exc:
            raise AssertionError(f"{diagnostic}\nCoverage contract: {exc}") from exc
        pytest.xfail(
            "act currently fails in the shared generate-coverage composite "
            "action output/archive phase after tests and coverage succeed"
        )
    assert_ci_exercised_expected_steps(logs, use_rust=use_rust)
    assert_coverage_xml(project)


@pytest.mark.parametrize(
    ("name", "package", "use_rust", "artifact_dir"),
    [
        ("ActPure", "act_pure", False, "pure-artefacts"),
        ("ActRust", "act_rust", True, "rust-artefacts"),
    ],
)
@pytest.mark.act
def test_generated_workflow_runs_with_shared_coverage_action(
    act_ready: None,
    copier: CopierFixture,
    tmp_path: Path,
    name: str,
    package: str,
    use_rust: bool,
    artifact_dir: str,
) -> None:
    """Validate the shared coverage action through act on a trimmed workflow.

    Only the steps the coverage job needs run (see ``trim_ci_workflow``); the
    rendered project's lint and test targets run once in the outer suite.

    Parameters
    ----------
    act_ready
        Fixture that skips the test unless act validation is explicitly enabled
        and a compatible runtime is reachable.
    copier
        ``pytest-copier`` fixture used to render the template.
    tmp_path
        Temporary directory for the rendered project and act artefacts.
    name
        Project name passed to the Copier template.
    package
        Package name passed to the Copier template.
    use_rust
        Whether to render the Rust-extension variant.
    artifact_dir
        Directory name used for act artefacts under ``ACT_EVIDENCE_DIR`` when
        configured, or ``tmp_path`` otherwise.

    Returns
    -------
    None
        The test passes after the workflow runs and the expected generated
        workflow contract is observed.

    Raises
    ------
    AssertionError
        Raised when generated workflow content or act observations are missing.

    Examples
    --------
    Run this parametrized test with local act validation enabled::

        RUN_ACT_VALIDATION=1 python -m pytest -m act -v
    """
    project = copier.copy(
        tmp_path / package,
        project_name=name,
        package_name=package,
        use_rust=use_rust,
    )
    ci_workflow = project / ".github" / "workflows" / "ci.yml"
    ci_workflow.write_text(
        uniquify_workflow_name(
            trim_ci_workflow(ci_workflow.read_text(encoding="utf-8"))
        ),
        encoding="utf-8",
    )
    prepare_git_repository(project)

    evidence_root = os.environ.get("ACT_EVIDENCE_DIR")
    evidence_dir = (Path(evidence_root) if evidence_root else tmp_path) / artifact_dir
    try:
        code, logs = run_act(
            project, artifact_dir=evidence_dir, cache_dir=tmp_path / "act-cache"
        )
    finally:
        coverage_report = project / "coverage.xml"
        if coverage_report.is_file():
            evidence_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(coverage_report, evidence_dir / "coverage.xml")

    workflow = (project / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert "leynos/shared-actions/.github/actions/generate-coverage" in workflow, (
        "Generated workflow should use the shared generate-coverage action"
    )
    if use_rust:
        assert "cargo-manifest: rust_extension/Cargo.toml" in workflow, (
            "Rust workflow should pass the Rust extension manifest to coverage"
        )
    assert_act_result(project, code, logs, use_rust=use_rust)


@pytest.mark.parametrize(
    ("name", "package", "use_rust"),
    [("WiringPure", "wiring_pure", False), ("WiringRust", "wiring_rust", True)],
)
@pytest.mark.act
def test_generated_workflows_parse_and_resolve_under_act(
    act_ready: None,
    copier: CopierFixture,
    tmp_path: Path,
    name: str,
    package: str,
    use_rust: bool,
) -> None:
    """Check the rendered workflows' wiring through act without running steps.

    ``act --list`` parses every rendered workflow, and a dry run of the CI job
    resolves its steps and the actions they use. Neither executes a step, so the
    full CI job is not run a second time.

    Parameters
    ----------
    act_ready
        Fixture that skips the test unless act validation is explicitly enabled
        and a compatible runtime is reachable.
    copier
        ``pytest-copier`` fixture used to render the template.
    tmp_path
        Temporary directory for the rendered project and act artefacts.
    name
        Project name passed to the Copier template.
    package
        Package name passed to the Copier template.
    use_rust
        Whether to render the Rust-extension variant.

    Returns
    -------
    None
        The test passes when every rendered workflow parses and the CI job
        resolves in a dry run.

    Raises
    ------
    AssertionError
        Raised when act cannot parse a workflow or the dry run fails.

    Examples
    --------
    Run this parametrized test with local act validation enabled::

        RUN_ACT_VALIDATION=1 python -m pytest -m act -v
    """
    project = copier.copy(
        tmp_path / package,
        project_name=name,
        package_name=package,
        use_rust=use_rust,
    )
    ci_workflow = project / ".github" / "workflows" / "ci.yml"
    ci_workflow.write_text(
        uniquify_workflow_name(ci_workflow.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    prepare_git_repository(project)
    listed = subprocess.run(
        ["act", "--list"],
        cwd=project.path,
        env=docker_environment(),
        text=True,
        capture_output=True,
        check=False,
        timeout=120,
    )
    assert listed.returncode == 0, f"act --list failed:\n{listed.stdout}{listed.stderr}"
    workflows = sorted(
        path.name for path in (project / ".github" / "workflows").glob("*.yml")
    )
    unlisted = [file for file in workflows if file not in listed.stdout]
    assert not unlisted, f"act did not list rendered workflows: {unlisted}"

    code, logs = run_act(
        project,
        artifact_dir=tmp_path / "artefacts",
        cache_dir=tmp_path / "act-cache",
        dry_run=True,
    )
    assert code == 0, act_failure_diagnostic(code, logs)
    assert GENERATE_COVERAGE_STEP in logs, (
        "the dry run should resolve the shared coverage step"
    )
