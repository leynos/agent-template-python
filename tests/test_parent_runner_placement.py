"""Hold every parent Ubicloud lane to a stated ceiling.

An Ubicloud runner is a self-hosted just-in-time runner that GitHub's six-hour
cap for hosted jobs does not bound. Which runner a lane selects is not asserted
here.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

# Every job that can land on Ubicloud: workflow, job and the ceiling it states
# in minutes. The inventory is exact, so a new Ubicloud lane without a ceiling,
# or a ceiling removed or changed, fails until reviewed.
PLACED_JOBS = [
    ("act-validation.yml", "act-validation", 45),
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
    expression = "ubicloud-standard-4"
    text = f"jobs:\n  lane:\n    runs-on: {expression}\n{key}"
    assert placed_jobs({"x.yml": yaml.safe_load(text)}) == [
        ("x.yml", "lane", expression, expected)
    ]


def test_a_hosted_job_is_not_inventoried() -> None:
    """Leave a hosted lane outside the inventory, since it needs no ceiling."""
    document = yaml.safe_load("jobs:\n  lane:\n    runs-on: ubuntu-latest\n")
    assert placed_jobs({"x.yml": document}) == []


def test_every_ubicloud_lane_states_a_ceiling() -> None:
    """Find exactly the inventoried jobs, each with its ceiling."""
    placed = placed_jobs(load_documents())
    assert [(name, job, ceiling) for name, job, _, ceiling in placed] == PLACED_JOBS
