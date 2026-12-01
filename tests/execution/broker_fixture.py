"""Run separate source writer and witness connections alongside a live M09 validation instance."""
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import secrets
import sys
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from psycopg import sql
import rfc8785

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/"src"),str(ROOT/"tests/validation")]
from eaief.execution import Broker,ConditionalSource,pin
from validation_fixture import validation_fixture


@contextmanager
def execution_fixture(inputs,pg,out):
    sys.path.insert(0,str(inputs/"E1/labs/service/code"))
    from pg_local import isolated_pg
    os.environ["PATH"]=str(pg)+os.pathsep+os.environ["PATH"]
    out.mkdir(parents=True,exist_ok=True)
    with validation_fixture(inputs,pg,out/"M09") as val,isolated_pg(pg) as connect:
        keys={t:Ed25519PrivateKey.generate() for t in ("site_east","site_west")}
        tokens={(t,a):secrets.token_urlsafe(24) for t in keys for a in ("operator","other-actor")}
        passwords={r:secrets.token_urlsafe(22) for r in ("m11_submit","m11_observe")}
        with connect() as admin:
            admin.execute((ROOT/"src/eaief/execution/source.sql").read_text())
            for role,password in passwords.items():
                admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role),sql.Literal(password)))
                admin.execute(sql.SQL("GRANT USAGE ON SCHEMA eaief_exec TO {}").format(sql.Identifier(role)))
                admin.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA eaief_exec TO {}").format(sql.Identifier(role)))
            admin.execute("GRANT UPDATE(value,revision) ON eaief_exec.targets TO m11_submit")
            admin.execute("GRANT UPDATE(enabled) ON eaief_exec.actors TO m11_submit")
            admin.execute("GRANT INSERT ON eaief_exec.receipts TO m11_submit")
            admin.execute("ALTER ROLE m11_observe SET default_transaction_read_only=on")
            for (tenant,actor),tok in tokens.items():
                admin.execute("INSERT INTO eaief_exec.actors VALUES(%s,%s,%s,true)",(sha256(tok.encode()).hexdigest(),tenant,actor))
            plan=val["proposal"]["digest"]
            def register(target,tenant="site_east",value=0):
                admin.execute("INSERT INTO eaief_exec.targets VALUES(%s,%s,%s,1,1,1,'operator','approve-owner',%s,%s,true)",
                              (tenant,target,value,keys[tenant].public_key().public_bytes_raw(),plan))
            def request(target,intent=None,**changes):
                return dict(tenant="site_east",actor="operator",target=target,intent=intent or target,operation="set_quantity",
                       value=7,revision=1,epoch=1,fence=1,plan_sha256=plan,environment="SIM",purpose="bounded-test")|changes
            def validated(q):
                ref,_,_=val["register"](pin(q))
                return val["validator"].evaluate(ref)["reference"]
            def approve(q,ref,*,changes=None,tenant=None):
                now=int(time.time())
                body={"request_sha256":pin(q),"validator_sha256":pin(ref),"from":now-30,"until":now+600,"signer":"approve-owner"}
                body.update(changes or {})
                signature=keys[tenant or q["tenant"]].sign(rfc8785.dumps(body)).hex()
                return dict(body=body,signature=signature)
            def client(tenant="site_east",actor="operator"):
                src=ConditionalSource(lambda:connect("m11_submit",passwords["m11_submit"]),lambda:connect("m11_observe",passwords["m11_observe"]),tokens[tenant,actor])
                return Broker(out/"journal.sqlite",src,val["validator"].reopen)
            yield dict(admin=admin,connect=connect,witness=lambda:connect("m11_observe",passwords["m11_observe"]),
                    register=register,request=request,validated=validated,approve=approve,client=client,val=val,plan=plan,tokens=tokens)

