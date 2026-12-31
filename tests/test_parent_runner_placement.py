"""Judge the parent workflows' Ubicloud placement expressions.

Ubicloud's cache proxy is scoped by ref, and a pull request from a fork cannot
obtain an Ubicloud runner at all. A parent lane that names an Ubicloud runner
therefore selects it by an expression that falls back to the hosted pool for a
fork or a Dependabot pull request, and states its own ceiling, because an
Ubicloud runner is a self-hosted just-in-time runner that GitHub's six-hour cap
for hosted jobs does not bound.

The judgement is driven over constructed expressions in both directions, because
a check over this repository's own correct workflow passes whether or not it
discriminates anything. This module asserts only the real workflow's `timeout-minutes`:
the test that pinned the lane's exact expression was deleted when the
`UBICLOUD_RUNNERS` toggle arrived, under the waiver on tests that pin runner
labels or placement, because any reformat of the expression broke it.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

HOSTED_LABEL = "ubuntu-latest"
FORK_CONDITION = "github.event.pull_request.head.repo.fork"
#: The pull request's author, not `github.actor`: the actor is whoever
#: triggered the run, so a person pushing to a Dependabot branch would flip
#: the runner.
DEPENDABOT_CONDITION = "github.event.pull_request.user.login == 'dependabot[bot]'"
HOSTED_CONDITION = f"({FORK_CONDITION} || {DEPENDABOT_CONDITION})"

# Each job that can land on Ubicloud: workflow, job and the `timeout-minutes`
# ceiling it states. Only the ceiling is asserted against the real workflow,
# since the toggle can place the job on either pool and a ceiling bounds both.
CEILINGS = [
    ("act-validation.yml", "act-validation", 45),
]

# The estate shape: a condition, a quoted hosted arm and a quoted other arm.
_ESTATE_SHAPE = re.compile(
    r"\$\{\{\s*(?P<condition>\(.+?\))\s*&&\s*'(?P<hosted>[^']*)'"
    r"\s*\|\|\s*'(?P<other>[^']*)'\s*\}\}"
)

Origin = typ.Literal["push", "same-repository", "fork", "dependabot"]
ORIGINS: tuple[Origin, ...] = ("push", "same-repository", "fork", "dependabot")
HOSTED_ORIGINS: frozenset[Origin] = frozenset({"fork", "dependabot"})


def estate_expression(label: str) -> str:
    """Return the estate runner expression for an Ubicloud ``label``.

    Parameters
    ----------
    label
        The Ubicloud runner class a non-fork run selects.

    Returns
    -------
    str
        A ``${{ ... }}`` expression selecting ``label`` unless the run is a
        pull request from a fork, which falls back to the hosted pool.
    """
    return f"${{{{ {HOSTED_CONDITION} && '{HOSTED_LABEL}' || '{label}' }}}}"


def selected_runner(runs_on: object, origin: Origin) -> str | None:
    """Return the label a ``runs-on`` value selects for a run.

    Parameters
    ----------
    runs_on
        The job's ``runs-on`` value as parsed.
    origin
        The kind of run: a push or dispatch (no pull request), a pull request
        from this repository, or a pull request from a fork.

    Returns
    -------
    str | None
        The selected label, or ``None`` when the value is not the estate's
        ``<fork> && '<hosted>' || '<label>'`` shape. A literal label is not
        the shape: a lane that never falls back cannot serve a fork.
    """
    shape = (
        _ESTATE_SHAPE.fullmatch(runs_on.strip()) if isinstance(runs_on, str) else None
    )
    if shape is None or shape["condition"] != HOSTED_CONDITION:
        return None
    return shape["hosted" if origin in HOSTED_ORIGINS else "other"]


def placement_faults(runs_on: object, label: str) -> list[str]:
    """Return one entry per kind of run the expression places wrongly.

    Parameters
    ----------
    runs_on
        The job's ``runs-on`` value as parsed.
    label
        The Ubicloud runner class every non-fork run must select.

    Returns
    -------
    list[str]
        Empty when a fork falls back to hosted and every other run is on
        ``label``.
    """
    wanted = {
        "push": label,
        "same-repository": label,
        "fork": HOSTED_LABEL,
        "dependabot": HOSTED_LABEL,
    }
    return [
        f"{origin} selects {selected_runner(runs_on, origin)}, wanted {wanted[origin]}"
        for origin in ORIGINS
        if selected_runner(runs_on, origin) != wanted[origin]
    ]


def placed_jobs(
    documents: dict[str, dict[str, typ.Any]],
) -> list[tuple[str, str, object, object]]:
    """Return every job whose ``runs-on`` names Ubicloud.

    Parameters
    ----------
    documents
        Parsed workflows keyed by file name.

    Returns
    -------
    list[tuple[str, str, object, object]]
        Workflow, job, ``runs-on`` value and the ``timeout-minutes`` it states
        (``None`` when it states none), in file and job order.
    """
    return [
        (name, job_id, job.get("runs-on"), job.get("timeout-minutes"))
        for name, document in sorted(documents.items())
        for job_id, job in (document.get("jobs") or {}).items()
        if isinstance(job, dict) and "ubicloud" in str(job.get("runs-on", ""))
    ]


class WorkflowReadError(AssertionError):
    """Report a workflow the contract could not read, naming the file."""


def parse_document(name: str, text: str) -> dict[str, typ.Any]:
    """Parse one workflow's text into a mapping.

    Parameters
    ----------
    name
        The file name, used to say which workflow failed.
    text
        The workflow's source.

    Returns
    -------
    dict[str, typing.Any]
        The parsed document.

    Raises
    ------
    WorkflowReadError
        If the text is not YAML or does not parse to a mapping, so a broken
        workflow fails the contract loudly instead of dropping out of it.
    """
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as error:
        message = f"{name} is not valid YAML: {error}"
        raise WorkflowReadError(message) from error
    if not isinstance(document, dict):
        message = f"{name} does not parse to a mapping"
        raise WorkflowReadError(message)
    return document


def load_documents(directory: Path = WORKFLOWS) -> dict[str, dict[str, typ.Any]]:
    """Read and parse every workflow under a directory, keyed by file name.

    Parameters
    ----------
    directory
        The workflow directory; the repository's own by default.

    Returns
    -------
    dict[str, dict[str, typing.Any]]
        File name to parsed document.

    Raises
    ------
    WorkflowReadError
        If the directory or a file cannot be read, a file is not a workflow
        mapping, or no workflow is found at all.
    """
    try:
        paths = sorted(
            path
            for path in directory.iterdir()
            if path.suffix.lower() in {".yml", ".yaml"}
        )
        found = {
            path.name: parse_document(path.name, path.read_text(encoding="utf-8"))
            for path in paths
        }
    except OSError as error:
        message = f"cannot read workflows under {directory}: {error}"
        raise WorkflowReadError(message) from error
    if not found:
        message = f"no workflow parsed under {directory}"
        raise WorkflowReadError(message)
    return found


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("on: [push\n", "not valid YAML"),
        ("- on: push\n", "does not parse to a mapping"),
    ],
    ids=["not-yaml", "not-a-mapping"],
)
def test_an_unreadable_workflow_is_refused_by_name(text: str, reason: str) -> None:
    """Refuse a broken workflow, naming it, rather than skip it.

    Parameters
    ----------
    text
        A workflow source that cannot be a mapping.
    reason
        The reason the error must give.
    """
    with pytest.raises(WorkflowReadError, match=reason):
        parse_document("broken.yml", text)


def test_a_missing_or_empty_directory_is_refused(tmp_path: Path) -> None:
    """Refuse a directory that is absent or holds no workflow.

    Parameters
    ----------
    tmp_path
        A scratch directory.
    """
    with pytest.raises(WorkflowReadError, match="cannot read workflows"):
        load_documents(tmp_path / "absent")
    with pytest.raises(WorkflowReadError, match="no workflow parsed"):
        load_documents(tmp_path)


@pytest.mark.parametrize(
    ("origin", "wanted"),
    [
        ("push", "ubicloud-standard-4"),
        ("same-repository", "ubicloud-standard-4"),
        ("fork", "ubuntu-latest"),
        ("dependabot", "ubuntu-latest"),
    ],
)
def test_the_estate_expression_places_each_run(origin: Origin, wanted: str) -> None:
    """Place a push, a dispatch and a same-repository pull request on Ubicloud.

    Parameters
    ----------
    origin
        The kind of run.
    wanted
        The label the run must select; only a fork's pull request is hosted.
    """
    assert selected_runner(estate_expression("ubicloud-standard-4"), origin) == wanted


@pytest.mark.parametrize(
    ("runs_on", "expected"),
    [
        (estate_expression("ubicloud-standard-4"), 0),
        ("ubuntu-latest", 4),
        ("ubicloud-standard-4", 4),
        (
            f"${{{{ {HOSTED_CONDITION} && 'ubicloud-standard-4' || 'ubuntu-latest' }}}}",
            4,
        ),
        (estate_expression("ubicloud-standard-2"), 2),
        (
            (
                "${{ (github.event_name == 'pull_request') && 'ubuntu-latest' "
                "|| 'ubicloud-standard-4' }}"
            ),
            4,
        ),
        (
            (
                f"${{{{ {HOSTED_CONDITION} && 'ubicloud-standard-4' "
                "|| 'ubicloud-standard-4' }}"
            ),
            2,
        ),
        (None, 4),
        (
            f"${{{{ {FORK_CONDITION} && 'ubuntu-latest' || 'ubicloud-standard-4' }}}}",
            4,
        ),
        (
            (
                f"${{{{ ({FORK_CONDITION} || github.actor == 'dependabot[bot]') "
                "&& 'ubuntu-latest' || 'ubicloud-standard-4' }}"
            ),
            4,
        ),
    ],
    ids=[
        "estate",
        "always-hosted",
        "always-ubicloud",
        "inverted-arms",
        "another-label",
        "another-condition",
        "hosted-origins-kept-on-ubicloud",
        "not-a-string",
        "dependabot-arm-missing",
        "actor-instead-of-author",
    ],
)
def test_a_misplaced_lane_is_reported(runs_on: object, expected: int) -> None:
    """Report each careless edit, and not the estate expression.

    Parameters
    ----------
    runs_on
        A ``runs-on`` value to judge.
    expected
        How many kinds of run it places wrongly.
    """
    assert len(placement_faults(runs_on, "ubicloud-standard-4")) == expected


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("    timeout-minutes: 30\n", 30),
        ("", None),
        ("    timeout-minutes: thirty\n", "thirty"),
    ],
    ids=["stated", "missing", "a-string"],
)
def test_a_ceiling_is_read_as_the_file_states_it(key: str, expected: object) -> None:
    """Read the ceiling verbatim, so a wrong one cannot pass the inventory.

    Parameters
    ----------
    key
        The ``timeout-minutes`` line a constructed job carries, or nothing.
    expected
        What the inventory must report for it.
    """
    expression = estate_expression("ubicloud-standard-4")
    text = f"jobs:\n  lane:\n    runs-on: {expression}\n{key}"
    assert placed_jobs({"x.yml": yaml.safe_load(text)}) == [
        ("x.yml", "lane", expression, expected)
    ]


def test_a_hosted_job_is_not_inventoried() -> None:
    """Leave a hosted lane outside the inventory, since it needs no ceiling."""
    document = yaml.safe_load("jobs:\n  lane:\n    runs-on: ubuntu-latest\n")
    assert placed_jobs({"x.yml": document}) == []


@pytest.mark.parametrize(("workflow", "job_name", "ceiling"), CEILINGS)
def test_each_ubicloud_capable_job_states_its_ceiling(
    workflow: str, job_name: str, ceiling: int
) -> None:
    """Hold a lane's `timeout-minutes` without pinning where it runs.

    An Ubicloud runner is a self-hosted just-in-time runner that GitHub's
    six-hour cap does not bound, and the toggle can place the job on either
    pool, so the stated ceiling is what ends a hang on both.
    """
    job = load_documents()[workflow]["jobs"][job_name]
    assert job.get("timeout-minutes") == ceiling, (
        f"{workflow}:{job_name} must state timeout-minutes: {ceiling}, "
        f"got {job.get('timeout-minutes')!r}"
    )
