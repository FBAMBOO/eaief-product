# EAIEF

EAIEF is an engineering framework for evidence-backed AI agents. It controls how an agent obtains context, attributes a claim to a source, proposes an action, records a decision and verifies the outcome. The repository includes the product implementation, adapters, contracts, engineering specifications and synthetic tests.

## Development handoff

The `main` branch contains the source and pending engineering scripts from the paused development workspace. The `trial/044-typed-claims` branch adds the four candidate files for typed claim verification. Use that branch to continue the 044 experiments. Promotion requires a new evaluation of the English candidate.

| Location | Contents |
| --- | --- |
| `src/eaief/` | Product services, context assembly and delivery, policy enforcement, execution, storage and workspace views |
| `adapters/`, `contracts/`, `integrations/` | Source and host interfaces, integration logic and schema references |
| `reference-inputs/` | Portable interface definitions, reference implementations and the licensed vocabulary they use |
| [Requirements specification](reference-inputs/F11/input_v1/baseline/EAIEF_Research_Requirements_v1.0_en.md) | English engineering reference with the original line numbering, backed by the [semantic obligations](reference-inputs/F11/review/semantic_obligations.tsv) and [functional requirement criteria](reference-inputs/F11/review/product_fr_review.tsv) |
| `tests/`, `labs/`, `experiments/` | Test programs, synthetic checks and experimental drivers |
| `ops/` | Workspace entry points, candidate builders, evaluation runners and independent verification programs |
| `baseline-revisions/CR-F2-005/` | English engineering reference, task cards, dependency graph and acceptance specifications |
| [Handoff and open work](HANDOFF.md) | Branches, interrupted experiments, open gates, runtime prerequisites and the scope of the acceptance reset |

## Check a fresh checkout

Use Python 3.12 with the pinned checkout dependencies. From the repository root, create a virtual environment and run the following commands with its interpreter. Package installation can use an approved offline wheelhouse. The checks compile Python source in memory, validate the dependency graph and parser inputs, and exercise synthetic cases using temporary SQLite databases and a loopback HTTP service.

```shell
python -m pip install -r requirements-checkout.txt
python -I -B -X utf8 tools/check_checkout.py
```

For the candidate, check out `trial/044-typed-claims` and repeat the command. The result identifies exactly which suites ran. Record new evaluation outputs in a controlled local workspace.

To check the English confirmation form in a browser, install Playwright 1.64.1 and its Chromium browser in a local test environment. Run `python -I -B tools/check_workbench_export.py`. If Chromium is already installed, pass its executable path with `--browser`. The check enters a synthetic response at desktop and mobile widths, exports it, verifies the JSON and checks that the page made no network requests.

## Run the product workspace

The Windows PowerShell launcher accepts a machine-specific JSON file through `-RuntimeConfig`. Copy the [configuration example](tools/runtime-config.example.json) to a private local directory. Install the [service dependencies](requirements-service.txt) in the service interpreter. Configure the service, validator, query and dbt interpreters, PostgreSQL binaries, the checkout's `reference-inputs` directory, reporting packages and schemas on the receiving machine. Relative paths resolve against the configuration file. The original launcher also requires a locally registered set of reviewed views and a matching integration bundle. Generate and independently verify those materials for the English candidate before using the launcher.

```powershell
./ops/open_workspace.ps1 -IsolatedDevelopment -RuntimeConfig $runtimeConfig
```

For the full evaluation, prepare fresh synthetic fixtures, independently freeze the expected outcomes and record the version, permissions, runtime, measurement protocol and evidence for each run. The language-sensitive and signature-bound checks require fresh English acceptance. See [the handoff](HANDOFF.md).
