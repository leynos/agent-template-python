# Migrating generated projects to classifier validation

## Who should read this

Maintainers of projects generated before PyPI Trove classifier validation was
added to the template should read this before running `copier update`. After
the update, `make lint`, `make all`, and generated CI reject unknown,
deprecated, and duplicate classifiers in `pyproject.toml`. The release workflow
also rejects them in the built wheels before it creates a GitHub release or
uploads anything. A project whose classifiers are already valid needs no code
changes. The rationale is recorded in the
[ADR-001 addendum](adrs/adr-0001-template-quality-gates.md#addendum-2026-12-06-trove-classifier-validation).

## Impact at a glance

| Priority    | Area                 | What to do                                                                                                                |
| ----------- | -------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| Required    | Classifiers          | Fix every classifier that `make check-metadata` reports.                                                                  |
| Required    | Lockfile             | Lock and commit the new `trove-classifiers` dev dependency.                                                               |
| Recommended | Customized Makefile  | If customized, keep `check-metadata` first in `lint` and before `build` in `all`, and keep `build-release` on `uv build`. |
| Recommended | Customized workflows | If customized, keep the CI step before `make build` and the release check before publishing.                              |
| Recommended | Vocabulary pin       | Merge Dependabot updates to the `trove-classifiers` pin as PyPI changes its vocabulary.                                   |

_Table 1: Obligations when updating to the classifier-validation template._

## 1. Update the project from the template

Run `copier update` and review the proposed changes. The update adds
`scripts/check_package_metadata.py`, its tests, two Make targets, a CI step,
and a release step. Resolve conflicts while keeping project-specific code and
configuration.

## 2. Lock the new development dependency

The update adds the classifier vocabulary to the `dev` dependency group. It is
never a runtime dependency of the package.

### Before: dev group

<!-- tested-example: dev-group-before -->
```toml
[dependency-groups]
dev = [
    "pytest",
    # ...
]
```

### After: dev group

<!-- tested-example: dev-group-after -->
```toml
[dependency-groups]
dev = [
    "pytest",
    # ...
    "trove-classifiers==2026.9.21.13",
]
```

Run `uv lock`, then commit both `pyproject.toml` and `uv.lock`, so CI and the
release workflow use the same vocabulary as local checks.

## 3. Fix the declared classifiers

Run `make check-metadata`. It installs only the `dev` group and never builds
the project, so it reports every problem at once. Replace each unknown
classifier with one from the [official list](https://pypi.org/classifiers/),
use the replacement named for each deprecated classifier, and remove duplicates.

### Before: classifiers

<!-- tested-example: classifiers-before -->
```toml
classifiers = [
    "Framework :: Falcon",
    "Programming Language :: Python :: 3",
    "Programming Language :: Python :: 3",
]
```

### After: classifiers

<!-- tested-example: classifiers-after -->
```toml
classifiers = [
    "Programming Language :: Python :: 3",
]
```

## 4. Review customized Make targets and workflows

If the project's `Makefile` was customized, keep `check-metadata` before every
target that builds the project. Hatchling stops at the first unknown
classifier, so a build that runs first hides the remaining problems.

### Before: Makefile

<!-- tested-example: makefile-before -->
```make
all: check-python-sources build check-fmt lint typecheck test
lint: lint-python dead-code duplication lint-actions
build-release:
	$(UV_ENV) $(UV) run python -m build --sdist --wheel
```

### After: Makefile

<!-- tested-example: makefile-after -->
```make
all: check-python-sources check-metadata build check-fmt lint typecheck test
lint: check-metadata lint-python dead-code duplication lint-actions
build-release:
	$(UV_ENV) $(UV) build --out-dir "$(DIST_DIR)"
```

`build-release` now uses `uv build`, which needs no separately installed build
frontend. Run `make build-release check-dist-metadata` to check the classifiers
that a local build ships. If the workflows were customized, keep the CI
`Check package metadata` step before `Install code`. Keep the release
workflow's metadata check before the steps that create the GitHub release and
upload wheels.

## What does not need to change

Valid classifiers, an empty `classifiers` list, and an omitted `classifiers`
key all pass unchanged. Projects that list `classifiers` in `[project].dynamic`
keep their build-backend configuration. The source check reports that it cannot
inspect them, and the built-artefact check covers them. Runtime dependencies,
package code, and tests outside the new script are not affected.

## Migration checklist

- [ ] Run `copier update` and resolve conflicts.
- [ ] Run `uv lock` and commit `pyproject.toml` and `uv.lock`.
- [ ] Run `make check-metadata` and fix every reported classifier.
- [ ] Confirm that `check-metadata` precedes building in a customized
      `Makefile`.
- [ ] Run `make build-release check-dist-metadata`.
- [ ] Run `make all`.

## Common errors and fixes

<!-- tested-example: diagnostic-unknown -->
```text
pyproject.toml: unknown classifier 'Framework :: Falcon' (not in trove-classifiers 2026.9.21.13)
```

The classifier is not on PyPI's list, and PyPI would reject the upload with
`400 Bad Request`. Choose a listed classifier or remove it.

<!-- tested-example: diagnostic-deprecated -->
```text
pyproject.toml: deprecated classifier 'Framework :: Django CMS :: 4.2'; use 'Framework :: Django CMS :: 5.0' instead
```

PyPI has retired the classifier. Use the named replacement.

<!-- tested-example: diagnostic-duplicate -->
```text
pyproject.toml: duplicate classifier 'Programming Language :: Python :: 3' (declared 2 times)
```

Remove the repeated entry.

<!-- tested-example: diagnostic-no-distributions -->
```text
no wheels or source distributions found to check
```

`make check-dist-metadata` ran before anything was built. Run
`make build-release` first, or set `DIST_DIR` to the directory that holds the
distributions.
