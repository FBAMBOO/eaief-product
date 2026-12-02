# Migration from v2 to v3

The frozen contracts in `contracts/v2/` supply the source names. Definition targets refer to `$defs` in the v3 bundle unless qualified. Event families expand against the checked-in event catalogue. The final table records the domain contract for each future HTTP projection. REST and OpenAPI are scheduled for WP-15.

## Definitions

| v2 definition | v3 target | Disposition |
|---|---|---|
| `ActionIntent` | `ActionIntent` | The v3 domain contract retains this concept. |
| `AdapterManifest` | `AdapterManifest` | The v3 domain contract retains this concept. |
| `Approval` | `Approval` | The v3 domain contract retains this concept. |
| `ApprovalBinding` | `ApprovalBinding` | The v3 domain contract retains this concept. |
| `ApprovalRequest` | `ApprovalRequest` | The v3 domain contract retains this concept. |
| `ArtifactRef` | `Ref` | Merged. Artefacts share the kernel revision reference. |
| `Assumption` | `Claim` | An assumed claim has explicit epistemic status. |
| `AuthorityScope` | `AuthorityScope` | The v3 domain contract retains this concept. |
| `Budget` | `Budget` | The v3 domain contract retains this concept. |
| `Cmd_accept_handoff` | `AcceptHandoff` | Typed command carries an idempotency key and revision identity. |
| `Cmd_accept_knowledge` | `AcceptKnowledge` | Typed command carries an idempotency key and revision identity. |
| `Cmd_cancel_task` | `CancelTask` | Typed command carries an idempotency key and revision identity. |
| `Cmd_clarify_task` | `ClarifyTask` | Typed command carries an idempotency key and revision identity. |
| `Cmd_create_task` | `CreateTask` | Typed command carries an idempotency key and revision identity. |
| `Cmd_decide_approval` | `DecideApproval` | Typed command carries an idempotency key and revision identity. |
| `Cmd_evaluate_gate` | `EvaluateGate` | Typed command carries an idempotency key and revision identity. |
| `Cmd_handoff_task` | `HandoffTask` | Typed command carries an idempotency key and revision identity. |
| `Cmd_probe_adapter` | `ProbeAdapter` | Typed command carries an idempotency key and revision identity. |
| `Cmd_project_context` | `ProjectContext` | Typed command carries an idempotency key and revision identity. |
| `Cmd_propose_information` | `ProposeInformation` | Typed command carries an idempotency key and revision identity. |
| `Cmd_propose_knowledge` | `ProposeKnowledge` | Typed command carries an idempotency key and revision identity. |
| `Cmd_propose_plan` | `ProposePlan` | Typed command carries an idempotency key and revision identity. |
| `Cmd_propose_relation` | `ProposeRelation` | Typed command carries an idempotency key and revision identity. |
| `Cmd_propose_requirements` | `ProposeRequirements` | Typed command carries an idempotency key and revision identity. |
| `Cmd_publish_knowledge` | `PublishKnowledge` | Typed command carries an idempotency key and revision identity. |
| `Cmd_reconcile_execution` | `ReconcileExecution` | Typed command carries an idempotency key and revision identity. |
| `Cmd_refresh_source` | `RefreshSource` | Typed command carries an idempotency key and revision identity. |
| `Cmd_register_capability` | `RegisterCapability` | Typed command carries an idempotency key and revision identity. |
| `Cmd_register_source` | `RegisterSource` | Typed command carries an idempotency key and revision identity. |
| `Cmd_register_type` | `RegisterType` | Typed command carries an idempotency key and revision identity. |
| `Cmd_release_result` | `ReleaseResult` | Typed command carries an idempotency key and revision identity. |
| `Cmd_report_gap` | `ReportGap` | Typed command carries an idempotency key and revision identity. |
| `Cmd_request_approval` | `RequestApproval` | Typed command carries an idempotency key and revision identity. |
| `Cmd_request_compensation` | `RequestCompensation` | Typed command carries an idempotency key and revision identity. |
| `Cmd_request_execution` | `RequestExecution` | Typed command carries an idempotency key and revision identity. |
| `Cmd_resolve_conflict` | `ResolveConflict` | Typed command carries an idempotency key and revision identity. |
| `Cmd_resume_task` | `ResumeTask` | Typed command carries an idempotency key and revision identity. |
| `Cmd_revoke_approval` | `RevokeApproval` | Typed command carries an idempotency key and revision identity. |
| `Cmd_revoke_knowledge` | `RevokeKnowledge` | Typed command carries an idempotency key and revision identity. |
| `Cmd_revoke_source` | `RevokeSource` | Typed command carries an idempotency key and revision identity. |
| `Cmd_search_information` | `SearchInformation` | Typed command carries an idempotency key and revision identity. |
| `Cmd_start_benchmark` | `removed` | Benchmark administration belongs to the evaluation interface in WP-18. |
| `Cmd_submit_feedback` | `SubmitFeedback` | Typed command carries an idempotency key and revision identity. |
| `Cmd_validate_plan` | `ValidatePlan` | Typed command carries an idempotency key and revision identity. |
| `Cmd_verify_knowledge` | `VerifyKnowledge` | Typed command carries an idempotency key and revision identity. |
| `Condition` | `Predicate` | Task predicates support field comparisons. Rich legacy predicates remain local to payload schemas that use them. |
| `ConflictRecord` | `Conflict` | Competing evidence and resolution status are explicit. |
| `ContextPackage` | `ContextPackage` | The v3 domain contract retains this concept. |
| `ContextSelection` | `ContextItem` | Each selection carries a citation, pin and compression history. |
| `EngineeringPlan` | `removed` | The separate engineering planning object duplicated the general Plan and carried implementation-specific fields. |
| `Event` | `Event` | The v3 domain contract retains this concept. |
| `EventData_approval_changed` | `StateChange` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_audit_denied` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_benchmark_scored` | `removed` | Evaluation scoring belongs to WP-18. No benchmark aggregate is defined in section 5. |
| `EventData_budget_changed` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_conflict_opened` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_context_invalidated` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_context_projected` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_deployment_changed` | `removed` | Deployment configuration is outside the domain state machines and belongs to administration in WP-19. |
| `EventData_execution_transition` | `StateChange` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_gap_changed` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_gate_evaluated` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_handoff_changed` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_information_validated` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_knowledge_transition` | `StateChange` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_model_invoked` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_plan_proposed` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_plan_validated` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_policy_decided` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_receipt_observed` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_requirement_changed` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_result_released` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_source_discovered` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_source_revoked` | `StateChange` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_task_received` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_task_transition` | `StateChange` | Merged. The envelope type selects the matching per-event schema. |
| `EventData_validation_completed` | `RevisionNotice` | Merged. The envelope type selects the matching per-event schema. |
| `Evidence` | `Evidence` | The v3 domain contract retains this concept. |
| `EvidenceRule` | `EvidenceRule` | The v3 domain contract retains this concept. |
| `Execution` | `Execution` | A fenced journal entry identifies the action intent. |
| `ExecutionPlan` | `Plan` | Merged. The revision contains a graph of typed steps. |
| `Feedback` | `Feedback` | The v3 domain contract retains this concept. |
| `Gap` | `Gap` | The v3 domain contract retains this concept. |
| `Handoff` | `Handoff` | The v3 domain contract retains this concept. |
| `InformationObject` | `InformationObject` | The v3 domain contract retains this concept. |
| `JoinSpec` | `removed` | Database-specific join configuration belongs to a structured-query adapter. |
| `Knowledge` | `KnowledgeItem` | Governed knowledge refers to claims and evidence. |
| `ModelObservation` | `ModelObservation` | The v3 domain contract retains this concept. |
| `Operation` | `Operation` | The v3 domain contract retains this concept. |
| `Page` | `removed` | HTTP pagination belongs to the WP-15 projection. Domain aggregates do not prescribe its envelope. |
| `Page_AdapterManifest` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Approval` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_ApprovalRequest` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_ConflictRecord` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_ContextPackage` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Event` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Evidence` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Execution` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Feedback` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Gap` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Handoff` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_InformationObject` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Knowledge` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_ModelObservation` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Operation` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_PlanRecord` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_PolicyDecision` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_ReasoningCertificate` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Receipt` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Relation` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_RequirementProfile` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_RetrievalPlan` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_SourceDescriptor` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_SufficiencyReport` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_TaskSpecification` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_TaskState` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_ToolContract` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_TypeRegistration` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Page_Validation` | `removed` | Transport collection shape is deferred to WP-15. The element maps in this table. |
| `Payload_agent_self` | `Payload_agent_self` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_capability` | `Payload_capability` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_change` | `Payload_change` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_collaboration` | `Payload_collaboration` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_conversation` | `Payload_conversation` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_counterevidence` | `Payload_counterevidence` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_data_asset` | `Payload_data_asset` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_dependency` | `Payload_dependency` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_domain` | `Payload_domain` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_engineering` | `Payload_engineering` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_evaluation` | `Payload_evaluation` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_evidence_description` | `Payload_evidence_description` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_external_claim` | `Payload_external_claim` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_gap` | `Payload_gap` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_goal` | `Payload_goal` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_identity` | `Payload_identity` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_knowledge_claim` | `Payload_knowledge_claim` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_legal_obligation` | `Payload_legal_obligation` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_memory` | `Payload_memory` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_metric` | `Payload_metric` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_observation` | `Payload_observation` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_policy` | `Payload_policy` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_procedure` | `Payload_procedure` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_resource_budget` | `Payload_resource_budget` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_runtime_environment` | `Payload_runtime_environment` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_semantic_mapping` | `Payload_semantic_mapping` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_task_state` | `Payload_task_state` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_time_fact` | `Payload_time_fact` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `Payload_uncertainty` | `Payload_uncertainty` | Built-in revision 1. The packaged schema preserves local dependencies. |
| `PlanProposal` | `ProposePlan` | Commands carry the proposed plan revision. |
| `PlanRecord` | `Plan` | Merged. One immutable plan represents the graph. |
| `PolicyDecision` | `PolicyDecision` | The v3 domain contract retains this concept. |
| `Problem` | `kernel.errors.ProblemDetails` | The kernel renders stable RFC 9457 problems. |
| `ProvenanceStep` | `Provenance` | Bind observation, locator and access decision. |
| `Quality` | `removed` | The generic quality score lacked a defined witness. Evidence, validation and assessments carry the observations. |
| `QueryPlan` | `RetrievalPlan` | Merged. Methods, filters, budgets and stopping rules describe retrieval. |
| `ReasoningCertificate` | `ReasoningCertificate` | The v3 domain contract retains this concept. |
| `Receipt` | `Receipt` | The v3 domain contract retains this concept. |
| `Ref` | `Ref` | The v3 domain contract retains this concept. |
| `Relation` | `Relation` | The v3 domain contract retains this concept. |
| `RequestEnvelope` | `RequestEnvelope` | The original prompt is referenced as its own revision. |
| `Requirement` | `Requirement` | The v3 domain contract retains this concept. |
| `RequirementProfile` | `RequirementProfile` | The v3 domain contract retains this concept. |
| `RequirementProposal` | `ProposeRequirements` | The command carries typed requirement candidates. |
| `RequirementResult` | `SufficiencyReport` | Merged. The report references the unmet gaps and supporting evidence. |
| `Retention` | `removed` | Deployment-specific retention defaults move to governance policy. |
| `RetrievalPlan` | `RetrievalPlan` | The v3 domain contract retains this concept. |
| `RiskVector` | `removed` | Fixed enterprise risk dimensions move to policy rules over action effects, classification and scope. |
| `Scope` | `removed` | A single environment-wide scope mixed authority, workflow and action fields. Each domain record now carries the scope it uses. |
| `SnapshotEntry` | `Snapshot` | Version and observation time identify a source view. |
| `SourceDescriptor` | `Source` | Registration, capabilities and assigned authority are explicit. |
| `SourceRef` | `Provenance` | Merged. The source revision, snapshot and locator travel together. |
| `SufficiencyReport` | `SufficiencyReport` | The v3 domain contract retains this concept. |
| `TaskSpecification` | `TaskSpecification` | The v3 domain contract retains this concept. |
| `TaskState` | `TaskState` | The task revision stores the state as an enumeration. |
| `Temporal` | `Validity` | World and system intervals retain independent bounds. |
| `TemporalBoundary` | `Validity` | Merged. Required starts and optional ends describe bounded or open intervals. |
| `ToolContract` | `Capability` | Input, output, effect and permission declarations describe a capability. |
| `Trust` | `removed` | A composite trust score conflated evidence standing with lifecycle. Those properties are explicit on the assertion. |
| `TypeRegistration` | `TypeDefinition` | Tenant-scoped revision contains a JSON Schema and semantic annotations. |
| `Validation` | `Validation` | The v3 domain contract retains this concept. |

## Events

| v2 event | v3 type or family | Disposition |
|---|---|---|
| `task.received` | `eaief.task.received.v1` | The event identifies the revision changed and references its supporting evidence. |
| `task.transition` | `eaief.task.*_to_*.v1` | Split by the exact declared source and destination state. |
| `source.discovered` | `eaief.source.discovered.v1` | The event identifies the revision changed and references its supporting evidence. |
| `source.revoked` | `eaief.source.*_to_revoked.v1` | Split by the exact declared source and destination state. |
| `information.validated` | `eaief.information.validated.v1` | The event identifies the revision changed and references its supporting evidence. |
| `conflict.opened` | `eaief.conflict.opened.v1` | The event identifies the revision changed and references its supporting evidence. |
| `requirement.changed` | `eaief.requirement.changed.v1` | The event identifies the revision changed and references its supporting evidence. |
| `gap.changed` | `eaief.gap.changed.v1` | The event identifies the revision changed and references its supporting evidence. |
| `gate.evaluated` | `eaief.gate.evaluated.v1` | The event identifies the revision changed and references its supporting evidence. |
| `context.projected` | `eaief.context.projected.v1` | The event identifies the revision changed and references its supporting evidence. |
| `context.invalidated` | `eaief.context.invalidated.v1` | The event identifies the revision changed and references its supporting evidence. |
| `model.invoked` | `eaief.model.invoked.v1` | The event identifies the revision changed and references its supporting evidence. |
| `plan.proposed` | `eaief.plan.proposed.v1` | The event identifies the revision changed and references its supporting evidence. |
| `plan.validated` | `eaief.plan.validated.v1` | The event identifies the revision changed and references its supporting evidence. |
| `policy.decided` | `eaief.policy.decided.v1` | The event identifies the revision changed and references its supporting evidence. |
| `approval.changed` | `eaief.approval.*_to_*.v1` | Split by the exact declared source and destination state. |
| `execution.transition` | `eaief.execution.*_to_*.v1` | Split by the exact declared source and destination state. |
| `receipt.observed` | `eaief.receipt.observed.v1` | The event identifies the revision changed and references its supporting evidence. |
| `validation.completed` | `eaief.validation.completed.v1` | The event identifies the revision changed and references its supporting evidence. |
| `budget.changed` | `eaief.budget.changed.v1` | The event identifies the revision changed and references its supporting evidence. |
| `handoff.changed` | `eaief.handoff.changed.v1` | The event identifies the revision changed and references its supporting evidence. |
| `result.released` | `eaief.result.released.v1` | The event identifies the revision changed and references its supporting evidence. |
| `knowledge.transition` | `eaief.knowledge.*_to_*.v1` | Split by the exact declared source and destination state. |
| `audit.denied` | `eaief.audit.denied.v1` | The event identifies the revision changed and references its supporting evidence. |
| `benchmark.scored` | `removed` | Evaluation scoring belongs to WP-18. No benchmark aggregate is defined in section 5. |
| `deployment.changed` | `removed` | Deployment configuration is outside the domain state machines and belongs to administration in WP-19. |

## Operations

| v2 operation | v3 domain target | Projection |
|---|---|---|
| `accept_handoff` | `AcceptHandoff` | Submit the named domain command through the WP-15 interface. |
| `accept_knowledge` | `AcceptKnowledge` | Submit the named domain command through the WP-15 interface. |
| `cancel_task` | `CancelTask` | Submit the named domain command through the WP-15 interface. |
| `clarify_task` | `ClarifyTask` | Submit the named domain command through the WP-15 interface. |
| `create_task` | `CreateTask` | Submit the named domain command through the WP-15 interface. |
| `decide_approval` | `DecideApproval` | Submit the named domain command through the WP-15 interface. |
| `evaluate_gate` | `EvaluateGate` | Submit the named domain command through the WP-15 interface. |
| `get_adapters` | `AdapterManifest` | Read or list the visible revisions of this type. |
| `get_approval_requests` | `ApprovalRequest` | Read or list the visible revisions of this type. |
| `get_approvals` | `Approval` | Read or list the visible revisions of this type. |
| `get_capabilities` | `Capability` | Read or list the visible revisions of this type. |
| `get_conflicts` | `Conflict` | Read or list the visible revisions of this type. |
| `get_contexts` | `ContextPackage` | Read or list the visible revisions of this type. |
| `get_events` | `Event` | Read or list the visible revisions of this type. |
| `get_evidence` | `Evidence` | Read or list the visible revisions of this type. |
| `get_executions` | `Execution` | Read or list the visible revisions of this type. |
| `get_feedback` | `Feedback` | Read or list the visible revisions of this type. |
| `get_gaps` | `Gap` | Read or list the visible revisions of this type. |
| `get_handoffs` | `Handoff` | Read or list the visible revisions of this type. |
| `get_knowledge` | `KnowledgeItem` | Read or list the visible revisions of this type. |
| `get_model_observations` | `ModelObservation` | Read or list the visible revisions of this type. |
| `get_objects` | `InformationObject` | Read or list the visible revisions of this type. |
| `get_operations` | `Operation` | Read or list the visible revisions of this type. |
| `get_plans` | `Plan` | Read or list the visible revisions of this type. |
| `get_policy_decisions` | `PolicyDecision` | Read or list the visible revisions of this type. |
| `get_reasoning_certificates` | `ReasoningCertificate` | Read or list the visible revisions of this type. |
| `get_receipts` | `Receipt` | Read or list the visible revisions of this type. |
| `get_relations` | `Relation` | Read or list the visible revisions of this type. |
| `get_requirements` | `RequirementProfile` | Read or list the visible revisions of this type. |
| `get_retrieval_plans` | `RetrievalPlan` | Read or list the visible revisions of this type. |
| `get_sources` | `Source` | Read or list the visible revisions of this type. |
| `get_specifications` | `TaskSpecification` | Read or list the visible revisions of this type. |
| `get_sufficiency` | `SufficiencyReport` | Read or list the visible revisions of this type. |
| `get_tasks` | `Task` | Read or list the visible revisions of this type. |
| `get_types` | `TypeDefinition` | Read or list the visible revisions of this type. |
| `get_validations` | `Validation` | Read or list the visible revisions of this type. |
| `handoff_task` | `HandoffTask` | Submit the named domain command through the WP-15 interface. |
| `list_adapters` | `AdapterManifest` | Read or list the visible revisions of this type. |
| `list_approval_requests` | `ApprovalRequest` | Read or list the visible revisions of this type. |
| `list_approvals` | `Approval` | Read or list the visible revisions of this type. |
| `list_capabilities` | `Capability` | Read or list the visible revisions of this type. |
| `list_conflicts` | `Conflict` | Read or list the visible revisions of this type. |
| `list_contexts` | `ContextPackage` | Read or list the visible revisions of this type. |
| `list_events` | `Event` | Read or list the visible revisions of this type. |
| `list_evidence` | `Evidence` | Read or list the visible revisions of this type. |
| `list_executions` | `Execution` | Read or list the visible revisions of this type. |
| `list_feedback` | `Feedback` | Read or list the visible revisions of this type. |
| `list_gaps` | `Gap` | Read or list the visible revisions of this type. |
| `list_handoffs` | `Handoff` | Read or list the visible revisions of this type. |
| `list_knowledge` | `KnowledgeItem` | Read or list the visible revisions of this type. |
| `list_model_observations` | `ModelObservation` | Read or list the visible revisions of this type. |
| `list_objects` | `InformationObject` | Read or list the visible revisions of this type. |
| `list_operations` | `Operation` | Read or list the visible revisions of this type. |
| `list_plans` | `Plan` | Read or list the visible revisions of this type. |
| `list_policy_decisions` | `PolicyDecision` | Read or list the visible revisions of this type. |
| `list_reasoning_certificates` | `ReasoningCertificate` | Read or list the visible revisions of this type. |
| `list_receipts` | `Receipt` | Read or list the visible revisions of this type. |
| `list_relations` | `Relation` | Read or list the visible revisions of this type. |
| `list_requirements` | `RequirementProfile` | Read or list the visible revisions of this type. |
| `list_retrieval_plans` | `RetrievalPlan` | Read or list the visible revisions of this type. |
| `list_sources` | `Source` | Read or list the visible revisions of this type. |
| `list_specifications` | `TaskSpecification` | Read or list the visible revisions of this type. |
| `list_sufficiency` | `SufficiencyReport` | Read or list the visible revisions of this type. |
| `list_tasks` | `Task` | Read or list the visible revisions of this type. |
| `list_types` | `TypeDefinition` | Read or list the visible revisions of this type. |
| `list_validations` | `Validation` | Read or list the visible revisions of this type. |
| `probe_adapter` | `ProbeAdapter` | Submit the named domain command through the WP-15 interface. |
| `project_context` | `ProjectContext` | Submit the named domain command through the WP-15 interface. |
| `propose_information` | `ProposeInformation` | Submit the named domain command through the WP-15 interface. |
| `propose_knowledge` | `ProposeKnowledge` | Submit the named domain command through the WP-15 interface. |
| `propose_plan` | `ProposePlan` | Submit the named domain command through the WP-15 interface. |
| `propose_relation` | `ProposeRelation` | Submit the named domain command through the WP-15 interface. |
| `propose_requirements` | `ProposeRequirements` | Submit the named domain command through the WP-15 interface. |
| `publish_knowledge` | `PublishKnowledge` | Submit the named domain command through the WP-15 interface. |
| `reconcile_execution` | `ReconcileExecution` | Submit the named domain command through the WP-15 interface. |
| `refresh_source` | `RefreshSource` | Submit the named domain command through the WP-15 interface. |
| `register_capability` | `RegisterCapability` | Submit the named domain command through the WP-15 interface. |
| `register_source` | `RegisterSource` | Submit the named domain command through the WP-15 interface. |
| `register_type` | `RegisterType` | Submit the named domain command through the WP-15 interface. |
| `release_result` | `ReleaseResult` | Submit the named domain command through the WP-15 interface. |
| `report_gap` | `ReportGap` | Submit the named domain command through the WP-15 interface. |
| `request_approval` | `RequestApproval` | Submit the named domain command through the WP-15 interface. |
| `request_compensation` | `RequestCompensation` | Submit the named domain command through the WP-15 interface. |
| `request_execution` | `RequestExecution` | Submit the named domain command through the WP-15 interface. |
| `resolve_conflict` | `ResolveConflict` | Submit the named domain command through the WP-15 interface. |
| `resume_task` | `ResumeTask` | Submit the named domain command through the WP-15 interface. |
| `revoke_approval` | `RevokeApproval` | Submit the named domain command through the WP-15 interface. |
| `revoke_knowledge` | `RevokeKnowledge` | Submit the named domain command through the WP-15 interface. |
| `revoke_source` | `RevokeSource` | Submit the named domain command through the WP-15 interface. |
| `search_information` | `SearchInformation` | Submit the named domain command through the WP-15 interface. |
| `start_benchmark` | `removed` | Benchmark administration belongs to the evaluation interface in WP-18. |
| `stream_task_events` | `Event` | Stream the typed envelopes associated with a task. |
| `submit_feedback` | `SubmitFeedback` | Submit the named domain command through the WP-15 interface. |
| `validate_plan` | `ValidatePlan` | Submit the named domain command through the WP-15 interface. |
| `verify_knowledge` | `VerifyKnowledge` | Submit the named domain command through the WP-15 interface. |
