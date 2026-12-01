"""Provision individual 007 actors and run only an admitted single-content transition."""
from pathlib import Path
import sys
from zipfile import ZipFile
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import knowledge_trial as original
from scoped_retest import checkpoint

original.BASE = original.OUT/"knowledge-roles-007"
original.CANDIDATE = original.REV/"reference-product-007/EAIEF-REF.zip"
original.KEYS = original.KEYS.with_name("knowledge-cr004-reference-007")
original.AUTH = original.BASE/"authority.sqlite"
original.STATE = original.BASE/"knowledge.sqlite"
original.TENANT = "reference-knowledge-007"
original.ITEM = "north-202802-production-rate-007"


def operation(action, role=None):
    with ZipFile(original.CANDIDATE) as z:
        for name in ["src/eaief/knowledge/__init__.py","src/eaief/knowledge/invalidation/__init__.py","src/eaief/knowledge/authority.sql"]:
            assert original.ref(original.ROOT/name)["sha256"] == json.loads(z.read("inventory.json"))[name]
    if action == "setup":
        original.setup()
    elif action == "enroll":
        print(original.enroll(role))
    elif action == "step":
        node,permit = "TRIAL-I-KNOWLEDGE","ENTRY-I-KNOWLEDGE"
        before = checkpoint(node,original.BASE,permit)
        original.write(original.BASE/(role+"-start.json"),before)
        print(original.step(role))
        original.write(original.BASE/(role+"-finish.json"),checkpoint(node,original.BASE,permit))
    else:
        raise ValueError("Unknown individual action")


if __name__=="__main__":
    operation(*sys.argv[1:])
