"""Read-only form content assembled from the handoff packet and the local journal."""
import hashlib
import json
from pathlib import Path


SCOPES = {
    "A01": "Core process and running time", "A02": "Segregation of storage from tenants", "A03": "Table of contents, indicators and time maps",
    "A04": "Authorized retrieval and ranking", "A05": "Context Projection and Withdrawal", "A06": "Rules read appropriate",
    "A07": "Policy implementation and audit", "A08": "Workflow and Recovery", "A09": "Report Build & Release",
    "A10": "Interfaces compatible with version", "A11": "Hosts fit with models", "A12": "Audit and observationability",
    "A13": "Sources, exports and isolation", "A14": "Checking of evaluation records and coverage",
}
SCOPE_BATCH = {
    "A01": "G2", "A10": "G2", "A02": "G2", "A07": "G2", "A12": "G2",
    "A08": "G3", "A03": "G3", "A13": "G3",
    "A04": "G4", "A05": "G4", "A06": "G4", "A09": "G4", "A11": "G4", "A14": "G4",
}
SITES = {
    "IDENTITY": "Identity and competence", "SOURCE": "Operational data sources", "MODEL": "Models and Accounts",
    "ACTION": "Operations and compensation", "REPORT": "Reporting Platform", "KNOWLEDGE": "Knowledge and preservation",
    "OPERATIONS": "Run & Restore", "EVALUATION": "Real business assessment",
}
Q_FIELDS = {
    "Q01": ("Business scenes and actions", "Representative users served by the first industry, six types of competencies and individual business actions allowed to be implemented"),
    "Q02": ("Identity and authorization", "Identification provider, tenant and post, data domain, scope of authorization, approval chain, segregation of duties and exceptions"),
    "Q03": ("Geographical and data boundaries", "Data classification, permitted areas and model accounts, exports, logs and back-up retention rules"),
    "Q04": ("Capacity, service objectives and budget", "Operating load, representational peaks, service targets, restoration of domain, rates, budget ceilings and calibration"),
    "Q05": ("Data authority and time syntax", "Authorised source, version, snapshot watermark, valid time, recording time, time zone and row privileges"),
    "Q06": ("Standard answers and assessment thresholds", "Independent sample, hierarchical weight, independent rating by two reviewers and adjudication, two types of error costs, ex ante non-poor industry and statistical calibration"),
    "Q07": ("Hosts, accounts and operational detection", "Host, model and account version, permissible operation, quota, control grade and capacity change disposal for each tool"),
    "Q08": ("Operations and compensation", "Allows real movements, risk ranking, submission of authorizations and conditions, independent readback and compensation rights"),
    "Q09": ("Source and Platform Fitness", "Named sources and platforms, adapter versions, reading and writing operations, delete observations, watermark, independent readback and retreat"),
    "Q10": ("Withdrawal, preservation and liquidation", "Independent role, withdrawal time frame, statutory preservation, backup and media clean-up, release of preservation authority"),
    "Q11": ("Artiffact, license and support", "By actual process Document Issuer, version and product digest, license, distribution use, duration of support and alternatives"),
    "Q12": ("Freezing scope and compliance exceptions", "List of mandated positions for mandatory conflict of original research with additional security requirements, formal change, exceptional clearance and independent security review"),
}
MODES = {"LOCAL":"Local deployment", "PRIVATE":"Private cloud deployment", "PUBLIC":"Cloud deployment", "HYBRID":"Mixed deployment"}
ROOT_TASKS = {
    "W00-T01": ("Review of signature baseline and evidence index", "Baseline and evidence custodian", "F1.1, CR-F2-003 and G1-r1 joint objects"),
    "W05-T01": ("First implementation of the interpretation of the registration rules", "Rule and Governance Manager", "BOUND-A06-G, only allowed standardisation rules and sealed saving input"),
    "W12-T01": ("Register the offline rating of the storage input", "Officer-in-charge of evaluation", "BOUND-A14-G, restricted to component scoring and empty coverage"),
}


def read_json(path):
    return json.loads(path.read_bytes())


def text_fields(specs, positive):
    fields = []
    for key, label, field_type in specs:
        if field_type=="datetime-local":
            label+="(Shanghai Time, UTC+08:00)"
        field={"key":key, "label":label, "type":field_type, "requiredFor":[positive]}
        if key=="pin" or key.endswith("_sha256"):
            field["format"]="sha256"
        if key=="timezone":
            field.update(type="select", options=["Asia/Shanghai"])
        fields.append(field)
    return fields


def authority(positive):
    return text_fields([
        ("authority_id","Respondent ' s name or organizational identity number","text"),
        ("role","Positions and representative authority and responsibility","text"),
        ("authority_record_id","Original examining record number and basis of authority","textarea"),
        ("evidence_ref","Independently verifiable original location and SHA-256 digest","textarea"),
    ], positive)


def period(positive):
    return text_fields([
        ("valid_from","Time of entry into force","datetime-local"), ("expires_at","Due date","datetime-local"),
        ("timezone","time zone or UTC offset","text"), ("revocation","Withdrawal channels and responsible persons","text"),
    ], positive)


def object_fields(positive):
    return text_fields([
        ("environment","Name Environment","text"), ("tenant","Tenant","text"), ("site","Site","text"),
        ("source","Source or host","text"), ("account","Controlled custody references to accounts","text"),
        ("adapter","Adapter","text"), ("version","Component and interface version","text"),
        ("operation","Specific operations allowed","textarea"),
    ], positive)


def context(**values):
    return [{"label":key, "text":str(value)} for key,value in values.items() if value is not None and value!=""]


def group(key, label, short, description, items):
    return dict(id=key, label=label, short=short, description=description, items=items)


def item(node, title, summary, details, fields, positive, negative, sha=None, positive_label=None):
    result = dict(id=node, title=title, summary=summary, context=details,
                  fields=fields + [{"key":"remarks","label":"Limitations, reasons for return or material not available","type":"textarea"}],
                  decisions=["",positive,*negative], positive=[positive])
    if sha:
        result["subjectSha256"]=sha
    if positive_label:
        result["decisionLabels"]={positive: positive_label}
    return result


def ref_lines(refs):
    return "\n".join(f"{path}  {digest}" for path,digest in refs.items())


def verified(root, path, expected):
    if hashlib.sha256((root/path).read_bytes()).hexdigest()!=expected:
        raise ValueError(f"Confirm object’s digest does not match the handing over package {path}")
    return expected


def registry_items(root, packet, events):
    yes="Submission of letter-registry material"
    items=[item("REGISTRY","Provide current trusted account book","The original identity, validity period and withdrawal status are verified by the record keeper, and a snapshot is delivered through an independent channel.",
        context(**{"Current Basis":packet["requester_statement"]},**{"Foundations of governance":"F1.1, CR-F2-003 and PRODUCT-METHODS are required to remain ACTIVE at the time of export; the latest withdrawal status of A06-G, A14-G is verified, respectively."},
                **{"Schedule binding":packet["dag_sha256"]},**{"Export Format":"eaief-receipt-export-v1; list of evidence is based on the directory in which the document is exported."}),
        authority(yes)+text_fields([
            ("case_id","organizational arrangement case number","text"),("target_id","Target candidate or system number","text"),
            ("target_version","immutable candidate version","text"),("registry_owner","Names, records, custodians and channels of verification","text"),
            ("ledger","Organisation leedger Exporting File Location","textarea"),("pin","Independently obtained export documents SHA-256","text"),
            ("pin_source","Provide independent and credible channels and verification records for diggers","textarea"),
            ("governance_basis","Original digest, current status and G1 withdrawal query results for three governance objects","textarea"),
            ("exported_at","Organization snapshot export time","datetime-local"),("valid_until","The end point of the Division’s snapshot","datetime-local"),
            ("timezone","time zone or UTC offset","text"),
        ],yes),yes,["Material to be submitted","Currently unavailable"])]
    for node,(title,owner,scope) in ROOT_TASKS.items():
        refs=events[node]["evidence"]
        index,= (p for p in refs if p.endswith(".evidence-index.json"))
        for p,h in refs.items():
            verified(root,p,h)
        review_path,= (p for p in refs if p!=index)
        review=read_json(root/review_path)
        if node=="W05-T01":
            artifacts={"src/eaief/gates/bounded/replay.py":review["candidate"],
                       "src/eaief/gates/bounded/_sealed.py":review["worker"]}
        elif node=="W12-T01":
            artifacts={"tests/evaluation/sealed/replay.py":review["source_sha256"]}
        else:
            artifacts={"evidence/baselines/baseline-lock.json":review["subject_sha256"]}
        for path,h in artifacts.items():
            verified(root,path,h)
        yes="Submit the basis for registration of this task"
        items.append(item(node,title,"Please record a review of the local origin certificate and the independent opinion, with reference to this official case number and the candidate version.",
            context(**{"Positions of responsibility":owner},**{"Scope of applicability":scope},**{"Local Status":packet["local_work"][node]},
                    **{"Audit completed implementation":ref_lines(artifacts)},**{"Index Summary of Local Evidence":refs[index]},**{"Contained evidence":ref_lines(refs)}),
            authority(yes)+period(yes)+text_fields([
                ("case_id","organizational arrangement case number","text"),("target_id","candidate ID","text"),("target_version","Candidate version","text"),
                ("producer_id","The identity of the registered and verified implementer","text"),("reviewer_id","Independent evaluation of identity after verification","text"),
                ("subject_sha256","Actual implementer of this record SHA-256","text"),
                ("binding_scope","Subject, operation and upstream of this review","textarea"),
                ("review_sha256","Independent review of SHA-256","text"),
            ],yes),yes,["Return the refills","postpone registration"],next(iter(artifacts.values()))))
    return items


def scope_items(root, packet):
    items=[]
    for row in packet["research"]:
        adr=row["node"].removeprefix("X-")
        sub=row["subject"]
        sha=verified(root,sub["path"],sub["sha256"])
        yes="Submission of the right to adopt decisions"
        poc="\n".join(f"{key}({','.join(v['must_test_in_bounded_operation'])}) {v['bounded_interpretation']}"
                      for key,v in row["original_poc"].items())
        items.append(item("S-"+adr,SCOPES[adr],row["operation"],
            context(**{"Signature and approval":SCOPE_BATCH[adr]},**{"Subrange":row["scope_id"]},**{"Technically responsible parties":row["owner"]},**{"Experiments and independent audits":f"{row['node']} → {row['independent_review']} → S-{adr}"},
                    **{"Use preset":",".join(row["scope_prerequisites"])},**{"Application of decisions":",".join(row["Q"])},**{"Original technology threshold":poc},
                    **{"Object and evidence":ref_lines(row["local_evidence"])},**{"Outside range":row["exclusions"]},**{"The entire structure decision is not yet available":row["full_ADR_gap"]},**{"Restart Condition":row["reopen"]}),
            authority(yes)+period(yes)+text_fields([
                ("case_id","Official setup number","text"),("target_id","candidate ID","text"),("target_version","immutable candidate version","text"),
                ("reviewer_id","Independent technical evaluation identity","text"),("review_sha256","Correspond R Independent audit of nodes SHA-256","text"),
                ("upstream_receipts","Current records directly preset","textarea"),
                ("scope_claims","Sign the parent node and the target's fingerprints for this time.","textarea"),
            ],yes)+object_fields(yes)+text_fields([
                ("adoption_operation","Application of the original acceptance standards","textarea"),
                ("object_manifest","When multiple objects, specify the complete object, version, operation and independent limits; the exclusion dimension must be justified","textarea"),
                ("q_resolution","Applicable real value for Q entry, artifact licence, liability and use limits","textarea"),
            ],yes),yes,["Return Amendment","Decline adoption","not adopt temporarily"],sha,positive_label="Approval (submission of original right)"))
    return items


def site_items(packet):
    items=[]
    for row in packet["site_entries"]:
        suffix=row["node"].removeprefix("ENTRY-I-")
        yes="Submit a special test admission decision"
        items.append(item(row["node"],SITES[suffix]+"Test Window",row["operation"],
            context(**{"Co-signatory posts":row["signatories"]},**{"Conditions for application":row["prerequisites"]},**{"Object Dimensions":row["object_key"]},
                    **{"admission decision":"\n".join(row["acceptance"])},**{"Follow-up Node":f"TRIAL-I-{suffix} → QUAL-I-{suffix}; To execute and confirm receipt according to the current permission."}),
            authority(yes)+object_fields(yes)+text_fields([
                ("case_id","Field setup number","text"),("target_id","Target number","text"),("target_version","Candidate version","text"),
                ("subject_sha256","This proposed test or test protocol SHA-256","text"),("reviewer_id","An independent audit or risk-reviewed identity.","text"),
                ("region","Region and data location","text"),("site_owner","Sites and resource managers","text"),
                ("policy_epoch","Policy version or permissions","text"),("window_start","Window Start","datetime-local"),
                ("window_end","Window End","datetime-local"),("expires_at","Approval due date","datetime-local"),
                ("timezone","time zone or UTC offset","text"),("limits","Data coverage, level of access, quotas and cost caps","textarea"),
                ("readback","Independent Observer and Readback Evidence Location","textarea"),("recovery","Interception, refund and account recovery liability and cut-off date","textarea"),
            ],yes),yes,["window pending","Return of application"]))
    return items


def question_items(packet):
    items=[]
    for row in packet["questions"]:
        node=row["id"];title,prompt=Q_FIELDS[node];yes="Submission of a reply of real value"
        items.append(item(node,title,row["question"],
             context(**{"Existing decisions":row["existing"]},**{"To be done by authority":row["required_from_owner"]},**{"Application of field range":",".join(row["scope_ids"])},
                     **{"Candidate range":",".join(row["candidate_G_scopes"])},**{"When real value is missing":row["safe_default"]}),
             authority(yes)+period(yes)+text_fields([
                 ("answer",prompt,"textarea"),("subject_sha256","_Other Organiser SHA-256","text"),
                 ("binding_scope","Applicable organization, candidate version, scope, source, role, operation and exceptions","textarea"),
             ],yes),yes,["Need other authority","lacking actual values"]))
    return items


def gold_item(root, events):
    yes="Submission of pre-registration materials"
    refs=events["W12-T02"]["evidence"]
    protocol,= (p for p in refs if p.endswith("/protocol.json"))
    source=read_json(root/protocol)
    for p,h in refs.items():
        verified(root,p,h)
    return item("W12-T02","Pre-registration, business, standard answers, evaluation protocols.","Please determine the true value of the business, two independent reviewers, adjudication and the statistical threshold before looking at the results of the candidate assessment.",
        context(**{"Pre-registration":",".join(source["requires_organization_accepted"])},**{"Responsible party":"Chief of operations, two independent field experts, adjudication, quality and security"},
                **{"Scale of assessment":"The 24-type task x 14 variants x 3 seeds, for a total of 1,008 grids. The official business sample is kept under separate seal."},
                **{"Local Preparation Protocol":f"{protocol}  {refs[protocol]}"},**{"Related matters":"Q06,ENTRY-I-EVALUATION,F3-SLICE,F4"}),
        authority(yes)+period(yes)+text_fields([
            ("subject_sha256","This time, pre-registration, protocol and sample commitment.","text"),("candidate_version","Locked candidate version with artifact SHA-256","text"),
            ("sample_owner","Sample owner, source privileges, uses and removal of sensitive data","textarea"),
            ("gold_manifest","List of sealed-saved samples, independent real-value source, overlays, and digest","textarea"),
            ("raters","Fill out two business evaluators and an independent basis for separation of duties","textarea"),
            ("holdout","Holdout set custodian, first disclosure conditions, exposure already in place and follow measures","textarea"),
            ("thresholds","Determinants, weights, hard-termination conditions, two types of error costs, non-deficit boundary and inter-territory methods","textarea"),
            ("limits","Assessment of resource levels, scope of application and evidence recovery","textarea"),
        ],yes),yes,["Additional pre-registration required","temporary absence of business samples"])


def stage_items(packet):
    titles={"F3-SLICE":"Pilot Slices and Admission Materials","ENTRY-F3":"Pilot induction materials","RUN-F3":"Prominent pilot implementation materials",
            "F3":"Pilot signature materials","F4":"Complete product acceptance material"}
    stages=[]
    for node,rec in packet["stages"].items():
        details=rec["detail"]
        mode=next((label for code,label in MODES.items() if node.endswith("-D-"+code)),None)
        if mode:
            action={"ATTEST":"Exercise witness material","F5":"Site Launch Signing Materials","DEPLOY":"Deployment and readback materials"}[node.split("-")[0]]
            title=mode+" · "+action
            accountable="Head of site, head of issuance and exit, head of security and duty"
        else:
            title=titles[node]
            accountable="Chief of Operations, Sources, Security and Pilot Environment" if node!="F4" else "Full product acceptance, operational specialist and independent quality officer"
        steps=details.get("steps") or [details.get("entry",""), details.get("specific_test","")]
        checks=details.get("acceptance",[])
        if isinstance(checks,str):checks=[checks]
        yes="Future standards for acceptance and inspection Material requirements"
        stages.append(item(node,title,"This column is used to designate the person responsible, to group the material and to record the gap. Formal confirmation of receipt shall be made in accordance with the original acceptance and inspection standards after the pre-set entry into force.",
            context(**{"Stage":node},**{"Positions of responsibility":accountable},**{"Deployment pattern":mode},**{"Direct Forward":",".join(rec["deps"])},
                    **{"We need to get ready":"\n".join(filter(None,steps))},**{"Acceptance criterion":"\n".join(checks)}),
            text_fields([("coordinator","Name of focal point and responsible position","text"),("case_scope","Expected case number, candidate and range of operations","textarea"),
                         ("evidence_ref","Positioning, Versions and Data on Available Materials","textarea"),("remaining","Forward receipt, missing conditions and filling of the responsible party","textarea")],yes)
            + (text_fields([("site","Proposed site","text"),("region","Proposed region","text"),
                            ("delivery","Deployment, exercise, budget, service level, recovery objectives and responsibility for retreat","textarea")],yes) if mode else []),
            yes,["pending arrangement","Material to be completed"]))
    return stages


def build_data(root: Path):
    root=Path(root)
    raw=(root/"evidence/admission/requests.json").read_bytes()
    packet=json.loads(raw)
    events={r["node"]:r for line in (root/"evidence/dispatch/events.jsonl").read_bytes().splitlines() if line.strip()
            for r in [json.loads(line)]}
    groups=[
        group("registry","Organisational registration and initial assignments","Registration of organizations","The source, validity and withdrawal of the signature are verified before the depositary formally arranges the results of the local technology.",registry_items(root,packet,events)),
        group("scopes","Introduction of generic product technologies","Technical Signing Review","ADR determines the structure, PoC is technical validation and G is generic product sub-ranged. Experiments (X), independent review (R) and signature (S) must be tied to the same object.",scope_items(root,packet)),
        group("site","Field-specific testing window","Field Window","SIT is the system integration test environment, IAM is the identity and access management, IdP is the identity provider and KMS is the key management service.",site_items(packet)),
        group("questions","Organizational and operational real value","Organizational decisions","SRE Reliability project for site,SLO For service level objectives,RPO/RTO Recovery sites and recovery time targets, respectively. Please submit the actual values of their respective supervisors.",question_items(packet)),
        group("evaluation","Operations Standard answers and evaluation Pre-registration","Pre-registration for evaluation","The operational, quality and security parties jointly determine the subject of the assessment and the ex ante judgement.", [gold_item(root,events)]),
        group("stages","F3 to F5.","The acceptance standards. Ready.","The material is grouped by phase and deployment. The formal result is based on the separate receipt of the corresponding presentation.",stage_items(packet)),
    ]
    return dict(title="EAIEF Development admission and manual confirmation form",packetSha256=hashlib.sha256(raw).hexdigest(),dagSha256=packet["dag_sha256"],groups=groups)
