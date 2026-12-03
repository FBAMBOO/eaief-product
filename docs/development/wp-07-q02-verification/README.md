# Q02 verification under ruling 40(e)

Selected source `04ff18c600b0a34ee5823a41b89a8ac968d6d814`. The development-only selection rule at `f81bda7` picked `lexical-first` from three candidates evaluated on SQLite. The source and its commit ID were published before any revised run on S1 or the hold-out. The rule was revised after the original S1 result had been seen. [Selected rule on PR #29](https://github.com/FBAMBOO/eaief-product/pull/29#issuecomment-7388198011) · [First frozen measurement](https://github.com/FBAMBOO/eaief-product/issues/27#issuecomment-7387788632)

## Measured results

Each cell below gives relevant hits at k=1, 5 and 10. The precision denominators are 122, 610 and 1,220. Each recall denominator is 192. The individual archives retain the exact ordered IDs, hexadecimal scores, achieved counts, shortfalls and query-level differences.

| Set | Store | Lexical | Vector | Hybrid | Ordered lists and scores matching SQLite |
|---|---|---|---|---|---:|
| development | SQLite | 96 / 96 / 96 | 95 / 96 / 96 | 96 / 96 / 96 | 1,098/1,098 |
| development | PostgreSQL 14 | 96 / 96 / 96 | 95 / 96 / 96 | 96 / 96 / 96 | 1,098/1,098 |
| development | PostgreSQL 19 | 96 / 96 / 96 | 95 / 96 / 96 | 96 / 96 / 96 | 1,098/1,098 |
| s1 | SQLite | 96 / 96 / 96 | 84 / 107 / 107 | 96 / 98 / 107 | 1,098/1,098 |
| s1 | PostgreSQL 14 | 96 / 96 / 96 | 84 / 107 / 107 | 96 / 98 / 107 | 1,098/1,098 |
| s1 | PostgreSQL 19 | 96 / 96 / 96 | 84 / 107 / 107 | 96 / 98 / 107 | 1,098/1,098 |
| holdout | SQLite | 96 / 96 / 96 | 96 / 96 / 96 | 96 / 96 / 96 | 1,098/1,098 |
| holdout | PostgreSQL 14 | 96 / 96 / 96 | 96 / 96 / 96 | 96 / 96 / 96 | 1,098/1,098 |
| holdout | PostgreSQL 19 | 96 / 96 / 96 | 96 / 96 / 96 | 96 / 96 / 96 | 1,098/1,098 |

Raw evidence is in the nine compressed observations. The three S1 and three hold-out archives each came from one invocation at the selected source. The execution journal records their order. An independent SQL left join from every question through the delivered hits to the frozen judgements reproduced the precision and recall numerators and denominators, returned counts, shortfalls and per-query differences in all 81 set/store/method/cutoff comparisons. The selected default on SQLite also reproduced its preregistered development run byte for byte at the observation-row level.

## Acceptance outcome

| Store | Original S1 lexical lists preserved | S1 frozen threshold at k=1 / 5 / 10 |
|---|---:|---|
| sqlite | 366/366 | 89 / 104 / 107 |
| pg14 | 366/366 | 89 / 104 / 107 |
| pg19 | 366/366 | 89 / 104 / 107 |

- s1, sqlite, k=5 failed frozen precision/recall.

- s1, pg14, k=5 failed frozen precision/recall.

- s1, pg19, k=5 failed frozen precision/recall.

At k=5, precision was 98/610 against the required 104/610 and recall was 98/192 against 104/192. All 610 slots were filled. On the hold-out each of the 122 queries returned the same number of relevant hits as lexical at each cutoff.

## Returned counts and shortfall

| Set | Store | Method | Returned (k=1 / 5 / 10) | Shortfall |
|---|---|---|---|---|
| development | sqlite | lexical | 120 / 600 / 1200 | 2 / 10 / 20 |
| development | sqlite | vector | 122 / 610 / 1220 | 0 / 0 / 0 |
| development | sqlite | fused | 122 / 610 / 1220 | 0 / 0 / 0 |
| development | pg14 | lexical | 120 / 600 / 1200 | 2 / 10 / 20 |
| development | pg14 | vector | 122 / 610 / 1220 | 0 / 0 / 0 |
| development | pg14 | fused | 122 / 610 / 1220 | 0 / 0 / 0 |
| development | pg19 | lexical | 120 / 600 / 1200 | 2 / 10 / 20 |
| development | pg19 | vector | 122 / 610 / 1220 | 0 / 0 / 0 |
| development | pg19 | fused | 122 / 610 / 1220 | 0 / 0 / 0 |
| s1 | sqlite | lexical | 120 / 600 / 1200 | 2 / 10 / 20 |
| s1 | sqlite | vector | 122 / 610 / 1220 | 0 / 0 / 0 |
| s1 | sqlite | fused | 122 / 610 / 1220 | 0 / 0 / 0 |
| s1 | pg14 | lexical | 120 / 600 / 1200 | 2 / 10 / 20 |
| s1 | pg14 | vector | 122 / 610 / 1220 | 0 / 0 / 0 |
| s1 | pg14 | fused | 122 / 610 / 1220 | 0 / 0 / 0 |
| s1 | pg19 | lexical | 120 / 600 / 1200 | 2 / 10 / 20 |
| s1 | pg19 | vector | 122 / 610 / 1220 | 0 / 0 / 0 |
| s1 | pg19 | fused | 122 / 610 / 1220 | 0 / 0 / 0 |
| holdout | sqlite | lexical | 120 / 600 / 1200 | 2 / 10 / 20 |
| holdout | sqlite | vector | 122 / 610 / 1220 | 0 / 0 / 0 |
| holdout | sqlite | fused | 122 / 610 / 1220 | 0 / 0 / 0 |
| holdout | pg14 | lexical | 120 / 600 / 1200 | 2 / 10 / 20 |
| holdout | pg14 | vector | 122 / 610 / 1220 | 0 / 0 / 0 |
| holdout | pg14 | fused | 122 / 610 / 1220 | 0 / 0 / 0 |
| holdout | pg19 | lexical | 120 / 600 / 1200 | 2 / 10 / 20 |
| holdout | pg19 | vector | 122 / 610 / 1220 | 0 / 0 / 0 |
| holdout | pg19 | fused | 122 / 610 / 1220 | 0 / 0 / 0 |

## Hold-out differences against lexical

| Store | k | Gains | Losses | Unchanged queries |
|---|---:|---|---|---:|
| sqlite | 1 | None | None | 122 |
| sqlite | 5 | None | None | 122 |
| sqlite | 10 | None | None | 122 |
| pg14 | 1 | None | None | 122 |
| pg14 | 5 | None | None | 122 |
| pg14 | 10 | None | None | 122 |
| pg19 | 1 | None | None | 122 |
| pg19 | 5 | None | None | 122 |
| pg19 | 10 | None | None | 122 |

## Named S1 regressions and positive controls

Values are the selected hybrid relevant-hit count minus lexical on the same query. The seven original first-place losses must recover to zero or better. Original gains at five and ten must retain their measured increase.

| Query | k | First SQLite result | Required | Selected SQLite | PG14 | PG19 |
|---|---:|---:|---:|---:|---:|---:|
| birch-delivery-direct | 1 | -1 | +0 | +0 | +0 | +0 |
| cedar-delivery-direct | 1 | -1 | +0 | +0 | +0 | +0 |
| elm-delivery-direct | 1 | -1 | +0 | +0 | +0 | +0 |
| hazel-delivery-direct | 1 | -1 | +0 | +0 | +0 | +0 |
| maple-inspection-direct | 1 | -1 | +0 | +0 | +0 | +0 |
| oak-delivery-direct | 1 | -1 | +0 | +0 | +0 | +0 |
| spruce-delivery-direct | 1 | -1 | +0 | +0 | +0 | +0 |
| alder-inspection-direct (original PG k=5 loss) | 5 | +1 | +1 | +0 | +0 | +0 |
| birch-inspection-direct (original PG k=5 loss) | 5 | +1 | +1 | +0 | +0 | +0 |
| cedar-inspection-direct (original PG k=5 loss) | 5 | +1 | +1 | +0 | +0 | +0 |
| hazel-inspection-direct (original PG k=5 loss) | 5 | +1 | +1 | +1 | +1 | +1 |
| larch-inspection-direct (original PG k=5 loss) | 5 | +1 | +1 | +0 | +0 | +0 |
| pine-inspection-direct | 5 | +1 | +1 | +1 | +1 | +1 |
| spruce-inspection-direct (original PG k=5 loss) | 5 | +1 | +1 | +0 | +0 | +0 |
| willow-inspection-direct (original PG k=5 loss) | 5 | +1 | +1 | +0 | +0 | +0 |
| alder-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| birch-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| cedar-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| hazel-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| larch-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| maple-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| oak-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| pine-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| rowan-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| spruce-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |
| willow-inspection-direct | 10 | +1 | +1 | +1 | +1 | +1 |

The seven original first-place losses recovered. All eleven original top-ten gains were retained. Two of the eight top-five gains survived. In the other six, the relevant inspection card moved from third to fourth in the vector list and fell outside the delivered fused five. The following ranks come directly from the archives. The selected rankings and scores were identical on all three stores.

| S1 query | Relevant document | First SQLite vector rank | Selected vector rank | First SQLite hybrid rank | Selected hybrid rank |
|---|---|---:|---:|---:|---:|
| alder-inspection-direct | alder-inspection-card | 3 | 4 | 5 | Outside top five |
| birch-inspection-direct | birch-inspection-card | 3 | 4 | 5 | Outside top five |
| cedar-inspection-direct | cedar-inspection-card | 3 | 4 | 5 | Outside top five |
| hazel-inspection-direct | hazel-inspection-card | 3 | 3 | 4 | 5 |
| larch-inspection-direct | larch-inspection-card | 3 | 4 | 5 | Outside top five |
| pine-inspection-direct | pine-inspection-card | 3 | 3 | 5 | 5 |
| spruce-inspection-direct | spruce-inspection-card | 3 | 4 | 5 | Outside top five |
| willow-inspection-direct | willow-inspection-card | 3 | 4 | 5 | Outside top five |

The first PostgreSQL 14 controls hit three unexpected administrative deadlines in `Identity.bootstrap` before reaching the retrieval assertions. The phase and commit outcome are unknown. The unchanged controls subsequently ran against a separate database on the same server. The issue holds the original log. The control record lists individual outcomes, elapsed time and digests for the original run and retry. [Issue #26 occurrence](https://github.com/FBAMBOO/eaief-product/issues/26#issuecomment-7388292442) · [Independent controls](control-results.json)

## Independent controls and remaining work

The selected-rule vector conformance, equal/last-bit/k-boundary controls and hidden-only versus absent SQL traces passed on SQLite (4/4), PostgreSQL 14 on retry (3/3) and PostgreSQL 19 (3/3). The near-tie test includes a squared distance that is strictly greater than one but whose reported score rounds to the same binary64 value. Each native store nevertheless returned the mathematically nearer ID.

Local merge `cad0891` incorporated main `7de08b3`. The sole conflict combined the imports for deadline phase diagnostics and the ordinary retrieval code. The source of `Enforcement.change` has the same syntax tree as main. All 26 jobs on remediation head `8bac7aa` passed. The longest jobs took 13m 36s core, 20m 23s complete PostgreSQL, and 3m 45s for proof. The linked side-by-side table contains the 25 whole-test timings of both PostgreSQL 14 jobs. [PostgreSQL 14 comparison](pg14-top25.md)

Ruling 40(e) stopped work at these observations. A complete default suite and a hosted checkpoint-3 attempt at the selected revision remain outstanding. The PostgreSQL time limit, optional statistics capability, concurrent writer and deadline ceiling, and the audit/notice guide amendment under ruling 41 remain open. The published PR head is `8bac7aa`.

From this directory, run `sha256sum -c SHA256SUMS` and `python verify_archive.py` to recount the saved observations without issuing retrieval requests.
