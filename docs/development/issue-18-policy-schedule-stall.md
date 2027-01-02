# Issue 18 investigation

## Trigger and disposition

The 2026-12-02 decision defers macOS and the stall observed only on that platform. The cause remains
undetermined and the original stall remains unresolved. Reopen the issue if the same silence appears
on Linux or Windows. The issue records 47 Linux repetitions without a stall and no sightings on
either supported platform. [Owner's scope decision and original observations](https://github.com/FBAMBOO/eaief-product/issues/18).

Two hosted core jobs ran plain pytest against SQLite. The last complete line in each was
`tests/resilience/test_policy_decision_window.py`. Collection places the policy schedules next.
The expected outcome was a result or a bounded failure identifying the stalled test. Instead, the
jobs emitted no further test output until cancellation. Each runner then terminated two Python
processes. Neither log identified the test, its pending await or a product defect.

| Run / cancelled job | Python | Last line (UTC) | Cancellation (UTC) | Silence |
| --- | --- | --- | --- | --- |
| [46937418011 / 143662568488](https://github.com/FBAMBOO/eaief-product/actions/runs/46937418011/job/143662568488) | 3.14 | 18:17:33.974 | 18:36:52.195 | 19 min 18 s |
| [46970973664 / 143785205184](https://github.com/FBAMBOO/eaief-product/actions/runs/46970973664/job/143785205184) | 3.12 | 21:12:25.007 | 21:29:44.848 | 17 min 20 s |

## Containment

The search terms were `pytest thread timeout Windows stack dump teardown`. In pytest-timeout 2.4.0 a
timer thread formats other threads' stacks and exits the process. Its subprocess test checks for the
main-thread dump. It needs Python code to run at expiry and omits suspended coroutine frames. The
locked pytest already supplies a native watchdog and requires no new dependency. [pytest-timeout source](https://github.com/pytest-dev/pytest-timeout/blob/2.4.0/pytest_timeout.py)
and [tests](https://github.com/pytest-dev/pytest-timeout/blob/2.4.0/test_pytest_timeout.py).

Pytest 9.2.0 arms CPython's native watchdog around setup, call and teardown. Its subprocess tests
distinguish a diagnostic-only dump from exit status 1. Its exception hook also cancels the timer
after an ordinary assertion fails. The suite re-arms the remaining wall-clock budget before a
potentially stalled finalizer. At 80% of the budget a separate timer reports the node and available
asyncio coroutine chains to the original stderr. At expiry the native watchdog dumps Python thread
stacks and exits even when the event loop cannot run another callback. A blocked interpreter may
prevent the earlier task snapshot. A hard exit can leave partial coverage and JUnit output.
[pytest source](https://github.com/pytest-dev/pytest/blob/9.2.0/src/_pytest/faulthandler.py),
[pytest tests](https://github.com/pytest-dev/pytest/blob/9.2.0/testing/test_faulthandler.py)
and [CPython watchdog limits](https://docs.python.org/3.11/library/faulthandler.html#dumping-the-tracebacks-after-a-timeout).

| Jobs | Successful Linux / Windows wall times in run 46970973664 | Limit per job |
| --- | --- | --- |
| Core Python matrix | 197–479 s | 20 min |
| PostgreSQL | 364–526 s | 25 min |
| Lint, types, build, wheel smoke, dependencies, Cedar, OPA, document parsers | 10–39 s | 5 min |

At the time of this investigation the normal item budget was 60 seconds. PostgreSQL CI used
300 seconds to accommodate the fixture's 240-second container startup allowance. The policy
schedules retained their 3–6 second assertions. CI then had ten core cells, two wheel-smoke
cells, four PostgreSQL cells and seven other jobs. See the [current testing standards](development-manual.md#4-testing-standards)
for the watchdogs and [PostgreSQL partitions](development-manual.md#postgresql-partitions)
for the current parts per cell.

## Raw observations and delivered results

Each synthetic child first runs a healthy item. The stalled item starts a worker blocked on an event
and an asyncio task waiting for a second event. One control stalls in the test body. The other
deliberately fails an assertion before its fixture teardown stalls. Both use the repository's pytest
configuration with the deadline reduced to two seconds. The parent imposes a separate 30-second
subprocess guard and requires the child's own exit code and diagnostics.

| Child | Raw observation on Linux, CPython 3.15.2 | Delivered result |
| --- | --- | --- |
| Stalled call | Healthy item passed. The node, pending task in `unfinished`, main thread and `blocked_worker` were printed. Native timeout 2.000 s. | Child exited 1. The unfinished item had no pass result. |
| Failure followed by stalled teardown | Healthy item passed. The assertion failed. The same task and thread diagnostics were printed in teardown. The native timer reported 1.931 s remaining on the original deadline. | Child exited 1 before the outer guard. Teardown received only the remaining budget. |

Reproduce from the repository root:

```sh
uv run pytest --no-cov -q tests/contract/test_stall_diagnostics.py
uv run pytest --no-cov -v -o faulthandler_timeout=2 \
  tests/contract/probes/stalled_item.py::test_healthy \
  tests/contract/probes/stalled_item.py::test_stall_in_call
uv run pytest --no-cov -v -o faulthandler_timeout=2 \
  tests/contract/probes/stalled_item.py::test_healthy \
  tests/contract/probes/stalled_item.py::test_stall_in_teardown
```

The contract passes both cases. The two direct child commands each exit 1 by design. Raw child stdout,
stderr and local gate logs are retained separately under the ignored `evidence/issue-18/<head>/`.
The same contract runs in the Linux and Windows core matrix. The PR records hosted verification.
