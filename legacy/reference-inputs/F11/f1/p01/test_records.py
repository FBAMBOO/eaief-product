import copy
from hashlib import sha256
import json
import unittest
from records import Registry, instant, selectable
from server import DEFS, EVENTS, Deny, checked, digest, ref_key, walk_refs
from test_p01 import EX, NOW, sample

class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.info = copy.deepcopy(EX["InformationObject"])
        self.ev = copy.deepcopy(EX["Evidence"])
        self.v = sample(DEFS["Validation"])
        self.info_key = ref_key(self.info["subject_ref"])
        root = self.ev["root_refs"][0]
        self.raw = b"SIM authoritative metric definition 2"
        self.ev["digest"] = "sha256:" + sha256(self.raw).hexdigest()
        scope=digest(self.info["authority_scope"])
        self.v.update(id="v:metric",tenant="SIM",subject_ref=self.info["subject_ref"],producer_ref="SIM:M09",
                      oracle_ref=root,criterion="fact-support:"+scope,evidence_refs=self.info["evidence_refs"],
                      status="pass", input_digest=digest(self.info["content"]), output_digest=digest(self.v["actual"]))
        records={self.info_key:self.info, ref_key(self.info["evidence_refs"][0]):self.ev,
                 ref_key(self.info["trust_assessment"]["validator_refs"][0]):self.v,
                 ref_key(root):{"digest":self.ev["digest"],"root_family":"SIM:root","source_directness":"original_statement"}}
        self.readers={k:{"analyst"} for k in records}
        src=self.info["source"];source=("SIM","analyst",src["source_id"],src["version"],src["locator"])
        self.reg=Registry(records,self.readers,{source},{ref_key(root):self.raw},{(source,scope):{"min_direct_roots":1}})
        self.now=instant(NOW)

    def check(self):
        self.reg.admit("InformationObject",self.info,"SIM:M02","SIM","analyst",self.now)
    def test_fact_integrity_and_scope(self):
        self.check()
        cases=[(self.ev,"polarity","opposes"),(self.v,"subject_ref",self.ev["root_refs"][0]),
               (self.v,"producer_ref","SIM:M02"),(self.v,"status","inconclusive"),(self.v,"criterion","different_scope"),
               (self.info["trust_assessment"],"independence_groups",["SIM:root","reprint"]),
               (self.ev,"digest","sha256:"+"a"*64),(self.v,"input_digest","sha256:"+"f"*64),
               (self.info["source"],"locator","fixture://different"),(self.info,"producer_ref","SIM:agent"),
               (self.info["authority_scope"],"rule_version","unapproved")]
        for obj,key,bad in cases:
            with self.subTest(key=key):
                old=obj[key];obj[key]=bad
                with self.assertRaises(Deny):self.check()
                obj[key]=old
        self.readers[ref_key(self.ev["root_refs"][0])].clear()
        with self.assertRaises(Deny):self.check()
    def test_authority_distinguishes_direct_root_from_restatement(self):
        self.check()
        self.ev["directness"]="retelling"
        with self.assertRaisesRegex(Deny,"INSUFFICIENT_DIRECT_ROOTS"):self.check()
        self.ev["directness"]="direct_observation"
        with self.assertRaisesRegex(Deny,"DIRECTNESS_UNVERIFIED"):self.check()
    def test_fact_counterevidence_and_revocation(self):
        counter=copy.deepcopy(self.ev)
        counter.update(id="other",polarity="opposes")
        self.reg.records[("SIM","evidence","other",1)]=counter
        with self.assertRaisesRegex(Deny,"PENDING_COUNTEREVIDENCE"): self.check()
        counter["revoked"]=True
        self.check()
        self.reg.records[ref_key(self.ev["root_refs"][0])]["revoked"]=True
        with self.assertRaisesRegex(Deny,"REVOKED"):self.check()
    def test_valid_asof_known_and_uncertainty(self):
        t=self.info["temporal"]
        valid=t["valid_from"]["value"]
        known=t["recorded_from"]
        t["recorded_until"]="2026-11-26T00:00:00Z"
        t["valid_until"]={"kind":"instant","value":"2026-12-01T00:00:00Z"}
        self.check()
        self.assertTrue(selectable(self.info,instant(valid),instant(known)))
        self.assertFalse(selectable(self.info,instant(valid),instant("2026-11-20T00:00:00Z")))
        self.assertFalse(selectable(self.info,instant(valid),instant(t["recorded_until"])))
        self.assertFalse(selectable(self.info,instant(t["valid_until"]["value"]),instant(known)))
        t["valid_until"]["value"]=valid
        with self.assertRaisesRegex(Deny,"INTERVAL"):self.check()
        t["valid_until"]={"kind":"unknown","value":None}
        with self.assertRaisesRegex(Deny,"VALIDITY"):self.check()
        t["valid_until"]={"kind":"unbounded","value":None};t["recorded_until"]=known
        with self.assertRaisesRegex(Deny,"INTERVAL"):self.check()
    def test_artifact_hydration_and_digest(self):
        raw=json.dumps(self.info["content"]).encode()
        ar=dict(id="external-content",kind="artifact",tenant="SIM",revision=1,locator="fixture://content",
                digest="sha256:"+sha256(raw).hexdigest(),media_type="application/json",
                valid_until="2026-11-26T00:00:00Z",access_policy_ref="SIM:policy")
        key=ref_key(ar)
        self.reg.records[key]=copy.deepcopy(ar);self.reg.artifacts[key]=raw;self.readers[key]={"analyst"}
        self.info.pop("content");self.info["artifact_ref"]=ar
        self.check()
        self.reg.artifacts[key]=b"{}"
        with self.assertRaisesRegex(Deny,"ARTIFACT_DIGEST"):self.check()
        self.reg.artifacts[key]=raw;ar["access_policy_ref"]="other"
        with self.assertRaisesRegex(Deny,"ARTIFACT_BINDING"):self.check()
        ar["access_policy_ref"]="SIM:policy";self.now=instant(ar["valid_until"])
        with self.assertRaisesRegex(Deny,"EXPIRED"):self.check()
    def test_all_event_types_origin_and_data(self):
        for name,e in EVENTS.items():
            with self.subTest(name=name):
                data=sample(DEFS[e["payload_schema"].split("/")[-1]])
                ev=sample(DEFS["Event"])
                ev.update(id=name,type=name,data=data,tenant="sim",producer_ref="sim:M12",origin_producer_ref="sim:"+e["logical_producer"])
                records={ref_key(r):{} for r in walk_refs(ev)}
                registry=Registry(records,{k:{"audit"} for k in records},set(),{},set())
                registry.admit("Event",ev,"sim:M12","sim","audit",self.now,origin=ev["origin_producer_ref"])
                with self.assertRaisesRegex(Deny,"EVENT_ORIGIN"):
                    registry.admit("Event",ev,"sim:M12","sim","audit",self.now,origin="sim:other")
                ev["data"].pop(e["required_data"][0])
                with self.assertRaisesRegex(Deny,"INVALID_SCHEMA"):
                    registry.admit("Event",ev,"sim:M12","sim","audit",self.now,origin=ev["origin_producer_ref"])
    def test_bound_approval_canonicalization(self):
        b=sample(DEFS["ApprovalBinding"]);b.update(tenant="sim",requester_ref="maker")
        a=sample(DEFS["Approval"])
        a.update(tenant="sim",producer_ref="sim:M10",binding=b,task_id=b["task_id"],binding_digest=digest(b),approver_ref="checker")
        entries={ref_key(r):{} for r in walk_refs(a)}; reg=Registry(entries,{k:{"officer"} for k in entries},set(),{},set())
        def submit():reg.admit("Approval",a,"sim:M10","sim","officer",self.now)
        submit();self.assertEqual(digest(b),digest(dict(reversed(list(b.items())))))
        self.assertEqual(digest({"x":1}),digest({"x":1.0}))
        for field in b:
            old=b[field]
            if isinstance(old,dict):continue
            if field=="expires_at":b[field]="2026-11-27T00:00:00Z"
            elif isinstance(old,int):b[field]=old+1
            elif old.startswith("sha256:"):b[field]="sha256:"+"7"*64
            else:b[field]=old+"changed"
            with self.subTest(field=field),self.assertRaises(Deny):submit()
            b[field]=old
        a["approver_ref"]="maker"
        with self.assertRaisesRegex(Deny,"INVALID_APPROVAL_BINDING"):submit()
    def test_reasoning_replay_resources(self):
        row=sample(DEFS["ReasoningCertificate"])
        artifact={"kind":"artifact","tenant":"SIM","id":"parameters","revision":1}
        outcome={"kind":"artifact","tenant":"SIM","id":"result","revision":1}
        procedure={"kind":"artifact","tenant":"SIM","id":"procedure","revision":1}
        parameters={"units":[24,8],"hours":[4,4]}
        row.update(tenant="SIM",producer_ref="SIM:M06",parameters_ref=artifact,result_ref=outcome,
                   premise_refs=[self.info["subject_ref"]],procedure_ref=procedure,
                   parameter_digest=digest(parameters),outcome="supported")
        for ref,value in [(artifact,parameters),(procedure,"ratio_of_sums/v1"),(outcome,4)]:
            self.reg.records[ref_key(ref)]={"digest":digest(value),"value":value}
            self.readers[ref_key(ref)]={"analyst"}
        def check(): self.reg.admit("ReasoningCertificate",row,"SIM:M06","SIM","analyst",self.now)
        check()
        args=self.reg.resolve(artifact,"SIM","analyst")["value"]
        self.assertEqual(sum(args["units"])/sum(args["hours"]),self.reg.resolve(outcome,"SIM","analyst")["value"])
        row["parameter_digest"]=digest({"units":[999]})
        with self.assertRaisesRegex(Deny,"CERTIFICATE_PARAMETERS"):check()
    def test_verified_receipt_requires_readback(self):
        row=sample(DEFS["Receipt"]);row.update(effect_state="verified",business_status="completed",readback_ref=None)
        with self.assertRaises(Deny):checked("Receipt",row)
        row["readback_ref"]=self.ev["root_refs"][0];checked("Receipt",row)
        row["business_status"]="accepted"
        with self.assertRaises(Deny):checked("Receipt",row)

