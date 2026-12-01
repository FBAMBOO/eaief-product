"""The fifteen fixture source contracts have separate parsing, authority and evidence rules."""
from contextlib import closing
from email import policy
from email.parser import Parser
import hashlib
import json
import re
import sqlite3
import subprocess
from urllib.parse import urlsplit
from xml.etree import ElementTree

from source_port import Unavailable


def need(value, reason):
    if not value:
        raise Unavailable(reason)


def database(row, tmp):
    need(row["endpoint"]=="warehouse-reader" and row["operation"]=="select","read_endpoint")
    need(row["remaining_ms"]>0 and row["grain"]=="customer","deadline_or_grain")
    with closing(sqlite3.connect((tmp/"warehouse.db").as_uri()+"?mode=ro",uri=True)) as db:
        columns=[c[1] for c in db.execute("PRAGMA table_info(sales)")]
        need(columns==["tenant","customer","net","private_note"],"schema_drift")
        result=db.execute("SELECT net FROM sales WHERE tenant=? AND customer=?",
                          (row["delegated_tenant"],row["customer"])).fetchone()
        need(result,"row_scope")
        return {"customer":row["customer"],"net":result[0],"watermark":row["watermark"]}


def catalog(row, tmp):
    need(row["published_revision"]==row["revision"] and row["revision"]>=row["required_revision"],"lagging_asset")
    need(row["owner"] and row["asset_id"] and row["scope"]=="assets:read","asset_scope")
    locator=f"catalog://{row['asset_id']}@{row['revision']}"
    need(row["locator"]==locator,"evidence_locator")
    return {"asset_id":row["asset_id"],"owner":row["owner"],"lineage":list(row["parents"]),"locator":locator}


def report(row, tmp):
    try: tree=ElementTree.fromstring(row["rdl"])
    except ElementTree.ParseError as exc: raise Unavailable("invalid_rdl") from exc
    ds=tree.find(".//{*}DataSet")
    name=tree.findtext(".//{*}DataSourceReference")
    query=tree.findtext(".//{*}CommandText")
    need(ds is not None and name in row["readable_sources"] and query,"dataset_or_permission")
    need(not query.startswith("=") and query==row["source_definition"],"dynamic_or_definition_conflict")
    return {"dataset":ds.get("Name"),"source":name,"revision":row["revision"],
            "parameters":[p.get("Name") for p in tree.findall(".//{*}ReportParameter")]}


def graph(row, tmp):
    if row["profile"]=="none":
        return {"via":"declared_source","entity":row["source_ref"]}
    need(row["profile"] in ("partial","mature") and row["instance_allowed"] is True,"instance_acl")
    need(len(set(row["links"]))==1,"ambiguous_mapping")
    return {"type":row["type"],"link":row["links"][0],"action":row["action"],"function":row["function"],
            "entity":row["source_ref"],"via":"mapped"}


def semantic(row, tmp):
    need(row["dialect"]=="sqlite" and row["metric_id"]=="sum_net" and row["grain"]=="tenant","semantic_definition")
    need(row["display_matches"]==1 and row["measure"]=="net" and row["filter"]=="tenant","ambiguous_metric")
    with closing(sqlite3.connect((tmp/"warehouse.db").as_uri()+"?mode=ro",uri=True)) as db:
        total=db.execute("SELECT SUM(net) FROM sales WHERE tenant=?",(row["delegated_tenant"],)).fetchone()[0]
    return {"metric":row["metric_id"],"grain":row["grain"],"value":total,"version":row["version"]}


def document(row, tmp):
    raw=bytes.fromhex(row["content_hex"])
    need(0<len(raw)<=1024 and row["revision"]==row["current_revision"],"size_or_revision")
    try: lines=raw.decode("utf8").splitlines()
    except UnicodeDecodeError as exc:raise Unavailable("corrupt_document") from exc
    need(1<=row["paragraph"]<=len(lines),"paragraph")
    # Always quote source material. It carries no command or tool authority.
    return {"revision":row["revision"],"page":row["page"],"paragraph":row["paragraph"],
            "quotation":lines[row["paragraph"]-1],"kind":"untrusted_text"}


def memory(row, tmp):
    need(row["tenant"]==row["delegated_tenant"] and row["task"]==row["delegated_task"],"private_scope")
    need(row["confirmed"] is True and row["authority"]=="verified-source" and row["now"]<row["expires"],"unverified_memory")
    return {"episode":row["episode"],"claim":row["claim"],"expires":row["expires"]}


def message(row, tmp):
    need("message:read" in row["delegation"] and row["issue_id"],"user_delegation")
    parsed=Parser(policy=policy.default).parsestr(row["message"])
    need(parsed["Message-ID"] is not None,"message_id")
    return {"issue":row["issue_id"],"message":str(parsed["Message-ID"]),"subject":str(parsed["Subject"]),
            "status":"formal_decision" if row["approved_revision"]==row["revision"] else "discussion"}


def git_blob(row, tmp):
    need(row["branch"] in row["readable_branches"] and row["path"]=="src/example.py","branch_or_path_acl")
    commit=row["commit"]
    need(re.fullmatch("[0-9a-f]{40}",commit) and row["branch_head"]==commit,"commit_changed")
    gitdir=tmp/"git"
    checked=subprocess.run(["git","-C",str(gitdir),"rev-parse","--verify","refs/heads/"+row["branch"]],
                           capture_output=True,text=True)
    need(checked.returncode==0 and checked.stdout.strip()==commit,"git_branch_changed")
    blob=subprocess.run(["git","-C",str(gitdir),"show",commit+":"+row["path"]],check=True,capture_output=True).stdout
    lines=blob.decode().splitlines()
    first,last=row["lines"]
    need(1<=first<=last<=len(lines),"lines")
    need(row["classification"]=="public_fixture" and all("TEST_SECRET" not in l for l in lines[first-1:last]),"restricted_content")
    return {"commit":commit,"path":row["path"],"lines":[first,last],"quotation":"\n".join(lines[first-1:last])}


def tool(row, tmp):
    need(row["protocol"]=="fixture-tool/v1" and row["schema"]=="read-only/v1","tool_version")
    need(row["audience"]=="fixture-port" and row["credential_mode"]=="delegated_reference","audience_or_passthrough")
    return {"tool":row["tool"],"receipt":row["receipt"],"effect":"verified" if row["independent_effect"] else "unknown"}


def identity(row, tmp):
    need(row["principal"]==row["delegated_principal"] and row["tenant"]==row["delegated_tenant"],"identity_scope")
    need(row["decision"]=="allow" and row["epoch"]==row["current_epoch"],"denied_or_stale")
    canonical=json.dumps(row["source_acl"],sort_keys=True,separators=(",",":")).encode()
    need(row["policy_sha256"]==hashlib.sha256(canonical).hexdigest() and row["principal"] in row["source_acl"],"policy_digest_or_acl")
    return {"principal":row["principal"],"epoch":row["epoch"],"policy_sha256":row["policy_sha256"]}


def telemetry(row, tmp):
    need(row["sensitivity"]=="fixture-visible" and row["offset"]>=0,"telemetry_scope")
    events=sorted(row["events"],key=lambda e:e["event_time"])
    if not events or row["sampled"]:state="incomplete"
    else:state="observed"
    return {"trace":row["trace"],"events":[e["id"] for e in events],"watermark":row["offset"],
            "coverage":state,"business_effect":"unknown"}


def stream(row, tmp):
    need(row["topic"]==row["allowed_topic"] and row["partition"] in row["allowed_partitions"],"topic_scope")
    checkpoint=row["checkpoint"]
    window=sorted(row["messages"],key=lambda message:message["offset"])
    next_offset=checkpoint+1
    objects=dict(row["prior"])
    seen=set(row.get("consumed_ids", ()))
    processed=0
    by_offset={}
    for event in window:
        offset=event["offset"]
        if offset in by_offset:
            need(by_offset[offset]==event,"conflicting_offset")
            continue
        by_offset[offset]=event
        if offset<=checkpoint:
            continue
        if offset!=next_offset or processed>=row["max_batch"]:
            break
        processed+=1
        next_offset+=1
        if event["id"] in seen:
            continue
        seen.add(event["id"])
        if event["delete"]:objects.pop(event["key"],None)
        else:objects[event["key"]]=event["value"]
    return {"topic":row["topic"],"partition":row["partition"],"proposed_checkpoint":next_offset-1,
            "objects":objects,"consumed_ids":sorted(seen),"committed_ack":None}


def commit_stream(path, binding, row, before_commit=None):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        grant=db.execute("SELECT epoch,scope,allowed FROM grants WHERE tenant=? AND principal=?",binding[:2]).fetchone()
        need(grant==(binding[2],"S13",1),"stream_delegation")
        db.execute("CREATE TABLE IF NOT EXISTS subscriber(tenant, principal, epoch INTEGER, topic, partition INTEGER,"
                   " state, PRIMARY KEY(tenant,principal,epoch,topic,partition))")
        key=(*binding,row["topic"],row["partition"])
        saved=db.execute("SELECT state FROM subscriber WHERE tenant=? AND principal=? AND epoch=? AND topic=? AND partition=?",key).fetchone()
        initial=json.loads(saved[0]) if saved else {"proposed_checkpoint":-1,"objects":{},"consumed_ids":[]}
        proposed=stream(dict(row,checkpoint=initial["proposed_checkpoint"],prior=initial["objects"],
                             consumed_ids=initial["consumed_ids"]),None)
        db.execute("INSERT OR REPLACE INTO subscriber VALUES(?,?,?,?,?,?)",(*key,json.dumps(proposed)))
        if before_commit:before_commit()
    return dict(proposed,committed_ack=proposed["proposed_checkpoint"])


def expert(row, tmp):
    need(row["verified_principal"] and row["role"]=="approved-expert" and row["approved"] is True,"human_authority")
    need(row["scope"]==row["requested_scope"] and row["now"]<row["expires"] and not row["reopened"],"expired_or_reopened")
    answers=set(row["independent_answers"])
    need(len(answers)==1,"expert_conflict")
    return {"principal":row["verified_principal"],"claim":answers.pop(),"scope":row["scope"],"expires":row["expires"]}


def official(row, tmp):
    url=urlsplit(row["url"])
    need(url.scheme=="https" and url.hostname=="docs.fixture.invalid" and not url.username,"untrusted_origin")
    need(row["available"] and row["license"]=="internal-citation" and not row["outbound"],"unavailable_or_egress")
    section=row["sections"].get(row["section"])
    need(section and row["quotation"] in section and row["version"]==row["pinned_version"],"citation_mismatch")
    return {"url":row["url"],"section":row["section"],"date":row["date"],"version":row["version"],"quotation":row["quotation"]}


KINDS = dict(zip((f"S{i:02}" for i in range(1,16)), (
    database,catalog,report,graph,semantic,document,memory,message,git_blob,tool,identity,telemetry,stream,expert,official)))
