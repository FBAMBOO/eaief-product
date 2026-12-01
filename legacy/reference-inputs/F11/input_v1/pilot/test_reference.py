import unittest, json, pathlib, copy
from reference import gate, audit_data, query, reconcile, decompose, run, knowledge_transition
from fixture import make_db as _make_db
ROOT=pathlib.Path(__file__).resolve().parents[1]
class ReferenceTests(unittest.TestCase):
    def make_db(self):
        db=_make_db();self.addCleanup(db.close);return db
    def test_no_ontology(self):
        r=run();self.assertTrue(r['reconciled']);self.assertEqual(r['decomposition']['current'],4)
    def test_gate_conflict(self):self.assertEqual(gate({'metric':'conflict'})['decision'],'Blocked')
    def test_gate_missing(self):self.assertEqual(gate({'key':'unknown'})['decision'],'Blocked')
    def test_gate_denied(self):self.assertEqual(gate({'x':'satisfied'},permission='unknown')['decision'],'Blocked')
    def test_soft(self):self.assertEqual(gate({'x':'satisfied'},['causation'])['decision'],'Conditional')
    def test_dependency_cycle(self):self.assertEqual(gate({'a':'satisfied','b':'satisfied'},depends={'a':['b'],'b':['a']})['decision'],'Blocked')
    def test_dependency_missing(self):self.assertEqual(gate({'a':'satisfied','b':'unknown'},depends={'a':['b']})['decision'],'Blocked')
    def test_fanout_and_reconciliation(self):
        db=self.make_db();a=audit_data(db);self.assertGreater(a['direct_fact_join_rows'],a['production_work_rows']);self.assertTrue(reconcile(query(db),a))
    def test_scd_overlap(self):
        db=self.make_db();db.execute("insert into employee_dim values('e1','X','2026-10-15','2026-11-15')");a=audit_data(db);self.assertGreater(a['temporal_mapping_violations'],0);self.assertFalse(reconcile(query(db),a))
    def test_missing_time(self):
        db=self.make_db();db.execute("delete from time_fact where employee_id='e1' and work_date='2026-11-01' and work_mode='production'");a=audit_data(db);self.assertGreater(a['unmatched_daily_grains'],0);self.assertFalse(reconcile(query(db),a))
    def test_query_permission(self):
        with self.assertRaises(PermissionError):query(self.make_db(),'deny')
    def test_query_only(self):
        import sqlite3
        db=self.make_db();query(db)
        with self.assertRaises(sqlite3.OperationalError):db.execute('delete from work_fact')
    def test_known_numbers(self):
        d=decompose(query(self.make_db()));self.assertEqual((d['baseline'],d['current'],d['within_team_component'],d['mix_component']),(6,4,-1,-1))
    def test_knowledge_no_skip(self):
        with self.assertRaises(ValueError):knowledge_transition('candidate','active',True,True,True)
    def test_knowledge_approval(self):
        with self.assertRaises(PermissionError):knowledge_transition('verified','accepted')
    def test_knowledge_publisher(self):
        with self.assertRaises(PermissionError):knowledge_transition('accepted','active',approval=True)
    def test_knowledge_valid_flow(self):
        s=knowledge_transition('raw','candidate');s=knowledge_transition(s,'verified',verified=True);s=knowledge_transition(s,'accepted',approval=True);s=knowledge_transition(s,'active',approval=True,publisher=True);self.assertEqual(knowledge_transition(s,'revoked',approval=True,publisher=True),'revoked')
    def test_schema_examples(self):
        import jsonschema
        schema=json.loads((ROOT/'contracts/eaief.schema.json').read_text());jsonschema.Draft202012Validator.check_schema(schema)
        for name,example in json.loads((ROOT/'contracts/examples.json').read_text()).items():
            root={**schema,'$ref':'#/$defs/'+name};jsonschema.Draft202012Validator(root,format_checker=jsonschema.FormatChecker()).validate(example)
    def test_schema_bad_fact(self):
        import jsonschema
        schema=json.loads((ROOT/'contracts/eaief.schema.json').read_text());obj=json.loads((ROOT/'contracts/examples.json').read_text())['InformationObject'];obj['evidence_refs']=[]
        with self.assertRaises(jsonschema.ValidationError):jsonschema.Draft202012Validator({**schema,'$ref':'#/$defs/InformationObject'}).validate(obj)
if __name__=='__main__':unittest.main(verbosity=2)
