# WP-07 ruling 43 evidence

Candidate code and tests are at `c4ee0a578d5ffc0608ea3e0a475de50fb6dd12d5`. This evidence commit adds only the files in this directory to that tested commit. The published PR predecessor is `ee307326f25750869f834cb8c9501d85c23415b0`. [Ruling 43](https://github.com/FBAMBOO/eaief-product/issues/27#issuecomment-7390490272)

[Prepared PR description](prepared-pr.md) · [Publication observations](publication-observations.json) · [Complete local results](local-results.json) · [Completed hosted jobs and original log digests](hosted-results.json) · [Hosted diagnosis](hosted-diagnosis.md) · [All 26 jobs and PostgreSQL slowest items](hosted-durations.md) · [Test names](test-names.md)

The compressed baseline logs and JUnit reports retain the raw preparations, delivered outcomes and timing of both schedules. The separate candidate records include the changed-dependency controls and PostgreSQL 14 verification. The full local suite ran with coverage and the repository watchdog. Its result was **2020 passed, 21 skipped, 100 deselected in 2882.98s** with 93.30% coverage. All 412 PostgreSQL cases passed.

The additional complete local two-worker PostgreSQL 14/Python 3.11 configuration reported **1 failed, 2019 passed, 21 skipped in 1584.85s**. All 412 PostgreSQL cases passed. The failing SQLite registry installation emitted an administrative timeout in its operation phase. [Before-teardown signal and database snapshot](https://github.com/FBAMBOO/eaief-product/issues/26#issuecomment-7391647559) · [Original full log](https://github.com/FBAMBOO/eaief-product/issues/26#issuecomment-7391926064) · [Two-worker results](distributed-results.json)

The 26 final hosted jobs are for `ee30732`. The job URLs in the JSON identify their original attempt. The prepared report uses nine section 6 headings, the fourteen criterion rows and test IDs from the candidate collection. The preceding live PR description is preserved as received with SHA-256 `4d384e88747cda76545ca7ea2b77a216e7ca5382184da9fadee884ef25a67506`. [Original PR](https://github.com/FBAMBOO/eaief-product/pull/29)
