"""Bind a cited read to its current task context, source scope and exact source versions."""
from hashlib import sha256
from datetime import date
import json

from business import answer_rules


def propose(contexts, reference, reader, grants, query):
    opened=contexts.reopen(reference)
    context=opened["context"]
    if set(query)!={"department","term","as_of"} or not all(isinstance(s,str) and s.strip() for s in query.values()):
        raise ValueError("Expected department, term and effective date")
    date.fromisoformat(query["as_of"])
    if context["scope"]["environment"]!="SIM" or context["scope"]["purpose"]!="analysis":
        raise PermissionError("The task must allow isolated analysis")
    if grants["tenant"]!=context["tenant"] or grants["actor"]!=context["subject_ref"] or grants["task"]!=context["task_id"]:
        raise PermissionError("Source delegation differs from the task principal")
    facts,=(json.loads(row["text"])["facts"] for row in opened["documents"] if row["kind"]=="case-evidence")
    if facts["query"]!=query:raise PermissionError("Rule question differs from its authorized task")
    if query["department"] not in grants["departments"] or not grants["sources"]:
        raise PermissionError("Department outside source delegation")
    registered=[]
    for key,version in grants["sources"]:
        raw=reader.read(key,version,grants["scope"])
        registered.append(dict(key=key,revision=version,sha256=sha256(raw).hexdigest()))
    return dict(kind="cited_rule_read",tenant=context["tenant"],actor=context["subject_ref"],task=context["task_id"],
                context=reference,scope=list(grants["scope"]),parameters=dict(query),sources=registered)


def execute(plan, contexts, reader, read_delegation):
    """The read authority is provided by the runtime; request data cannot add sources or departments."""
    grants=read_delegation()
    expected=propose(contexts,plan["context"],reader,grants,plan["parameters"])
    if expected!=plan:
        raise PermissionError("Requested rule plan differs from the live delegated sources")
    answer=answer_rules(reader,grants["sources"],grants["scope"],**plan["parameters"])
    if expected!=propose(contexts,plan["context"],reader,read_delegation(),plan["parameters"]):
        raise PermissionError("Delegation or sources changed before rule delivery")
    return answer
