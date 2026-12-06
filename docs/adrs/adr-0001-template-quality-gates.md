# ADR-001: Template Quality Gates

## Status

Accepted. Amended 2026-09-28; see the addendum on the Pylint runner.

## Context

Generated projects must include one public local gate that is simple to run and
preserve independent clarity for Python and Rust tooling, and the template
should generate GitHub Actions workflows that closely match the local gate so
failures are predictable.

## Decision

Generated projects use `make all` as the public aggregate gate. The `lint`
target delegates to language-specific targets:

- `lint-python` runs Ruff, Interrogate (`--fail-under 100`), and Pylint through
  the PyPy-backed runner.
- `lint-rust` is rendered only when `use_rust` is enabled and runs rustdoc,
  Clippy, and Whitaker.
- `spelling` runs the pinned `typos-config-builder` gate, which regenerates
  the shared en-GB-oxendict policy and runs Typos, after the other aggregate
  prerequisites complete.

Tool revision pins are exposed as Makefile variables where the generated
Makefile owns installation or invocation. Generated Continuous Integration
workflows use shared actions for Rust setup and coverage so local and hosted
execution stay aligned.

## Consequences

The generated Makefile remains the primary developer interface, but individual
lint tiers can be run directly when narrowing failures. Rust-only tooling is
not rendered for Python-only projects. The repository tests assert key
generated file contracts instead of adding a snapshot framework to this branch.

## Addendum (2026-09-28): plain Pylint on the baseline interpreter

The Pylint tier no longer runs through the PyPy-backed `pylint-pypy-shim`
runner. PyPy 8 implements Python 3.12, uv ships it as a managed interpreter,
and Pylint 4.0.9 runs on it without the shim's patch. Generated projects run a
pinned `pylint==$(PYLINT_VERSION)` through `uv tool run --managed-python`.
`PYLINT_PYTHON` follows the `python_version` answer: `pypy@3.12` for a 3.12 or
older baseline, and CPython at the baseline for anything newer, because no
managed PyPy parses Python 3.13 or later syntax. The generated Pylint policy no
longer disables `syntax-error`, so a module the interpreter cannot parse fails
the lint instead of being skipped. `tests/test_generated_pylint_tier.py`
renders both shapes and runs the rendered command end to end.

## Addendum (2026-10-15): Python 3.12 baseline and expanded quality gates

Generated projects now require Python 3.12 or newer. Baseline Pylint runs on
PyPy 3.12 when the selected baseline is exactly 3.12 and on CPython at the
selected baseline when it is higher.

The generated `lint` aggregate includes Ruff, Interrogate, baseline and DF12
Pylint, Ambrleaks, Skylos, Vulture, duplication detection, and GitHub Actions
validation. Rust-enabled projects also run rustdoc, Clippy, and Whitaker.
Formatting includes Ruff, optional Rust formatting, and mdtablefix;
`markdownlint` also runs repository-wide spelling.

CI provisions Go 1.27 for Actionlint 1.7.12, whose minimum is Go 1.25, with
module caching disabled. It also provisions stable Rust/Cargo for installing
mdtablefix in both generated variants. The Rust lint and test cache uses the
`rust_extension -> target` workspace and remains conditional on the Rust
extension. Existing generated projects that record a Python baseline below 3.12
must update that answer before applying the next applicable template release;
see the [migration guide](../migrating-to-python-3.12.md).

## Addendum (2026-10-16): composite-action validation boundary

`action-validator` validates action metadata. The generated
`scripts/action_workflow.py` adapter projects composite actions into a temporary
`workflow_dispatch` workflow so Actionlint can validate their executable steps
and expressions. It preserves declared string inputs and the composite steps.
Node and Docker actions produce no projection and remain under
`action-validator` metadata validation. File, YAML, and action-shape errors
return status 1 with a diagnostic on standard error; a valid non-composite
action returns status 0 without workflow output.

This boundary keeps action metadata validation separate from executable
workflow validation. The developer guide documents its operational invocation,
and the generated adapter tests cover projection, skipped action types, and
error diagnostics.

## Addendum (2026-12-06): Trove classifier validation

PyPI validates Trove classifiers only at upload, so a generated project could
build, pass every gate, and still have its release rejected. Issue
[#140](https://github.com/leynos/agent-template-python/issues/140) added two
gates, and the generated `lint` aggregate listed in the Context and Decision
sections above now includes the first:

- `check-metadata` runs `scripts/check_package_metadata.py source` against
  `[project].classifiers`. It is the first prerequisite of `lint`, and it runs
  before `build` in `all` and in generated CI. It runs through
  `uv run --only-group dev` and never builds the project, because hatchling
  stops at the first unknown classifier and would hide the rest.
- `check-dist-metadata` runs the `dist` command over built wheels and source
  distributions. The release workflow runs the same check on the downloaded
  artefacts before it creates the GitHub release or uploads a wheel. It is not
  part of `lint`, because it needs built distributions.

Both checks read the vocabulary from `trove-classifiers`, a `dev`-group
dependency pinned in `pyproject.toml` (`trove-classifiers==2026.9.21.13`)
rather than as a Makefile tool variable. The checker imports it as a library,
so the project's lockfile manages it with the other development dependencies,
and Dependabot proposes vocabulary updates. It is never a runtime dependency.
Existing generated projects follow the
[migration guide](../migrating-to-classifier-validation.md).
