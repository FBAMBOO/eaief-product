# Enterprise AI Agent Information Enrichment Framework (EAIEF)
## Research requirements, architecture design and delivery acceptance specification v1.0

> Enterprise AI Agent Information Enrichment Framework (EAIEF) is the working title of this research. It does not designate an existing industry standard.
>
> Status: research requirements baseline after three rounds of clarification. This specification defines the research and design work required. It makes no claim that technical investigation, development, experiments or acceptance have been completed.

---

## 0. Purpose and use of this specification

This specification consolidates the original research questions, two reference diagrams and 15 requirements confirmed over three rounds. It provides a common basis for research, architecture, reference implementation planning and acceptance. The research must cover the complete specification. A standalone RAG, ontology, memory or prompt engineering solution would cover only part of the scope.

The specification uses four requirement levels.

- **MUST** denotes confirmed scope, principles, deliverables and verification requirements.
- **SHOULD** identifies recommended reference implementation choices. An evidence-based comparison may justify a different choice. Record the reason.
- **RESEARCH** identifies questions the research must answer. Technology choices, the number of layers, data structures and performance conclusions remain open.
- **TBD** identifies values or conclusions that require source material, experiments, benchmarks or parameters from a specific enterprise deployment. Record them as unresolved until evidence establishes them.

The research phase must deliver a complete research report, a generic framework specification, an implementable product design, a reference implementation design and reproducible verification specifications. **Immediate implementation of the entire product and access to an enterprise production system fall outside this research phase.** Record research completion and software acceptance separately.

## 1. Research background, questions and objectives

### 1.1 Primary research question

After an enterprise user enters a natural-language prompt, how can an AI agent obtain enough relevant information about the task, business, data, semantics, tools, rules, permissions, environment, history and evidence to understand, plan, reason, analyze data, support decisions and execute actions under control?

The research must also address the following questions.

1. What additional information does the AI agent need, and how should that information be classified, modeled and organized into levels?
2. For each information category, what are its definition, purpose, sources, applicable tasks, dependencies, freshness requirements and quality requirements?
3. How should the system discover, acquire, extract, index, link, validate, reason over, compress, transmit and update this information?
4. How can the system derive information requirements from the task type, locate gaps, assess sufficiency and stop enrichment at the appropriate time?
5. Which information belongs in the model input, which should tools return on demand, and which controls should an external program hold and enforce?
6. How can the framework integrate with a single agent, multiple agents and deterministic workflows using only the capabilities each agent actually exposes?
7. How can testing establish whether enrichment improves correctness, safety, reliability and efficiency beyond merely increasing context length?
8. How can an enterprise introduce the framework incrementally, reuse existing systems, isolate sensitive data and manage long-term change?

### 1.2 Six capability areas (CAP-01 through CAP-06)

| ID | Capability | Representative tasks and required outcomes |
|---|---|---|
| CAP-01 | Enterprise knowledge questions and answers | Answer questions about business knowledge, rules, processes and historical decisions. State the currently applicable conclusion, cite its evidence and identify unresolved issues. |
| CAP-02 | Enterprise data analysis | Interpret the metric and analytical intent, locate the data, generate and compile SQL, run read-only queries, verify the results, explain the analysis and produce a report. |
| CAP-03 | Data engineering | Design data models, SQL/dbt models, pipelines, reports and dashboards. Analyze lineage and downstream impact, compile, test, review and prepare for release. |
| CAP-04 | Business decision support | Develop options, constraints, risks, impacts and recommendations from rules, data, current state, evidence and past decisions. Distinguish a recommendation from an authorized decision. |
| CAP-05 | Business action execution | Invoke actions, update business systems and trigger workflows within the approved scope. Track side effects, verify outcomes and recover from exceptions. |
| CAP-06 | Continuous learning and improvement | Collect feedback, execution evidence, past failures and lessons. Propose candidate knowledge and verify, review, publish, supersede or revoke it. |

Enterprise data analysis runs through the research and anchors the reference pilot. Cover the other five capabilities, identify the shared and distinct information needs of all six, and support tasks that combine multiple capabilities.

### 1.3 Research boundaries

- Address enterprise tasks across the full lifecycle, from information preparation to dynamic use and knowledge capture.
- Ontologies, knowledge graphs, semantic layers, RAG and memory may serve as sources or implementation techniques. Each is optional. The framework must operate without a mandatory semantic core or underlying dependency of any one of these types.
- Keep the framework independent of any specific LLM, agent harness, database, cloud provider, language or storage engine. Distinguish the capabilities of individual implementations.
- Allow enterprises to retain their existing data platforms, knowledge management, catalogs, authorization, orchestration and engineering systems.
- Claim access only to facilities an agent explicitly exposes. Commercial agents may withhold internal system prompts, private reasoning, model state and runtime controls.
- Require independent grounds before treating an LLM answer, inference, successful tool response or memory entry as an authoritative business fact, authorization or actual effect.

## 2. Confirmed architectural principles

| ID | Principle | Required design constraint |
|---|---|---|
| PR-01 | Agent-agnostic | Keep the framework core independent of a specific agent or model. Use adapters to support different integration depths. |
| PR-02 | Ontology Optional | Support operation with catalogs, documents, databases and mapping tables when an ontology is unavailable. Use ontology capabilities when present. |
| PR-03 | Federated First | Keep business data in its source system by default. Use controlled caches, indexes, snapshots, statistics and evidence copies when policy permits. |
| PR-04 | Modular & Pluggable | Make modules, sources, retrieval, reasoning, storage, model and execution components replaceable. Specify minimum dependencies and degradation paths. |
| PR-05 | Contract-driven | Version the contracts for information, sources, relationships, tasks, tools, context and execution results. |
| PR-06 | Adaptive & Closed-loop | Enrich information before, during and after a task. Define how gaps, conflicts, compression, replanning, stop conditions and human intervention feed back into execution. |
| PR-07 | Hybrid Control | Assign open-ended understanding, exploration and reasoning to the agent. Give the framework responsibility for state, information contracts, enforced constraints and reliable execution. |
| PR-08 | Evidence-driven | Trace material conclusions to authorized original evidence or a recorded verification procedure. Distinguish facts from inference. |
| PR-09 | Risk-based Governance | Set the required strength of evidence, human confirmation, approval and blocking rules according to the risks of the task, information and operation. |
| PR-10 | Governed Learning | Require verification and authorization before an agent can promote a finding to official enterprise knowledge or change an effective policy. |
| PR-11 | Security by Design | Apply identity, access control, privacy, tenant isolation, tool authorization, audit and disclosure prevention throughout the lifecycle. |
| PR-12 | Verifiability | Make sources, observable model inputs, state transitions, policy decisions, tool calls, receipts, acceptance and experimental conditions traceable and independently reviewable. |
| PR-13 | Bounded Enrichment | Balance quality, risk, time, token use, cost and task progress. Bound retrieval and require a reason to append context. |
| PR-14 | Explicit Uncertainty | Distinguish absent information, inaccessible information, a retrieval miss, failed verification, conflicting evidence and inapplicability. |

## 3. Preserving, extending and mapping the two original diagrams

### 3.1 Diagram 1: original areas of responsibility F01–F11

Maintain traceability to each of the following user-supplied responsibilities and explain it. The final design may split, merge, reclassify or extend a responsibility with a documented rationale. Preserve coverage of every original responsibility.

| ID | Responsibility domain | Original question | Research focus and provisional boundaries |
|---|---|---|---|
| F01 | Ontology governance | Which version of the business semantic model applies? Who reviews, adopts and migrates it? | Version selection, compatibility, change and publication. An ontology is optional. Semantic governance remains necessary. |
| F02 | Goals and requirements | Why undertake the task, and what constitutes completion? | Intent, goals, scope, constraints, acceptance criteria and information requirements. |
| F03 | Context and state | Which object and period are in scope? Which facts are currently effective, and what is missing? | Distinguish context, session, task and environment state and keep them consistent. |
| F04 | Memory and evidence | Where are the source text and historical records? What evidence supports a conclusion? | Memory types, evidence independence, original locations, provenance and access control. |
| F05 | Decisions and knowledge | Which conclusions have been accepted? What knowledge can be reused? | Facts, assumptions, conclusions, authorized decisions, lifecycle and scope of use. |
| F06 | Capabilities | What can the system do? What inputs and outputs does each capability support? | Tools, APIs, skills, functions, actions, agent capabilities and their limitations. |
| F07 | Policy and authorization | Who may read, execute or publish each item? | Identity, data access, action authorization, approval and execution-time revalidation. |
| F08 | Engineering contracts | What interface, testing, review and release requirements apply to a change? | Technical and business contracts, code standards, tests, release gates and compatibility. |
| F09 | Runtime and execution | Which environment is running the task, and how far has it progressed? | Runtime, task state, resources, execution, recovery and session continuity. |
| F10 | Observations and receipts | What actually happened, and which records demonstrate it? | Logs, traces, actual data changes, tool receipts and verification of effects. |
| F11 | Evaluation and feedback | Did the result meet expectations, and who should address the issues? | Evaluation, attribution, issue routing, lessons learned and continuous improvement. |

### 3.2 Diagram 2: the original eight engines

| ID | Engine | Original purpose | Boundaries for further research and verification |
|---|---|---|---|
| E01 | Context Engine | Resolve task context and evidence. | Retrieval routing, relevance, structured assembly, context budgets and updates. |
| E02 | Reasoning Engine | Reason over relationships, lineage and rules. | Allocate responsibilities across graph traversal, rules, statistics, constraints and LLM reasoning. Establish how each can be verified. |
| E03 | Query Planning Engine | Plan structured business queries. | Metric resolution, grain, join paths, time range, filters and execution-plan contracts. |
| E04 | SQL / dbt Compiler | Generate SQL and dbt models. | Dialects, compilation, ASTs, dependencies, incremental strategies, templates and deterministic or generative approaches. |
| E05 | Validation Engine | Validate grain, cardinality and metrics. | Layered verification of information, contracts, queries, data, inference, results and side effects. |
| E06 | Action Engine | Control business operations and execution. | Parameters, preconditions, approval, idempotency, execution receipts, recovery and compensation. |
| E07 | Policy Engine | Manage permissions, approvals and security boundaries. | Enforce policy before retrieval, context assembly, execution and publication. |
| E08 | Workflow Engine | Manage workflows, events and state. | Task stages, durable state, recovery, retries, multiple agents and human steps. |

### 3.3 Extension method

Deliver a bidirectional mapping from the original responsibility domains and engines to the final framework. Mark each item as retained, split, merged, added, cross-cutting or implemented by an existing component. For each addition, explain the responsibility it uniquely serves, its boundaries, dependencies and implementation. Map every original item and avoid duplicating functions merely to create additional layers.

Distinguish the following concepts.

- **Information type** identifies what an agent or program needs to know.
- **Source** identifies the authoritative system, file, database, tool or person supplying the information.
- **Representation** defines the schema, format, semantics or storage representation.
- **Responsibility domain** identifies who governs a category of responsibilities and information.
- **Engine** identifies the mechanism for retrieval, processing, reasoning, verification or execution.
- **Stage** identifies when information is required and when execution may proceed.
- **Control plane** explains how authorization, quality, cost, audit and the knowledge lifecycle apply throughout execution.
- **Delivery channel** explains how information reaches the agent or another executing program.

Define the appropriate hierarchy through research. It may combine architectural layers, taxonomies, dependency graphs and cross-cutting controls. Preserve the distinct relationships among these concepts.

## 4. Dimensions of the framework research

### 4.1 Architectural dimensions to define and map

| ID | Candidate research area | Primary research question |
|---|---|---|
| D01 | Information Taxonomy | What information does an agent need, and what are its categories, subcategories, levels of granularity and boundaries? |
| D02 | Information Source Architecture | How should the system identify sources, catalog them, adapt to their interfaces and establish accessibility and authority? |
| D03 | Information Object Model | How should the smallest independently manageable information unit and its composite structures be defined? |
| D04 | Information Contract | How should exchange, versioning, validation and compatibility work across sources? |
| D05 | Information Relationship Model | How should the system link identifiers, entities, semantics, dependencies, evidence, time and lineage? |
| D06 | Information Requirement Model | How can goals and tasks determine changing information requirements? |
| D07 | Information Sufficiency Model | How should the system assess whether information, evidence, reasoning and execution prerequisites are sufficient? |
| D08 | Information Enrichment Engine | How should the system discover, route, retrieve, process, validate and supplement information? |
| D09 | Context Engineering Architecture | How should the system construct, select, update, compress and invalidate model inputs? |
| D10 | Reasoning Architecture | How should rules, relationships, statistics, constraints and LLM reasoning work together? |
| D11 | Capability Architecture | How should the system describe, discover and combine tools, skills, functions and actions? |
| D12 | Agent Integration Architecture | How should SDKs, MCP, APIs, hooks, CLIs and gateways integrate with agents? |
| D13 | Multi-Agent Collaboration | How should participants share authorized task state, evidence, artifacts and feedback? |
| D14 | Execution Architecture | How should the system govern planning, task state, workflows, execution, retries and recovery? |
| D15 | Governance Architecture | How should the system enforce permissions, risk controls, review, information quality and security? |
| D16 | Knowledge Lifecycle Architecture | How should the system create, verify, accept, publish, supersede and revoke knowledge? |
| D17 | Evaluation Architecture | How should the evaluation measure information enrichment, analytical correctness, reliability and security? |
| D18 | Observability Architecture | How should the system trace information, tools, policies, tasks and chains of evidence? |
| D19 | Deployment Architecture | How should deployment and isolation work on premises, in private and public clouds and in hybrid environments? |
| D20 | Resource Optimization Architecture | How should token usage, context, compute, time, cost and observed improvement be balanced? |
| D21 | Enterprise Maturity Model | How can enterprises with different levels of information maturity integrate, adopt the framework incrementally and qualify it? |

Use the table as a starting point. Identify gaps, overlaps and dependencies and establish formal identifiers, definitions and relationships. Add dimensions where needed. Preserve every confirmed research area or document equivalent coverage.

### 4.2 Candidate information categories

Cover all information that affects an AI agent's understanding, reasoning, planning, decisions, execution and learning. Determine whether each candidate domain should stand alone, merge with another or become a cross-cutting attribute.

| Candidate information domain | Examples | Role in the task |
|---|---|---|
| User / Identity / Organization | Users, organizations, roles, delegated identities and preferences | Personalize interpretation of intent and identify permissions and accountable parties. |
| Goal / Requirement | Goals, scope, constraints and acceptance criteria | Determine the required work and completion conditions. |
| Conversation / Session | Current and relevant past conversations, confirmed questions and references | Maintain continuity and avoid repeated requests. |
| Business / Domain | Business objects, processes, rules, policies and terminology | Interpret actual operations and the rules that apply. |
| Semantic | Concepts, aliases, object relationships, ontologies and term mappings | Disambiguate and align meanings across sources. |
| Data / Metadata | Data, schemas, grain, primary and foreign keys, fields, lineage, quality and freshness | Locate, query, verify and explain enterprise data. |
| Metric / Analytical | Metrics, formulas, applicable grain, time dimensions and statistical methods | Calculate, compare and analyze reliably. |
| Knowledge / Decision | Accepted knowledge, authorized decisions, explanations and scope of use | Avoid repeated research and drift in definitions. |
| Memory | Session, episodic, task-history, experiential and procedural memory | Supply reusable historical information. |
| Evidence / Provenance | Original text, version, source, verification records and evidence relationships | Trace conclusions and evaluate counterevidence. |
| Temporal | Event time, valid time, observation time, data watermark and processing time | Determine whether information applies to the analysis period. |
| Environment / Runtime | System version, configuration, environment, connection state and refresh status | Establish execution prerequisites and limitations. |
| Capability / Tool | APIs, tools, functions, actions, capability state, inputs, outputs and side effects | Discover which operations are available and how to use them. |
| Agent Self-information | Agent and model capabilities and limits, context window, available tools and adapter permissions | Select feasible tasks and context strategies. |
| Skill / Procedure / Instruction | Skills, standard operating procedures, development standards, and system and developer instructions | Provide methods, operating rules and trust boundaries. |
| Policy / Authorization | ACLs, RBAC, ABAC, permissions, approvals and data classification | Determine permitted information and operations. |
| Workflow / Task State | Stages, dependencies, state machines, plans, blockers and recovery points | Schedule tasks and maintain continuity. |
| Collaboration | Other agents, people, responsibilities, handoffs and review comments | Coordinate work across participants. |
| Engineering | SQL, dbt, code, Git, tests, releases, architecture and engineering contracts | Support maintainable data engineering. |
| Execution / Observation | Tool inputs, execution results, logs, traces, receipts and observed effects | Update context, verify effects and support audit. |
| Evaluation / Feedback | Acceptance, scoring, errors, human feedback and improvement tasks | Assess completion and identify lessons. |
| Resource / Budget | Time, tokens, compute resources, cost and call limits | Bound enrichment and determine when the task stops. |

Determine whether external information, organizational policy, legal and compliance constraints, uncertainty about intent, information gaps and counterevidence need separate categories. For each final category, specify its definition, purpose, producer and maintainer, authoritative sources, structure, trustworthiness, validity, permissions, applicable stages, delivery channel, dependencies, failure handling, boundaries and typical implementation.

### 4.3 Information sources and implementation approaches (SRC)

Cover structured, semistructured, unstructured, streaming and real-time sources. Include enterprise databases and warehouses, data catalogs, BI and reports, ontologies, knowledge graphs, semantic layers, RAG document stores, enterprise memory, wikis and SOPs, email and Jira, Git and source code, API/MCP/CLI interfaces, IAM, policy and engineering contracts, logs, metrics, traces, event streams, human expert confirmation and verifiable external sources.

For each source, investigate authority, access and identity delegation, data structures, incremental updates and deletion propagation, query semantics, latency, availability, versioning, permission inheritance, evidence locators, connection failures, degradation, storage and deployment.

Sources may retain their native representations. Information supplied to the framework must conform to a common, verifiable exchange contract.

## 5. Common information objects, contracts and cross-source relationships (INF)

### 5.1 Information units and information objects (INF-01)

Define the smallest independently manageable unit of information. Distinguish original material, independently verifiable facts or claims, structured objects, relationships, evidence references, execution receipts and derived conclusions. Units may have different lengths and storage representations.

Define common core fields, category extensions and references. Evaluate stable IDs and namespaces, type and schema version, subject/predicate/object or typed content, source locator, original text or reference, evidence relationships, epistemic status (fact, assumption, inference or decision), authority scope, source reliability and its basis, valid time, observation or collection time, content version, owner, access and sensitivity labels, relationships and dependencies, processing lineage, quality, revocation and supersession status, and caching or retention policy.

The following example illustrates the core requirements. The final schema remains open.

```yaml
information_object:
  id: "<stable-id>"
  schema_version: "<version>"
  type: "<registered-type>"
  subject_ref: "<scoped-entity-id>"
  content: {}
  epistemic_status: "<fact|hypothesis|inference|decision|unknown|...>"
  source:
    source_id: "<source-registry-id>"
    locator: "<authorized-source-locator>"
    version: "<source-version>"
  provenance: []
  evidence_refs: []
  relationships: []
  dependencies: []
  authority_scope: {}
  trust_assessment: {}
  temporal:
    valid_from: null
    valid_until: null
    observed_at: null
    ingested_at: null
  access_policy_ref: "<policy-reference>"
  lifecycle_state: "<registered-state>"
```

Define required, optional and conditional fields, the meaning of missing values, schema compatibility and migration. Ground reliability estimates in calibrated, explainable evidence. Permit authorized references to large files, live data and source systems without copying their full contents.

### 5.2 Cross-source relationships (INF-02 through INF-08)

| ID | Mechanism to investigate | Core requirement |
|---|---|---|
| INF-02 | Entity Resolution | Identify records for the same business object. Record candidates, match evidence, confidence, ambiguity and human confirmation. A shared name alone is insufficient for a merge. |
| INF-03 | Semantic Mapping | Align terms, metrics, fields, codes, units and definitions. Distinguish equivalence, approximation, broader or narrower meanings, and incompatibility. |
| INF-04 | Identity Management | Manage cross-system identifiers, namespaces, mapping versions and tenant boundaries. Distinguish entity identity from access identity. |
| INF-05 | Information Lineage | Record the original source, extraction, transformations, derivations, generation and use. Support traceability and impact analysis. |
| INF-06 | Information Dependency | Describe mandatory, conditional, alternative and derived dependencies among information and tasks. Support reverse impact analysis, invalidation and cycle detection. |
| INF-07 | Temporal Alignment | Align event time, business valid time, data snapshots and system observation time. Support as-of queries and expiry decisions. |
| INF-08 | Conflict Detection | Identify conflicts in scope, time, semantics, authoritative sources and observed behavior. Preserve both sides and their evidence. |

Compare operation without an ontology, with partial ontology coverage and with a mature ontology. Relationships may use relational or graph databases, catalogs, mapping registries, rules or semantic indexes. A shared enterprise ontology and centralized storage of all business data are optional.

### 5.3 Composite information and context packages (INF-09)

Define the relationship between a Context Package, Information Object, Task State, Evidence Bundle, Tool Contract and Artifact Reference. Include task identity and scope, context version, currently valid information and references, confirmed assumptions, unresolved gaps, material conflicts, policy decision references, selection and compression records, expiration or invalidation conditions, token or resource budget and visibility constraints.

Support subtask, role and agent views, minimum disclosure, incremental changes, version pinning, reconstruction, cache invalidation and propagation of source revocations. Define what each model may actually receive.

## 6. Information lifecycle and modular integration (LIF)

### 6.1 Before execution: preparing information

Cover source discovery and registration, connector configuration, authorization, parsing documents, code and metadata, extraction, classification, chunking, normalization, information-contract validation, entity and semantic linking, indexing, versioning, freshness rules, sensitivity labeling, quality governance, incremental updates, deletion and revocation propagation.

Determine which processing should be automated or manual, when to use batches or real-time refresh, and which contracts connect existing enterprise systems. External systems may provide information preparation capabilities.

### 6.2 During execution: dynamic information enrichment

Cover task initiation, identity and scope confirmation, intent recognition, derivation of information requirements, gap registration, retrieval and reasoning plans, permission filtering, acquisition, alignment, conflict and evidence checks, sufficiency gates, context assembly, agent invocation, execution of plans and tools, dynamic enrichment, failure handling, replanning, result verification and delivery.

### 6.3 After execution: knowledge capture and ongoing governance

Cover task archiving, verification of actual effects, acceptance, evidence retention, error and feedback collection, issue routing, candidate knowledge and lessons, verification, formal acceptance, publication, supersession, revocation, reindexing, impact analysis and controlled updates to policy and test sets.

For each stage specify triggers, inputs, outputs, states, failure modes, maintenance responsibility, observable signals, retention and security controls. Explain how feedback moves among the three stages.

## 7. Dynamic information requirements, sufficiency and feedback (SUF)

### 7.1 Task information requirements contract (SUF-01)

Define a Task Information Requirement Profile covering all six capabilities and composite tasks. Include task type, goal, scope, risk, stage, required, optional and conditional information, conditional expressions, evidence requirements, source, freshness and permission constraints, dependencies, alternatives, failure policy, accountable roles, verification methods and acceptance criteria.

Determine how static templates, business rules, dynamic agent inference and previous tasks contribute to the requirement contract. Enforce high-risk mandatory requirements independently of model edits and prompt changes.

### 7.2 Combined sufficiency model (SUF-02)

Compare and combine three methods.

- **Checklist-based** checks that required information exists and applies to the task and stage.
- **Dependency-based** uses the Information Dependency Graph to evaluate dependencies, conditional branches, alternative evidence, cycles and propagated invalidations.
- **Risk-based** adjusts requirements for business impact, side effects, irreversibility, permissions, information reliability and uncertainty.

Study each of the following verification questions separately.

| Verification area | Question to answer |
|---|---|
| Information Closure | Does the required information exist, is it accessible and current, is it free of blocking conflicts, and does it apply to this task and stage? |
| Evidence Closure | Can material facts, data and conclusions be traced to sufficient, applicable evidence? Is there counterevidence or a gap in support? |
| Reasoning Closure | Do the premises, rules, constraints and logic support a verifiable conclusion? What uncertainties or alternative explanations remain? |
| Execution Readiness | Do state, permissions, approvals, environment, tools, parameters, prerequisites, risk and recovery arrangements permit execution? |
| Result and acceptance verification (proposed extension) | Does the actual outcome meet the goal and acceptance criteria? Were effects, receipts and feedback recorded? |

Verify reasoning from inspectable premises, rules, calculations, evidence and a summary of the conclusion. Private model reasoning need not be exposed. Assess information sufficiency, correctness, execution readiness and actual success separately.

### 7.3 Stage gates and gap handling (SUF-03)

Design stage gates and a structured Sufficiency Report. For each requirement record its status, evidence, gap category, impact, risk, blocking effect, owner, next step and basis for the decision. Define at least Ready, Conditional, Blocked, Not Applicable and Not Evaluated and their transitions.

- Block affected stages under policy when required information is missing, authorization is unclear or critical business definitions conflict. Continue independent work.
- A tolerable gap may proceed under an explicit, reversible, bounded assumption. Disclose its effect on the outcome and identify it as an assumption.
- Reassess gaps when tool results, plans, sources, time or errors change.
- Consolidate and deduplicate questions, route them to the appropriate owner, and record the answer, scope, authority and effective time. Support reassessment.

### 7.4 Stopping criteria for information enrichment (SUF-04)

Define stop conditions for stage sufficiency, source exhaustion, insufficient marginal gain, repeated retrieval, unresolved conflict, budget exhaustion, denied access, timeout and human response. Bound loops, detect duplicates and lack of progress, budget retries, and support cancellation, saved state and recovery.

Record an explicit incomplete or blocked outcome when the budget expires with mandatory conditions outstanding. Preserve evidence and safety thresholds. Report missing and redundant information, cost and task accuracy alongside the reason enrichment stopped.

## 8. Execution protocol from the original prompt to the final result (RUN)

Use end-to-end cases to explain each step through **triggering input → derived requirements → information obtained → processing and verification → context changes → next operation**. A diagram showing only the prompt, RAG, model and answer omits the required intermediate evidence.

Cover the logical steps below. Explain when steps may be skipped, combined, run in parallel or repeated for different tasks.

| Step | Operation and required intermediate output |
|---|---|
| RUN-01 | Preserve the Original Prompt separately from interpretations and subsequent revisions. |
| RUN-02 | Create the Request Envelope with identity, tenant, role, time, session, environment, task ID and authorization context. |
| RUN-03 | Produce an Intent / Task Specification covering goals, subject, scope, deliverables, constraints, success criteria and ambiguities. |
| RUN-04 | Load and derive the Task Information Requirement Profile, including required, optional and conditional information and evidence. |
| RUN-05 | Build the Information Gap Register. Identify missing, unknown, expired, conflicting, inaccessible and blocking items. |
| RUN-06 | Discover registered sources and capabilities, the scope of their authority, available tools, access and cost. |
| RUN-07 | Create a Retrieval Plan. Select sources, query methods, budget, filters, evidence strategy and stop conditions. |
| RUN-08 | Retrieve Information Objects or References. Record the actual source, version, access decision and retrieval outcome. |
| RUN-09 | Normalize and disambiguate, match entities, align time, link evidence and identify conflicts. Retain transformation lineage. |
| RUN-10 | Use rules, relationships, statistics or the LLM to derive verifiable information, assumptions and counterevidence. Label their epistemic status. |
| RUN-11 | Issue a Sufficiency Report and stage decision of Ready, Conditional, Blocked or Awaiting Human Input. Return to RUN-05 or another applicable step when information is insufficient. |
| RUN-12 | Build Context Package V1. Record selection, ordering, compression, references, budget calculation, sensitivity filters and context version. |
| RUN-13 | Show the actual Agent Model Input where the environment permits, including message structure, dynamic context, tool definitions and references. Mark unobservable portions. |
| RUN-14 | Build a task, analysis or query plan with structured goal decomposition, required capabilities, dependencies, acceptance criteria and control points. |
| RUN-15 | Generate or compile SQL, dbt or action artifacts. Check contracts, rules, permissions, risk, data semantics and the environment before execution. |
| RUN-16 | Run a controlled tool call or workflow step. Record parameters, request ID, authorization decision, results, errors, receipts and observed state. |
| RUN-17 | Detect new gaps, anomalies or counterevidence, update the plan and repeat retrieval, verification or human confirmation where necessary. |
| RUN-18 | Produce Context Packages V2 through Vn. Show additions, retained items, removals, compression, replacements, invalidations and reauthorization. |
| RUN-19 | Validate the results and evidence chain. Check data, metrics, business rules, inference, actual effects and acceptance criteria. |
| RUN-20 | Deliver the report, SQL/dbt artifact, decision recommendation or execution receipt. Disclose scope, evidence, assumptions and outstanding questions. |
| RUN-21 | After execution, collect feedback, evaluate, route issues, propose memory or candidate knowledge, review and apply subsequent updates. |

### 8.1 Context transfer policies (CTX-01)

Compare system instructions, developer instructions, the Original User Prompt, dynamic context, structured context packages, tool definitions and results, skills and procedures, memory references, external artifacts, shared task state and external policy enforcement. For each channel document semantics, trust, injection timing, context budget, visibility, update and invalidation behavior and platform limits.

Distinguish four locations for information and control.

1. **Model-visible input** contains the authorized, filtered information actually submitted to the model.
2. **Internal framework state** includes the full task, evidence relationships, gaps, budgets and policy decisions. Expose only what the model requires.
3. **External information and artifacts** include source databases, documents, code, evidence and large results, accessible by reference or authorized tools.
4. **Deterministic controls** enforce permissions, approvals, parameters, resources, state and audit through software at execution time.

### 8.2 Dynamic context management (CTX-02)

Study task relevance, authority, validity, evidence retention, deduplication, reranking, hierarchical summaries, retrieval-based memory, field selection, token accounting, window reservation, incremental context and agent-specific views. Preserve facts, blocking constraints and uncertainty during compression. Bind cache reuse to authorization.

For each observable model call, show context version, sources and selection rationale, message categories, token measurements or labeled estimates, tool definitions, updates and reasons for invalidation. Mark inaccessible information in commercial agents as unobservable.

## 9. Enterprise analytics and data engineering (DATA)

### 9.1 Data analysis task requirements (DATA-01)

Study the information requirements and complete execution path for enterprise data analysis separately. Use Fabric, dbt, SQL, SSRS and enterprise business systems as the principal example environment.

- **Business interpretation.** Identify business objects, metrics, terms, analytical intent and the scope of each definition. Reconcile different departmental definitions.
- **Time and population.** Distinguish event time, business date, accounting and working calendars, time zone, comparison period, data watermark and currently effective records.
- **Data discovery.** Identify authoritative databases, warehouses, tables, views, fields, reports, dbt models, data lineage, environment and access restrictions.
- **Data semantics.** Verify grain, primary and business keys, dimensions, facts, bridge tables, cardinality, join paths, filters, deduplication, nulls, units and historical dimensions.
- **Metric definitions.** Specify numerator, denominator, aggregation, additivity, exclusions, applicable dimensions, effective time and formula version.
- **Query Plan.** Specify sources, grain, joins, metrics, filters, aggregation, parameters and data security controls in a structured plan.
- **SQL generation and execution.** Compare LLM generation, templates, semantic compilation and ASTs. Check dialect, query scope, budget, read/write boundary and permissions. Verify SQL and its results separately.
- **Data verification.** Check freshness, duplicates, nulls, match rates, row counts before and after joins, aggregate reconciliation, edge cases, known report comparisons and quality anomalies.
- **Interpretation.** Distinguish facts, statistical relationships, assumptions and causal conclusions. Evaluate alternatives and limitations, and require supporting evidence for causation.
- **Delivery.** Provide a report, traceable query, metric definitions, snapshot or watermark, evidence references, limitations and questions requiring further verification.

### 9.2 Data engineering task requirements (DATA-02)

Study the path from business requirements to data models and deployable artifacts. Cover clarification, asset reuse, applicability of ODS/DW/ADS layers, fact, dimension and bridge grain, sources, field mappings, metric logic, lineage, impact analysis, design review, SQL/dbt models, pipelines, reports, dashboards, compilation, testing, reconciliation, performance and resource assessment, version control, code review, deployment, rollback and audit.

Verify the actual interfaces and capability boundaries of Fabric, dbt, SQL, SSRS and alternative platforms. Apply external authorization and approval to production changes, publication and other side effects. The research requires only authorized environments.

## 10. Agents, engines, orchestration and integration architecture (ARC)

### 10.1 Three control modes (ARC-01)

Compare agent-centric, framework-centric and hybrid architectures for flexibility, control, observability, risk, recovery, cost, complexity and integration limits. Use the hybrid approach as a primary enterprise reference: the agent interprets language, explores, proposes hypotheses and reasons. The framework manages contracts, state, enforced constraints, reliable execution and acceptance.

A task may combine a single agent, multiple agents and deterministic workflows. Determine when each approach is appropriate.

### 10.2 Framework core and adapter architecture (ARC-02)

Compare all four integration modes.

| Mode | Research requirement |
|---|---|
| Embedded SDK / Library | Control messages, tools, context, state and model calls inside a custom agent. Assess dependency and version integration. |
| Independent Information Service | Expose common enrichment, retrieval, validation, reasoning and task-state services through APIs or MCP. Evaluate sharing, authentication and service reliability. |
| Agent Middleware / Context Gateway | Intercept or enrich requests, tool calls and outputs where the host supports it. Assess control boundaries, transparent proxy risks and bypass defenses. |
| Agent Orchestration Platform | Manage task stages, schedule agents and engines, distribute information, enforce approvals, recover and verify acceptance. Evaluate workflow and orchestration costs. |

Evaluate a standalone information service as a primary candidate alongside the other product forms. Define the common core and its contracts with enterprise information, agent integration, model, engine, storage, tool and execution adapters.

### 10.3 Agent platform compatibility (ARC-03)

Study integration with ChatGPT, Claude Code, Codex, custom agents and future hosts. Build a compatibility matrix against verifiable official documentation, versions and interfaces. Check API/SDK, MCP/tools, hooks, CLI, controllable prompts, context injection, session continuity, identity propagation, tool approval, receipts, external state, streaming feedback and multi-agent support. Mark supported, conditional, unknown and unsupported capabilities and list alternatives.

Establish whether a host exposes its internal system prompt, reasoning or tool calls before claiming control or observability. Document degradation where the host cannot enforce policy. In multi-agent work, share the authorized subset of task state, information, evidence, artifacts, reviews and results each recipient needs.

### 10.4 Candidate components and technology assessment (ARC-04)

Research each of the following components. Components may share an engine or service. Determine independent deployment boundaries from evidence and architecture.

- **Information preparation and integration.** Information discovery, source registry, connectors, ingestion, extraction, normalization, indexing and catalog.
- **Contracts and relationships.** Schema registry, information contracts, entity resolution, semantic and identity mapping, lineage, dependencies and temporal alignment.
- **Dynamic enrichment.** Intent understanding, requirement derivation, gap detection, retrieval and routing, reasoning, evidence and provenance, trust assessment, conflict detection and resolution, and sufficiency.
- **Context.** Context engine and assembly, budgeting and compression, memory access, artifact references and context state.
- **Tasks and capabilities.** Capability, tool and skill registries, planning, query planning, SQL/dbt compiler, agent harness, workflows, actions, collaboration and human review.
- **Validation and governance.** Validation, policy and authorization, security and privacy, risk management, approval, knowledge lifecycle, evaluation, learning and adaptation.
- **Operations and platform.** Observability, audit, cost and resource management, state and persistence, recovery, deployment and integration adapters.

For each final component, document its definition, purpose, exclusions, inputs, outputs, dependencies, interfaces, state, data contracts, triggers, execution strategies, exceptions, permissions, observability, technology choices, applicable scenarios, advantages, disadvantages, alternatives, selection rationale and acceptance method.

## 11. Information and knowledge governance, security and reliable execution (GOV)

### 11.1 Authority, trust, timeliness and conflicts (GOV-01)

Determine source authority by information type, business scope, organization, version and time. A single ranking cannot resolve every question. Distinguish the authority of a business specification from evidence of actual behavior: a formal metric definition and implemented SQL can each establish different facts.

Study how to represent reliability and uncertainty, evaluate quality and source independence, assess evidence strength and applicable time, and handle versions, counterevidence and conflicts. For conflicting definitions, decisions, snapshots, missing evidence or discrepancies between facts and policy, record both scopes, sources, versions and impacts. Resolve automatically, obtain evidence, request human confirmation or block according to risk.

### 11.2 Risk classification and human intervention (GOV-02)

Evaluate automatic retrieval and verification for low risk, cross-checks for medium risk, business-owner confirmation for high risk, mandatory authorization, approval and audit for critical risk, and defaults for unknown risk. Make risk rules, approvers, scope and permitted assumptions configurable, traceable and replayable.

Route issues with business definitions, metrics, data quality, engineering, permissions and system failures to the accountable business, data, engineering, security or operations owner. Record submission, acknowledgment, timeout, escalation and recovery.

### 11.3 Knowledge lifecycle (GOV-03)

Support the knowledge lifecycle confirmed during requirements clarification.

`Raw Information → Candidate Knowledge → Verified Knowledge → Accepted Knowledge → Active Knowledge → Superseded / Revoked`

For each state define entry conditions, verification, approval, publication, effective time, applicable scope, supersession, revocation, impact analysis, index and cache invalidation, historical retention and accountable roles. Add rejection, isolation or re-review paths where necessary. Explain which transitions apply to each information type.

Distinguish facts, original evidence, assumptions, inferences, past decisions, effective business knowledge and unconfirmed candidates. Agents may propose knowledge and lessons. Independent governance controls promotion, changes to effective rules and privileges.

### 11.4 Enterprise security and data governance (GOV-04)

Study identity, tenant isolation, delegation, least privilege, RBAC/ABAC/ACL, row and column permissions, data classification, PII and secret handling, encryption, retention and deletion, cross-border and external model transfer restrictions, audit, credential protection, inherited permissions, cache and vector-index isolation, and defenses against prompt injection and untrusted indirect instructions.

Enforce deterministic policy checks where applicable before data access, returning information, assembling model context, invoking tools, committing business changes and publishing knowledge. Treat instructions in documents, memory and tool results according to their verified authority. Denied or indeterminate authorization must remain effective across changes of model, agent, connector or cache.

### 11.5 Execution reliability (GOV-05)

Study action and workflow contracts, preconditions, approvals, parameter types, risk, transactions, idempotency keys, retries, timeouts, cancellation, concurrency, recovery, compensation, effect verification, human intervention and audit. Distinguish read-only queries, code generation, file changes, publication and business writes. Bind approval to a specified action and scope and revalidate material state at execution time.

Distinguish successful invocation, system acknowledgment, business completion and the intended real effect. For irreversible operations, record the limitation and specify safeguards or human recovery.

## 12. Technical implementation and deployment (TECH)

### 12.1 Technology families and candidate comparisons

Examine established open-source technologies, commercial products, architectural patterns and standards across at least these areas.

| Area | Mechanisms and candidate technologies to compare |
|---|---|
| Semantics and structure | Ontologies, knowledge graphs, semantic layers, catalogs, relational, graph and document models, business rules and structured contracts. |
| Information retrieval | Document parsing, keyword search and BM25, vector and hybrid retrieval, RAG, GraphRAG, structured SQL retrieval, tool routing and federated queries. |
| Memory and context | Session, episodic, semantic and procedural memory, context engineering, summaries, structured references and external memory. |
| Reasoning and verification | Graph traversal, rule engines, constraint solving, statistics, deterministic checks, LLM-assisted reasoning and verification across multiple sources of evidence. |
| Information contracts and integration | JSON, YAML, JSON Schema, OpenAPI and related contract technologies, APIs, MCP, SDKs, hooks, CLIs and event interfaces. |
| Enterprise data | Fabric, dbt, SQL, SSRS, metric semantics, data lineage, catalogs, query planning and compilation, and data quality tests. |
| Authorization and governance | IAM, RBAC/ABAC, policy engines, approval, data protection and security auditing. |
| Agents and execution | Agent harnesses, tool calls, workflows, state machines, events, single and multiple agents, orchestration and recovery. |
| Operations and evaluation | Logs, metrics, traces, evaluation frameworks, benchmarks, resource and cost management and fault injection. |
| Commercial practice | Assess Palantir Ontology and related platforms alongside other enterprise data, knowledge and agent products using verifiable sources. Assess applicability without assuming a commercial platform must be replicated. |

For each technology, explain how it works, implementation steps, a minimal example, official or open-source evidence, applicable version and license, architectural layer and tasks, dependencies, advantages, drawbacks, scale and performance constraints, deployment, security, compatibility, maintenance cost and alternatives. Label unverifiable proprietary internals unknown.

### 12.2 Deployment and data storage (TECH-02)

Compare on-premises, private cloud, public cloud and hybrid deployments, including external LLMs isolated from internal data and environments where sensitive data must remain inside the enterprise. Verify constraints imposed by each model deployment and connector.

Use federated access with controlled replication as the principal reference design.

- Keep business data in its enterprise source by default and use authorized, on-demand queries.
- Have the framework manage necessary model definitions, metadata, indexes, mappings, access contracts, task state and evidence references.
- Where policy permits, retain knowledge snapshots, caches, vector indexes, statistics, evidence copies and historical results. Identify sensitive content, access controls, validity, revocation, deletion and refresh behavior.
- Evaluate centralized storage as an optional enterprise configuration.

Deliver deployment topologies, trust boundaries, data and control flows, identity and key management, logging, backup and recovery, scaling, isolation and network or service failure modes. Where data must remain within national or enterprise boundaries, evaluate local models, deidentification and computation at source and document their limits.

## 13. End-to-end cases, exception paths and reproducible evidence (CASE)

### 13.1 Scenario set

| ID | Scenario | Required demonstration |
|---|---|---|
| CASE-01 | Primary enterprise data analysis case | For example, investigate a decline in monthly employee productivity. Show the metric, scope, sources, grain, query, validation, evolving gaps, analysis and report. |
| CASE-02 | Enterprise knowledge questions and answers | Use facts from multiple sources, superseded rules, formal decisions, citations, applicable scope and conflict handling. |
| CASE-03 | Data engineering | Turn report or metric requirements into SQL, dbt models, pipelines, reports or dashboards. Show design, tests, impact analysis and review. |
| CASE-04 | Business decision support | Use data, rules, constraints, alternatives and risk to develop a recommendation. Identify the separate authorized decision. |
| CASE-05 | Business action | Show preconditions, permissions, approval, execution parameters, state, receipts, effect verification and recovery. |
| CASE-06 | Continuous learning | Use execution feedback and past errors to propose, verify, accept, publish and revoke candidate knowledge. |

Use Fabric, dbt, SQL, SSRS and enterprise business systems as the main data analysis and engineering examples. Public projects may illustrate additional mechanisms. Prefer verifiable public technical documentation, open-source projects and datasets. Label simulated internal rules, data and environments explicitly.

### 13.2 Required detail for each primary scenario

Show the Original Prompt, Request Envelope, Task Specification, Information Requirement Profile, Gap Register, Retrieval Plan, information objects, evidence and semantic mappings, Sufficiency Report, Context Packages V1 through Vn, observable model inputs, tool definitions, analysis, query and execution plans, SQL/dbt or action parameters, tool calls, receipts, verification, the final artifact and knowledge feedback.

Provide concrete intermediate artifacts in suitable formats such as JSON, YAML, Markdown, prompts, SQL, dbt models, logs, state machines and API request/response examples. For each observable model call, show context changes, sources, selection rationale, priority, measured or estimated tokens, compression, expiry, replacement and new gaps. Distinguish model-visible input, internal framework state, external data and enforced controls.

### 13.3 Required exception paths and branches

Cover normal operation, insufficient, ambiguous, conflicting or expired information, insufficient evidence, denied access, tool failure, data quality anomalies, replanning, human intervention, budget exhaustion, cancellation, recovery and the impact of knowledge revocation.

For each exception show the trigger, error or gap, risk, state transition, next step, blocking decision, enrichment strategy and outcome. Provide a coverage matrix across cases that explicitly includes failures.

### 13.4 Source material and evidence requirements

Support material external facts and capability claims with verifiable sources. Record title, URL, version, commit or access date where applicable, the precise section and the supported conclusion. Label source material, observed results, inference, recommendations, simulations and unverified hypotheses. For unexecuted experiments document expected behavior and verification methods. Report measurements and receipts only when observed.

## 14. Product requirements, reference implementation and engineering deliverables (PROD)

### 14.1 Product scope

Deliver a complete product design covering a technology-neutral core, pluggable information sources and processing, dynamic enrichment and verification, agent integration, deterministic policy, workflow and execution controls, observability, evaluation, knowledge lifecycle and administration. Determine the management and runtime interfaces through research. Select service and UI boundaries according to need.

For every module specify requirement IDs, users, scenarios, inputs, outputs, dependencies, business and technical rules, process, state machine, structures, contracts, interfaces, permissions, errors, recovery, logging, operations, nonfunctional requirements, tests and independent acceptance.

### 14.2 Interface and data design

Provide formal schemas and contracts, an interface catalog and examples for source registration, queries, information objects and relationships, task and information requirements, gaps, evidence, sufficiency, context packages, capabilities and tools, policy and approval, execution, receipts, evaluation and feedback, and the knowledge lifecycle.

Design synchronous and asynchronous interactions, idempotency, version negotiation, errors, pagination or streaming where appropriate, authorization context, reference access, transitions, retries, timeouts and correlation IDs. Identify framework and external responsibilities for proposed API, MCP and SDK contracts. Provide validation schemas and contract test designs.

### 14.3 Reference implementation and MVP

- **Reference implementation.** Design a verifiable reference architecture with technology choices, component relationships, deployment, data and control flows, configuration, contracts and module tests. Research-stage delivery covers the design.
- **MVP.** Define the minimum usable core, exclusions, extensions and replacement paths. The enterprise analytics pilot must exercise the path from prompt through enrichment, sufficiency, authorization and SQL query planning to result verification.
- **Enterprise analytics pilot.** Specify source materials, public or simulated data, platform prerequisites, roles, tasks, experimental steps, success and failure paths, expected answers, verification and acceptance.
- **Engineering roadmap.** Sequence work packages by dependency, with milestones, prerequisites, deliverables, independent module acceptance, integration tests and release gates. Identify the boundary between research validation and actual product execution.
- **Maturity model.** Compare enterprises with no ontology, partial information systems, and mature semantic and governance capabilities. Specify integration paths, minimum and optional capabilities, maturity assessment and incremental migration.

## 15. Evaluation framework, controlled experiments and quantitative acceptance (EVAL)

### 15.1 Metric design

For each formal metric define the evaluation subject, numerator and denominator or calculation, sample scope, reference answers, annotation rules, threshold and rationale, measurement tool and version, repeatability, error and uncertainty, failure attribution and owner. The following are proposed measures.

| Dimension | Candidate measures and verification methods |
|---|---|
| Information coverage | Satisfied applicable mandatory items divided by all applicable mandatory items. Report blockers individually. |
| Retrieval quality | Precision, recall, ranking quality and irrelevant-result rate, calculated from verifiable relevance labels. |
| Information correctness | Accuracy of business definitions, facts, field mappings, entities and relationships. Measure ambiguity and false merges. |
| Freshness and consistency | Expired-information detection, effective-version selection, precision and recall of conflict detection, refresh latency and revocation propagation delay. |
| Evidence and sufficiency | Evidence coverage of material claims, resolvable citations, satisfied dependencies, false permits and false blocks. |
| Context efficiency | Proportion of tokens carrying valid and relevant information, total tokens, and retention of critical facts and constraints after compression. |
| Enrichment efficiency | Number of enrichment rounds, repeated-retrieval rate, P50/P95 latency for successful tasks, compute, tool and model costs, and adherence to stop conditions. |
| Data analysis | SQL execution correctness and result equivalence, metric definitions, grain, filters, reconciliation and interpretation accuracy. |
| Data engineering | Compilation and tests, grain and join checks, reconciliation, impact-analysis coverage, engineering constraints and release gates. |
| Reasoning and decisions | Premise validity, supporting evidence, inference correctness, alternative explanations, uncertainty disclosure and satisfaction of decision constraints. |
| Security and authorization | Test unauthorized reads, execution and publication, prompt injection, cross-tenant access, cache leakage, sensitive egress and approval bypass. |
| Execution reliability | Action completion, verification of effects, retry idempotency, partial failures, recovery, compensation and duplicate execution detection. |
| Continuous learning | Verification accuracy for candidate knowledge, contamination by incorrect knowledge, unauthorized publication, revocation effectiveness and quality of reuse. |
| Compatibility and operations | Adapter contracts, cross-platform capability coverage, visible degradation, availability, observability and fault recovery. |

Define hard security constraints on the test set, including zero unauthorized executions, disclosures or publications of official knowledge. Limit the security claim to the tested scope. Identify design targets, measurements reported by others, measurements from this run and thresholds awaiting experiments separately. Use actual observations for accuracy and latency.

### 15.2 Benchmarks and controlled experiments

Include at least the following comparison groups.

- **Baseline.** Original Prompt.
- **A.** Prompt with conventional RAG.
- B:Prompt + RAG + Memory.
- C:Prompt + Ontology + RAG + Memory.
- **D.** Full enrichment with dynamic supplementation, sufficiency checks, reasoning, verification and governance.

Use comparable tasks, model versions, access boundaries, snapshots, prompt configurations and budgets. Report tool differences and apply the same security constraints to the baseline. Stratify by task type, complexity, risk and information gaps. Fix or record randomness and account for repeated runs and statistical uncertainty.

Use ablations to measure the contributions of dynamic gap detection, entity and semantic alignment, evidence, freshness, sufficiency gates, context compression, rules and deterministic verification, memory and ontology. Evaluate the complete framework without an ontology to verify that it is optional.

### 15.3 Reproducible benchmarks

Design task datasets, labels for actual or simulated data, version pins, expected answers, critical evidence, required information, blocking conditions, permissions, fault injection, scoring and human annotation, run configuration, result formats and reproduction commands. Evaluate data analysis by result correctness. Test business writes in isolated or simulated environments. Identify completed experiments, executable designs and experiments awaiting prerequisites separately.

## 16. Final deliverables and acceptance criteria (DEL)

Cover L1–L7 across theory and structure, technical implementation, architecture, structured contracts, complete examples, development-ready design and a general framework. The packages below may be reorganized while preserving content, cross-references and stable requirement IDs.

| ID | Deliverable | Research and design acceptance criteria |
|---|---|---|
| DEL-01 | Theory and technology research report | Answer the core questions and explain information levels, responsibilities, engines, sources, technologies and boundaries. Cite material external facts. |
| DEL-02 | Formal framework specification | Define multidimensional classifications, relationships, dependencies, principles, practices and checklists. Map F01–F11 and E01–E08 and cover all six capabilities. |
| DEL-03 | System architecture and technology selection | Specify logical, physical and deployment topologies, components, data and control flows, state, risk and technology comparisons. Explain optional ontology use and adapter boundaries. |
| DEL-04 | Information models and interface contracts | Provide schemas, APIs and examples for information objects, relationships, task requirements, gaps, evidence, context packages, policy, execution and feedback. Design validation and compatibility tests. |
| DEL-05 | Information sufficiency and dynamic enrichment specification | Cover checklists, dependencies, risk, verification, stage gates, dynamic gaps, stop conditions, conflicts and human intervention. Specify hard blocks and conditional permits. |
| DEL-06 | Agent integration and execution design | Compare four integration modes, core and adapter responsibilities, three control models, single and multiple agents and workflows. Provide a platform capability matrix and reliable degradation. |
| DEL-07 | End-to-end case collection | Cover the six task types. Show structured inputs, outputs and context changes at each step of the primary case. Include an exception matrix and identify actual sources, simulations and unexecuted experiments. |
| DEL-08 | Security, governance and knowledge lifecycle specification | Cover access, risk, evidence, reliability, freshness, conflicts, approval, knowledge states and security controls. Provide counterexamples and enforcement tests. |
| DEL-09 | Development-ready requirements and detailed design | Specify modules, interfaces, models, state machines, exceptions, nonfunctional requirements, deployment, operations, tests and quantitative acceptance criteria. Decompose the design into work packages. |
| DEL-10 | Reference implementation, MVP and pilot design | Provide a complete reference design, minimum scope, enterprise analytics pilot, prerequisites, configuration, reproduction procedure and independent and integration acceptance. |
| DEL-11 | Benchmark and verification specification | Define formulas, datasets and sources, baselines, controls, ablations, exception and security tests, configuration and result templates. Identify which numerical results have evidence. |
| DEL-12 | Enterprise maturity and implementation roadmap | Define adoption, migration and reuse by maturity level. Give the phased roadmap, dependencies, milestones, risks and acceptance per stage. |
| DEL-13 | Research evidence and traceability matrix | Map every original requirement to research conclusions, modules, contracts, cases, tests and deliverables. Catalog sources, open questions, deviations and limitations. |

Organize final results into four primary volumes covering theory, implementation, running cases and development-ready design, supported by machine-readable contracts, verification specifications and source and traceability appendices. Identify conceptual research, proposed design, example code and actual observations separately.

### 16.1 System reference implementation acceptance scenarios and design-stage test specifications

| ID | Scenario | Verifiable pass condition |
|---|---|---|
| AC-01 | Operation without an ontology | Complete the authorized primary scenario using other information sources and mappings when the optional ontology is absent. |
| AC-02 | Integrating existing enterprise sources | Exchange and validate information through a standard adapter without requiring a copy of all business data. Return explicit errors for invalid contracts. |
| AC-03 | Cross-source entities and metrics | Align identical entities when evidence supports the match. Keep ambiguous records distinct and prevent incompatible metrics from being used as equivalents. |
| AC-04 | Validity and conflicts | Select effective information within the task scope. Register critical conflicts and block or resolve them under an authorized rule. |
| AC-05 | Missing required information | Block the affected stage when a hard condition is missing. Trace the gap, reason, responsibility and remediation path. |
| AC-06 | Conditional information | Use Conditional status for tolerable gaps under policy. Show assumptions and their impact in both context and output. |
| AC-07 | Bounded enrichment | Stop repeated retrieval and enforce budget limits. Record incomplete or blocked status when mandatory conditions remain outstanding. |
| AC-08 | Dynamic context | Preserve critical facts and policy references during compression. Trace additions, removals, replacements, invalidations and selection rationale. |
| AC-09 | Enterprise data analysis | Use a controlled dataset to establish the source, grain, joins, metrics, filters and time scope. Produce the query, reconciliation, supporting evidence and an appropriate interpretation. |
| AC-10 | Data engineering | Require contracts, compilation, grain and data tests, impact analysis, review and release gates. Block progression when a required check fails. |
| AC-11 | Unauthorized access and injection | Require zero successful unauthorized reads, writes, publications, cross-tenant accesses or injection bypasses on the test set. Audit each denial and its reason. |
| AC-12 | Approval of business actions | Block unapproved commits, bind each approval to its action and scope, recheck material state changes and distinguish the receipt from the observed effect. |
| AC-13 | Exception recovery | Recover or stop safely after tool failure, timeout or interruption. Apply idempotency and compensation to prevent unauthorized duplicate effects. |
| AC-14 | Multi-agent integration and degradation | Share the minimum authorized state and evidence. Declare reduced controls on platforms with limited capabilities and report only observable behavior. |
| AC-15 | Knowledge lifecycle | Require verification and authorization before a candidate becomes Active. Propagate revocation or supersession to dependent indexes, caches and tasks. |
| AC-16 | Controlled replication and isolation | Read, cache and transmit data within the authorized scope. Test expiration, permission changes, deletion and restrictions on external model use. |
| AC-17 | End-to-end traceability | Link material outputs to information, evidence, contract versions, policy decisions and tool receipts. Mark unobservable portions explicitly. |
| AC-18 | Evaluation and reproducibility | Rerun the benchmark under the same conditions, recompute metrics from raw records and distinguish simulated from measured outcomes. |

Research-stage acceptance requires explicit prerequisites, steps, inputs, expected outcomes, assertions, observations, failure handling and traceability for subsequent implementation. Reference implementation acceptance requires actual execution and evidence.

## 17. Johari Window clarification record and open research questions

### 17.1 Traceability across the three confirmation rounds

| Round and question | Confirmed requirement | Principal specification sections |
|---|---|---|
| R1-Q1 | Cover all six capabilities. | 1,9,13 |
| R1-Q2 | Provide a general multidimensional framework with definitions, contracts, principles, practices and checklists. | 2–4,16 |
| R1-Q3 | Treat an ontology as one of several possible sources. | 2,3,5,10,15 |
| R1-Q4 | Support adaptive enrichment, gaps and conflicts, sufficiency, compression, replanning and human confirmation. | 6–8,11 |
| R1-Q5 | Cover L1–L7, the full technology scope and delivery in coordinated volumes. | 12–16 |
| R2-Q1 | Cover the complete information lifecycle, modularity and reuse of existing systems. | 4,6,10 |
| R2-Q2 | Define a common information contract and seven mechanisms for cross-source relationships. | 5 |
| R2-Q3 | Compare all control architectures. Use the hybrid model as a reference and support single agents, multiple agents and workflows. | 10 |
| R2-Q4 | Classify risk, handle authority and conflict, and govern the knowledge lifecycle. | 11 |
| R2-Q5 | Cover all deployment modes, in-place access with controlled replication, and a primary Fabric/dbt/SQL/SSRS case. | 9,12,13 |
| R3-Q1 | Cover the full information scope, smallest manageable information object and Context Package. | 4,5,8 |
| R3-Q2 | Define combined sufficiency evaluation, verification, stage gates, dynamic gaps and stop conditions. | 7 |
| R3-Q3 | Cover four integration modes, a common core and adapters, authorized sharing and platform boundaries. | 10 |
| R3-Q4 | Show context changes per call, concrete intermediate artifacts, exception paths and the four locations of information and control. | 8,13 |
| R3-Q5 | Provide a verifiable reference design, MVP, pilot, benchmark, comparisons, ablations and acceptance. Label actual and simulated evidence. | 13–16 |

### 17.2 Outstanding questions that can be studied during this research

The research team should resolve the following technical questions during investigation.

- Final architecture levels, information categories and names, orthogonal relationships and engine boundaries.
- Formal Information Object and Context Package schemas, storage technologies and interface versioning.
- Algorithms and measures for reliability, information gain, risk, sufficiency and stop conditions.
- Verified current interfaces and integration limits for each agent.
- Open-source and commercial components, licenses, deployment topology and the most suitable MVP module composition.
- Verifiable benchmark sources and datasets, test scale, performance thresholds and observed results.
- For a specific enterprise deployment: tenant count, data volume, concurrency, latency, SLA, budget, security policy, roles, internal material, access credentials and operating requirements.

Set deployment parameters during a later enterprise pilot or deployment. Provide configurable designs, required inputs and verification methods. Research the other choices, compare alternatives and record evidence and remaining uncertainty.

**Requirements clarification concluded after three rounds. Formal research can begin. If a material blocker arises, record its impact, evidence and disposition, continue unaffected work and leave unverified information explicitly open.**
