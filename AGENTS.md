# EAIEF development instructions

## Investigate defects and containment separately

When a functional gap, a failed test or a remediation task is identified, record the triggering conditions, expected behavior and observed result on the task card or in its evidence record.

Start two parallel searches for relevant GitHub implementations. At the point of failure, investigate how the error arises and how that step could produce the correct result directly. At the point of containment, investigate how to withhold an erroneous result while allowing a supported result through. Continue local reproduction, diagnosis, repair and other eligible work during the searches.

Read candidate source code and tests. Record the repository, commit or tagged version, applicable technique and its limits. Reuse existing research for the same failure and investigate uncovered stages. If a search yields no suitable implementation, record the search terms, projects reviewed and reasons.

Test a proposed change against both an original failure and a valid positive control. Retain the raw result and the delivered result separately. Apply the established independent verification procedure and document why the change was adopted or discarded.

In case 041 the index could identify that the requested pair had no applicable final finding, while the model still returned a definitive answer. Investigate both the model's initial use of the evidence and the delivery check. Verify the two subject identifiers, the authority and status of the record, and the support for the specific conclusion. A correct refusal on an unsupported claim and delivery of a supported positive are separate outcomes.

## English reference environment

Use English synthetic or appropriately licensed public inputs for development. Keep actual site data, connection details, credentials and original custody materials outside this repository. Treat earlier acceptance as historical context. Any claim of English conformance requires an English candidate, an applicable protocol, fresh observations and independent verification.

## Platform scope

For the current EAIEF 3 development cycle (WP-08 through WP-20) the only supported platform is Linux. Windows and macOS adaptation, compatibility and testing are out of scope by the owner's decision of 2026-12-05, which supersedes the Linux and Windows scope of 2026-12-02. CI covers Linux only, and Windows or macOS compatibility, test execution and CI results are not acceptance criteria or review blockers. Do not spend effort reproducing, diagnosing, debugging or adding test coverage for Windows-specific or macOS-specific behaviour. Windows-only issues and diagnostic work stay deferred unless the defect is independently reproduced on Linux and affects core Linux correctness. Keep core modules platform-agnostic where practical, as the architecture requires; do not write Windows-specific or macOS-specific shims, workarounds or platform checks.

## EAIEF 3 redesign

The product is being rebuilt as a general-purpose framework. The binding documents are:

- `docs/review/technical-review.md`: findings on the 2026-12-01 export and what is carried forward.
- `docs/architecture/architecture.md`: architecture and technical design.
- `docs/acceptance/acceptance-framework.md`: test layers, scenarios, acceptance criteria and the review procedure.
- `docs/development/development-manual.md`: workflow, engineering and testing standards, report formats.
- `docs/development/work-packages.md`: the twenty work packages and their acceptance criteria.

Work on one work package per branch (`wp/NN-short-name`) and one pull request. The Architect authorises merges.
Where these documents conflict with material under `reference-inputs/`, `baseline-revisions/` or the legacy
README and HANDOFF files, these documents take precedence.

## Repository commands

- Install the locked development environment with `uv sync --locked --extra dev`.
- Run `uv run ruff check`, `uv run ruff format --check`, `uv run mypy --strict src/eaief` and `uv run pytest`.
- Build release artifacts with `uv run python -m build --no-isolation`.
