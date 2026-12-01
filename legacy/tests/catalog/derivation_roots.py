"""Reference-chain edge cases for an already authenticated catalog snapshot."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"src"))
from eaief.relations import Relations


class DerivationRoots(unittest.TestCase):
    def setUp(self):
        self.keys=[("file","original"),("sql","first-copy"),("api","second-copy")]
        self.rows={}
        for i,key in enumerate(self.keys):
            value={"name":"amount","value":7,"unit":"hours"}
            if i:
                source,entity=self.keys[i-1]
                value["origin"]=dict(source=source,entity=entity,sha256=str(i-1))
            self.rows[key]=dict(status="fact",value=value,evidence={"sha256":str(i)})

    def resolve(self):
        return Relations._verified_root(self.rows,self.keys[-1])

    def test_chain_preserves_every_witness_and_one_root(self):
        self.assertEqual(self.resolve(),("0",set(self.keys),False))

    def test_changed_inner_definition_remains_a_conflict(self):
        self.rows[self.keys[1]]["value"]["unit"]="days"
        self.assertEqual(self.resolve(),("0",set(self.keys),True))

    def test_unavailable_middle_never_becomes_a_root(self):
        self.rows[self.keys[1]]={"status":"unavailable"}
        self.assertIsNone(self.resolve())

    def test_incorrect_digest_and_cyclic_origins_are_rejected(self):
        self.rows[self.keys[0]]["value"]["origin"]=dict(source="api",entity="second-copy",sha256="different")
        self.assertIsNone(self.resolve())
        self.rows[self.keys[0]]["value"]["origin"]["sha256"]="2"
        self.assertIsNone(self.resolve())

if __name__=="__main__":
    unittest.main()
