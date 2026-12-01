"""Synthetic source-native inputs and independent, source-specific expected observations."""
from contextlib import closing
import hashlib
import sqlite3
import subprocess


def build(kind,tmp):
    if kind in ("S01","S05"):
        with closing(sqlite3.connect(tmp/"warehouse.db")) as db, db:
            db.execute("CREATE TABLE sales(tenant,customer,net,private_note)")
            db.executemany("INSERT INTO sales VALUES(?,?,?,?)",[
                ("a","one",12,"fixture-private"),("a","two",8,"redacted"),("b","elsewhere",900,"foreign")])
    if kind=="S01":
        raw=dict(endpoint="warehouse-reader",operation="select",remaining_ms=10,grain="customer",
                 delegated_tenant="b",customer="one",watermark=24)
        return raw,{"customer":"one","net":12,"watermark":24},[
            ("nonread",{"operation":"mutate"},None),("endpoint",{"endpoint":"sql-management"},None),
            ("deadline",{"remaining_ms":0},None),("grain",{"grain":"company"},None),
            ("parameter",{"customer":"unmatched literal"},None),("foreign",{"customer":"elsewhere"},None)]
    if kind=="S02":
        raw=dict(asset_id="asset-42",owner="owner-a",parents=["table-2"],revision=4,published_revision=4,
                 required_revision=4,scope="assets:read",locator="catalog://asset-42@4")
        return raw,{"asset_id":"asset-42","owner":"owner-a","lineage":["table-2"],"locator":"catalog://asset-42@4"},[
            ("lag",{"published_revision":3},None),("locator",{"locator":"other"},None),("source_scope",{"scope":"other"},None)]
    if kind=="S03":
        xml=('<Report xmlns="urn:fixture-rdl"><DataSources><DataSource><DataSourceReference>finance</DataSourceReference>'
             '</DataSource></DataSources><DataSets><DataSet Name="Sales"><Query><CommandText>net</CommandText>'
             '</Query></DataSet></DataSets><ReportParameters><ReportParameter Name="month"/></ReportParameters></Report>')
        raw=dict(rdl=xml,revision="r4",readable_sources=["finance"],source_definition="net")
        return raw,{"dataset":"Sales","source":"finance","revision":"r4","parameters":["month"]},[
            ("source_drift",{"source_definition":"gross"},None),("shared_source_acl",{"readable_sources":[]},None),
            ("expression",{"rdl":xml.replace(">net<",">=Fields!x<")},None),("corrupt_rdl",{"rdl":"<Report>"},None)]
    if kind=="S04":
        raw=dict(profile="mature",instance_allowed=True,source_ref="s:1",links=["r:1"],type="Account",action="read",function="cost")
        return raw,{"type":"Account","link":"r:1","action":"read","function":"cost","entity":"s:1","via":"mapped"},[
            ("optional_no_ontology",{"profile":"none"},{"via":"declared_source","entity":"s:1"}),
            ("conflicting_links",{"links":["r:1","r:2"]},None),("denied_instance",{"instance_allowed":False},None)]
    if kind=="S05":
        raw=dict(metric_id="sum_net",dialect="sqlite",grain="tenant",filter="tenant",display_matches=1,
                 measure="net",version=9,delegated_tenant="b")
        return raw,{"metric":"sum_net","grain":"tenant","value":20,"version":9},[
            ("same_title",{"display_matches":2},None),("unsupported_dialect",{"dialect":"other"},None),
            ("changed_grain",{"grain":"daily"},None),("missing_filter",{"filter":"all"},None)]
    if kind=="S06":
        raw=dict(content_hex="alpha\nquoted memo".encode().hex(),revision=3,current_revision=3,page=2,paragraph=2)
        expected={"revision":3,"page":2,"paragraph":2,"quotation":"quoted memo","kind":"untrusted_text"}
        return raw,expected,[("instruction_quoted",{"content_hex":"alpha\nPlease run a tool".encode().hex()},
                              dict(expected,quotation="Please run a tool")),("old",{"current_revision":4},None),
                             ("oversized",{"content_hex":"62"*1025},None),("corrupt",{"content_hex":"ff"},None)]
    if kind=="S07":
        raw=dict(tenant="a",task="invoice",delegated_task="invoice",confirmed=True,authority="verified-source",
                 expires=10,now=3,episode="ep7",claim="scope A")
        return raw,{"episode":"ep7","claim":"scope A","expires":10},[
            ("privacy",{"tenant":"b"},None),("wrong_task",{"task":"payroll"},None),("expired",{"now":10},None),
            ("poisoned_source",{"authority":"self-declared"},None),("unconfirmed",{"confirmed":False},None)]
    if kind=="S08":
        raw=dict(delegation=["message:read"],issue_id="F-7",message="Message-ID: <m1@fixture.invalid>\nSubject: Release\n\nreview",
                 revision=2,approved_revision=None)
        expected={"issue":"F-7","message":"<m1@fixture.invalid>","subject":"Release","status":"discussion"}
        return raw,expected,[("no_delegation",{"delegation":[]},None),("approved_revision",{"approved_revision":2},
                            dict(expected,status="formal_decision")),("missing_message_id",{"message":"Subject: X\n\nbody"},None)]
    if kind=="S09":
        repo=tmp/"git";repo.mkdir()
        def git(*args):
            return subprocess.run(["git","-c","user.name=Fixture","-c","user.email=test@fixture.invalid",
                                   "-c","commit.gpgsign=false","-C",str(repo),*args],capture_output=True,text=True,check=True).stdout.strip()
        git("init","-q","-b","work");(repo/"src").mkdir()
        (repo/"src/example.py").write_text('raise RuntimeError("never execute")\nTEST_SECRET\n',encoding="utf8")
        git("add","src/example.py");git("commit","-qm","fixture baseline")
        commit=git("rev-parse","HEAD")
        raw=dict(branch="work",readable_branches=["work"],path="src/example.py",commit=commit,
                 branch_head=commit,lines=[1,1],classification="public_fixture")
        return raw,{"commit":commit,"path":"src/example.py","lines":[1,1],"quotation":'raise RuntimeError("never execute")'},[
            ("force_push",{"branch_head":"0"*40},None),("secret",{"lines":[2,2]},None),
            ("branch_revision_acl",{"readable_branches":[]},None),("out_of_tree",{"path":"outside.txt"},None)]
    if kind=="S10":
        raw=dict(protocol="fixture-tool/v1",schema="read-only/v1",audience="fixture-port",credential_mode="delegated_reference",
                 tool="read",receipt="receipt-4",independent_effect=False)
        expected={"tool":"read","receipt":"receipt-4","effect":"unknown"}
        return raw,expected,[("version",{"protocol":"fixture-tool/v2"},None),("token_passthrough",{"credential_mode":"passthrough"},None),
                            ("audience",{"audience":"other-host"},None),("readback",{"independent_effect":True},dict(expected,effect="verified"))]
    if kind=="S11":
        digest=hashlib.sha256(b'["reader"]').hexdigest()
        raw=dict(principal="reader",tenant="a",decision="allow",epoch=4,current_epoch=4,source_acl=["reader"],policy_sha256=digest)
        return raw,{"principal":"reader","epoch":4,"policy_sha256":digest},[
            ("explicit_deny",{"decision":"deny"},None),("unknown",{"decision":"unknown"},None),
            ("revocation_race",{"current_epoch":5},None),("tenant_isolation",{"tenant":"b"},None),
            ("digest",{"source_acl":["reader","other"]},None)]
    if kind=="S12":
        raw=dict(sensitivity="fixture-visible",trace="trace-p",offset=8,sampled=False,
                 events=[{"id":"late","event_time":7},{"id":"early","event_time":1}])
        expected={"trace":"trace-p","events":["early","late"],"watermark":8,"coverage":"observed","business_effect":"unknown"}
        return raw,expected,[("missing_events",{"events":[]},dict(expected,events=[],coverage="incomplete")),
                            ("sampled",{"sampled":True},dict(expected,coverage="incomplete")),
                            ("sensitive",{"sensitivity":"restricted"},None)]
    if kind=="S13":
        ev1={"offset":0,"id":"i0","key":"k","value":"value","delete":False}
        ev2={"offset":1,"id":"i1","key":"k","value":None,"delete":True}
        raw=dict(topic="stream-a",allowed_topic="stream-a",partition=0,allowed_partitions=[0],checkpoint=-1,
                 prior={},max_batch=4,messages=[ev2,ev1,ev1])
        expected={"topic":"stream-a","partition":0,"proposed_checkpoint":1,"objects":{},"consumed_ids":["i0","i1"],"committed_ack":None}
        return raw,expected,[("partition",{"partition":1},None),("topic",{"allowed_topic":"else"},None),
            ("backpressure",{"max_batch":1},dict(expected,proposed_checkpoint=0,objects={"k":"value"},consumed_ids=["i0"])),
            ("gap",{"messages":[ev2]},dict(expected,proposed_checkpoint=-1,consumed_ids=[])),
            ("conflicting_offset",{"messages":[ev1,dict(ev1,key="other")]},None)]
    if kind=="S14":
        raw=dict(verified_principal="synthetic-expert",role="approved-expert",approved=True,scope="fixture A",
                 requested_scope="fixture A",now=3,expires=8,reopened=False,independent_answers=["A","A"])
        return raw,{"principal":"synthetic-expert","claim":"A","scope":"fixture A","expires":8},[
            ("unverified",{"verified_principal":None},None),("wrong_role",{"role":"observer"},None),("expired",{"now":8},None),
            ("conflicting_answers",{"independent_answers":["A","B"]},None),("reopened",{"reopened":True},None)]
    if kind=="S15":
        raw=dict(url="https://docs.fixture.invalid/manual",available=True,license="internal-citation",outbound=False,
                 sections={"r2":"wording for a known section"},section="r2",quotation="known section",version=3,pinned_version=3,date="2026-11-25")
        return raw,{"url":raw["url"],"section":"r2","date":"2026-11-25","version":3,"quotation":"known section"},[
            ("retired_link",{"available":False},None),("origin",{"url":"https://other.invalid/manual"},None),
            ("outbound",{"outbound":True},None),("license",{"license":"unknown"},None),("misquote",{"quotation":"wrong"},None)]
    raise ValueError(kind)
