"""Project registered SIM planning atoms through independent PostgreSQL and a current context grant."""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import rfc8785

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/context"),str(ROOT/"experiments/W08")]
from context_fixture import authority
from eaief.approval import provision
from eaief.budget import BudgetLedger
from eaief.context import ContextService
from semantic_query import DEFINITION


def encoded(value):
    return rfc8785.dumps(value)


def pin(value):
    return sha256(encoded(value)).hexdigest()


def profile_for(task,dialect="sqlite",query_parameters=None):
    def ref(kind,identity):
        return dict(tenant="site_east",kind=kind,id=identity,revision=1)
    params=dict(DEFINITION,cutoff=20,role="analyst") if query_parameters is None else deepcopy(query_parameters)
    return dict(query_parameters=params,dialect=dialect,grain=params["grain"],asset_refs=[ref("source",n) for n in ("work_fact","time_fact","employee_dim")],
                metric_refs=[ref("information",params["metric"])],max_rows=100,timeout_ms=1500,max_nodes=4,
                repo_ref=ref("artifact","SIM-isolated-repo"),base_commit=sha256(b"registered-local-repository").hexdigest(),
                artifact_kinds=["dbt","report","pipeline","tests"],allowed_paths=["models/","reports/","pipelines/","tests/"],
                impact_refs=[ref("source","work_fact")],test_refs=[ref("specification","P08/keyed")],release_target="isolated-worktree",
                target_ref=ref("source","source-one"),target_version="1",recovery_plan_ref=ref("plan","manual-readback"),
                risk_vector=dict.fromkeys(("impact","irreversibility","sensitivity","uncertainty","scope","authority"),1),
                actor="analyst",tenant="site_east",task=task,environment="SIM",purpose="analysis")


def atoms(task,profile):
    dependency={"read-source":[],"compare":["read-source"],"build":["compare"],"ask-action":["build"]}
    effect={"read-source":"read","compare":"read","build":"file_write","ask-action":"draft"}
    contracts={}
    for name in dependency:
        contracts[name]=dict(id=name,tenant="site_east",revision=1,
            input_schema=dict(type="object",properties={"parameters":{"type":"object"}},required=["parameters"],additionalProperties=False),
            output_schema=dict(type="object",properties={"proposal":{"type":"object"}},required=["proposal"],additionalProperties=False),
            effect=effect[name],auth_scope=dict(domain="fixture-skill",purpose="analysis",environment="SIM",task=task,actor="analyst"),
            idempotency="content-digest",timeout_ms=1000,preconditions=dependency[name],postconditions=["result:"+name],
            risk="local-synthetic",source_commit_capability="none",status_supported=False,compensation_supported=False,producer_ref="site_east:M07")
    return dict([("plan-profile",profile)]+[("capability-"+name,dict(contract=c,status="available")) for name,c in contracts.items()])


def item(task,kind,document):
    return dict(tenant="A",scope="isolated/"+task,kind=kind,text=encoded(document).decode(),unit="registered descriptor",
                root="sha256:"+pin(document),approved=True,valid_from=0,valid_until=100,known=1)


@contextmanager
def planning_fixture(inputs,pg,out,*,task="matched-plan",dialect="sqlite",query_parameters=None,profile_change=None,changes=None):
    """A nominated profile may narrow the source, dialect, plan fields and permitted query values."""
    from eaief.planning import Planner
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    profile=profile_for(task,dialect,query_parameters)
    profile.update(profile_change or {})
    documents=atoms(task,profile)
    if changes:changes(documents)
    docs=[item(task,k,v) for k,v in documents.items()]
    question="Prepare a matched-period typed plan for "+task
    case=dict(case=task,req=dict(tenant="A",scope="isolated/"+task,as_of=18,epoch=4,required=["plan-profile"]),
              snap=dict(items=docs),question=question,options=["query","engineering","action"],unit="proposal")
    with authority(inputs,pg,out,[case]) as auth:
        contexts=ContextService(auth["catalog"],auth["gate"],out/"contexts.sqlite",lambda prompt:[1],auth["resolve_credential"])
        ref=contexts.prepare(task,question,"full")
        keys={name:Ed25519PrivateKey.generate() for name in ("requester","approver","executor")}
        approval=out/"planning-approval.sqlite"
        provision(approval,"site_east","source-one",4,1,{role:key.public_key().public_bytes_raw() for role,key in keys.items()})
        quota=BudgetLedger(out/"planning-budget.sqlite",out/"nominal-receiver.sqlite")
        quota.initialize({"proposal_nodes":4})
        planner=Planner(contexts,out/"plans.sqlite",approval_source=approval,budget_ledger=quota)
        def update(kind,new,revision=2):
            entity=task+"/item-"+str(list(documents).index(kind))
            row=item(task,kind,new)
            auth["item"](task,entity,dict(row,tenant="site_east"),revision=revision)
            return contexts.prepare(task,question,"full")
        yield dict(planner=planner,context_ref=ref,params=dict(query=deepcopy(profile["query_parameters"]),engineering={},action={"quantity":1}),
                   contexts=contexts,authority=auth,profile=profile,documents=documents,approval_keys=keys,approval_source=approval,
                   budget=quota,update=update,task=task,question=question)
