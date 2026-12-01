# Development and acceptance requirements for CR-F2-004

This predecessor revision defined the generic product's task cards, F2 technical freeze, F3 isolated reference pilot and F4 acceptance. Use CR-F2-005 for the subsequent reference policy. The English text preserves the engineering scope without carrying forward any language-sensitive sign-off.

| Scope | Requirement |
| --- | --- |
| Task cards | Execute all 160 cards using their specified inputs, operations, dependencies, deliverables, tests and independent reviews. For synthetic data, register the source, generator or version, seed and digest. For public data, check license, attribution and distribution restrictions. Synthetic inputs are available when the license is unsuitable. |
| F2 | Assess all 14 ADRs against the applicable proof-of-concept exit criteria, alternatives, costs, licensing, direct and indirect questions and independent findings. Bind each qualification to an actual isolated reference instance. Support claims about a vendor, platform or distribution require evidence for that implementation. |
| F3 | Verify the CAP01 and CAP02 slices, access authorization, execution and acceptance on one named read-only reference instance. Cover the applicable P01–P08 requirements, the path without an ontology, an independent answer key, auditing, source readback and revocation. |
| F4 | Test all six capabilities and scenarios, four access patterns, three controls and three ontology configurations. Verify 80 functional requirements, 54 cases, 18 acceptance criteria, 14 proofs of concept, 32 findings and applicable P0/P1 corrections. The 24 × 14 × 3 matrix requires actual observations, business scoring, independent ratings, adjudication and preregistered thresholds. Exercise four deployment modes and representative adapters in the reference environment. |
| F5 | Each site independently verifies its deployment qualification, accountable roles, region and key management, business and operating commitments, recovery, launch and rollback window. Reassess the site's required integration and deployment qualifications. |

Task identifiers and direct dependencies are preserved. The scheduler rechecks the subject, version, operation, period, data, criteria, independent observation and applicable authorization. Synthetic identities cannot sign for human reviewers. Two results from a common source do not establish an independent review.

[Task cards](tasks/session_cards.json) · [Dependency graph](dispatch/dag.json) · [Scope registry](gates/scope_registry.json) · [Proof-of-concept exit criteria](gates/poc_exit.json) · [Acceptance criteria](acceptance.json)
