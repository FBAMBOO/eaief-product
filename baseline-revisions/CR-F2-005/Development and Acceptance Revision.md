# Development and acceptance requirements for CR-F2-005

This English engineering reference describes the generic product track for all 160 task cards and gates F2 through F4. The originating revision replaced per-task manual approval, named manual scoring and manually entered execution windows with system registration. Site deployment at F5 has its own acceptance process.

| Scope | Requirement |
| --- | --- |
| Data and authority | Bind synthetic inputs to their generator, seed and content digest. For public inputs, record the source, version, applicable license and purpose. Verify the isolated instance, available permissions, exact operation, budget and dependencies. |
| Independent evaluation | Before running a test, freeze its answer key or its matched candidate and control, costs, safety limits, metrics and decision rule. Run in isolation and have an independent program recompute the outcome from raw inputs and outputs. Record discrepancies and open questions when the decision criterion is unmet. |
| Dispatch and evidence | Record the candidate, protocol digest, execution window, commands, raw observations per key, verifier version and result. Recheck after a scope change, a limit violation or resource expiration. Exercise product approval, denial and withdrawal paths. |
| F2 and F3 | At F2, recalculate the original mandatory criteria, alternatives, open questions and dependencies for each ADR and proof of concept. At F3, run CAP01 and CAP02 against the same read-only reference instance. Bind each slice to its independent standard, readback, audit trail and revocation evidence. |
| F4 | Verify one complete candidate against 80 functional requirements, 54 system cases, 18 acceptance criteria, 6 scenarios, 14 proofs of concept, 32 findings, 6 capabilities, 4 access patterns, 3 control patterns, 3 ontology configurations and 4 deployment modes. Retain evidence, costs and failures for every cell of the 24 × 14 × 3 matrix. The original numerical thresholds apply. |
| F5 and named platforms | Validate support on the actual implementation of each named platform. Handle permissions, launch, rollback, compliance, accountable roles and resources separately for each site. |

The revision preserves all node identifiers and direct dependencies. Reuse requires matching the subject, version, data, actual operation, raw observations, criteria and independent review. New English runs require their own evidence and disposition.

[Task cards](tasks/session_cards.json) · [Dependency graph](dispatch/dag.json) · [Scope registry](gates/scope_registry.json) · [Proof-of-concept exit criteria](gates/poc_exit.json) · [Acceptance criteria](acceptance.json) · [Policy](policy.json) · [Requirements trace](trace.json)
