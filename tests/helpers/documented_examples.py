"""Load the tested examples published in user-facing Markdown documents.

``docs/documentation-style-guide.md`` requires every fenced example in a
user-facing document to follow a ``<!-- tested-example: <identifier> -->``
marker, and the tests to read the examples from the published text rather
than from a copied fixture. This loader enforces that contract: it rejects an
unmarked fence, an unterminated fence, a marker without a fence, and a missing
or duplicate identifier, so a test that loads a document fails when the
document drifts out of the contract.
"""

from __future__ import annotations

import dataclasses
import re
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

MARKER = re.compile(r"^<!-- tested-example: (?P<identifier>[^ ]*) -->$")
IDENTIFIER = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# CommonMark allows up to three spaces of indentation before a fence.
FENCE = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<language>[^`\s]*)\s*$")


class DocumentedExampleError(ValueError):
    """Raised when a document breaks the tested-example contract."""


@dataclasses.dataclass(frozen=True)
class DocumentedExample:
    """One marked fenced example and where it was published.

    Attributes
    ----------
    identifier : str
        The stable identifier from the example's marker.
    language : str
        The fence's info string, such as ``toml`` or ``text``.
    body : str
        The exact text between the fences, with a trailing newline.
    line : int
        The one-based line number of the opening fence.
    """

    identifier: str
    language: str
    body: str
    line: int


def _marker_identifier(name: str, number: int, line: str) -> str | None:
    """Return a marker line's identifier, or ``None`` for any other line."""
    match = MARKER.match(line)
    if match is None:
        return None
    identifier = match.group("identifier")
    if not IDENTIFIER.match(identifier):
        message = f"{name}:{number}: invalid tested-example identifier {identifier!r}"
        raise DocumentedExampleError(message)
    return identifier


def _read_fence(name: str, lines: list[str], start: int, fence: str) -> tuple[str, int]:
    """Return a fence's body and the index of its closing line."""
    for index in range(start + 1, len(lines)):
        if lines[index].strip() == fence:
            return "".join(f"{line}\n" for line in lines[start + 1 : index]), index
    message = f"{name}:{start + 1}: fence is not terminated"
    raise DocumentedExampleError(message)


class _ExampleCollector:
    """Pair markers with the fences that follow them, enforcing the contract."""

    def __init__(self, name: str) -> None:
        """Start collecting examples from the document called ``name``."""
        self.name = name
        self.examples: dict[str, DocumentedExample] = {}
        self.pending: tuple[str, int] | None = None

    def _fail(self, number: int, reason: str) -> typ.NoReturn:
        """Raise a contract breach located at ``number``."""
        message = f"{self.name}:{number}: {reason}"
        raise DocumentedExampleError(message)

    def marker(self, identifier: str, number: int) -> None:
        """Record a marker, which must not follow another unpaired marker."""
        if self.pending is not None:
            self._fail(self.pending[1], "marker has no fence")
        self.pending = (identifier, number)

    def fence(self, language: str, body: str, number: int) -> None:
        """Pair a fence with the pending marker."""
        if self.pending is None:
            self._fail(number, "fence is missing a tested-example marker")
        identifier, _ = self.pending
        if identifier in self.examples:
            self._fail(number, f"duplicate identifier {identifier!r}")
        self.examples[identifier] = DocumentedExample(
            identifier, language, body, number
        )
        self.pending = None

    def prose(self, line: str) -> None:
        """Reject text between a marker and its fence; blank lines may separate."""
        if line.strip() and self.pending is not None:
            self._fail(self.pending[1], "marker is not followed by a fence")

    def finish(self) -> dict[str, DocumentedExample]:
        """Return the examples once no marker is left unpaired."""
        if self.pending is not None:
            self._fail(self.pending[1], "marker has no fence")
        return self.examples


def _consume(collector: _ExampleCollector, lines: list[str], index: int) -> int:
    """Feed the line at ``index`` to ``collector``; return the next index."""
    line = lines[index]
    identifier = _marker_identifier(collector.name, index + 1, line)
    if identifier is not None:
        collector.marker(identifier, index + 1)
        return index + 1
    fence = FENCE.match(line)
    if fence is None:
        collector.prose(line)
        return index + 1
    body, closing = _read_fence(collector.name, lines, index, fence.group("fence"))
    collector.fence(fence.group("language"), body, index + 1)
    return closing + 1


def parse_examples(name: str, text: str) -> dict[str, DocumentedExample]:
    """Return the marked examples in ``text``, keyed by identifier.

    Parameters
    ----------
    name : str
        The document name used in diagnostics.
    text : str
        The Markdown source.

    Returns
    -------
    dict[str, DocumentedExample]
        Every example, in document order.

    Raises
    ------
    DocumentedExampleError
        If a fence is unmarked or unterminated, a marker has no fence, or an
        identifier is invalid or repeated.
    """
    lines = text.splitlines()
    collector = _ExampleCollector(name)
    index = 0
    while index < len(lines):
        index = _consume(collector, lines, index)
    return collector.finish()


def load_examples(path: Path) -> dict[str, DocumentedExample]:
    """Load the marked examples from a published document.

    Parameters
    ----------
    path : pathlib.Path
        The Markdown document to read.

    Returns
    -------
    dict[str, DocumentedExample]
        Every example, keyed by identifier.
    """
    return parse_examples(path.name, path.read_text(encoding="utf-8"))
