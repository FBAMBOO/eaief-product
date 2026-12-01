# Local capacity and recovery verification

Use the verified service interpreter and PostgreSQL 16.16. `collect` runs four digest-bound instruments and the four deployment profile management checks sequentially. Supply a new output directory. The default window is 18 seconds. It retains the input inventory, standard output, raw observations and report.

```powershell
& $servicePython -I -B ops/qualification/benchmark.py collect --verified .runtime/verified --pg $pgBin --out $newRun
& $servicePython -I -B ops/qualification/benchmark.py report --verified .runtime/verified --out $newRun
```

`report` recomputes results from per-request arrival, queue and completion times, native audit records and effect counts. `graph` covers three object cardinalities, edge multipliers and concurrency. `reference_tiers` covers three object scales, two execution modes and three concurrency levels. Database recovery uses two isolated PostgreSQL instances. Report CPU seconds, disk bytes, elapsed time, peak backlog and reference targets. Site budgets, currency, contracted rates and remote recovery require separate evidence.
