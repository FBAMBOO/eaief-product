"""Isolated W09 correction candidate. Resolve each admitted command against its native immutable ActionIntent."""
from contextlib import nullcontext
from copy import copy
from hmac import compare_digest
import json

import rfc8785

from eaief.execution import ConditionalSource, pin, typed


SCHEMA = """
CREATE TABLE eaief_exec.adopted_intents (
    tenant text NOT NULL,
    target_id text NOT NULL,
    digest text NOT NULL,
    canonical_body bytea NOT NULL,
    registered_by name NOT NULL DEFAULT current_user,
    PRIMARY KEY(tenant,target_id,digest),
    CHECK (digest=encode(sha256(canonical_body),'hex')),
    FOREIGN KEY(tenant,target_id) REFERENCES eaief_exec.targets(tenant,id)
);
CREATE FUNCTION eaief_exec.retain_adopted_intent() RETURNS trigger LANGUAGE plpgsql AS $body$
BEGIN RAISE EXCEPTION 'Admitted source plans are immutable'; END
$body$;
CREATE TRIGGER adopted_immutable BEFORE UPDATE OR DELETE ON eaief_exec.adopted_intents
FOR EACH ROW EXECUTE FUNCTION eaief_exec.retain_adopted_intent();
GRANT SELECT ON eaief_exec.adopted_intents TO m11_submit,m11_observe;
"""


def adopt(admin, registry, tenant, target, plan):
    """Use the source policy administrator's connection. Retiring a plan changes only its target pointer."""
    registry._check("ActionIntent",plan)
    scope=plan["scope"]
    effect=plan["expected_effect"]
    operation=effect.get("operation")
    if not (plan["environment"]==scope["environment"]=="SIM" and scope["purpose"]=="bounded-test"
        and target in scope["resource_ids"] and operation in ("set_quantity","compensate")
        and plan["target_ref"]==dict(tenant=tenant,kind="source",id=target,revision=effect.get("before_revision"))
        and plan["capability_ref"]==dict(tenant=tenant,kind="capability",id="SIM/"+operation,revision=1)
        and type(effect.get("before_revision")) is int and effect["before_revision"]>0
        and plan["expected_target_version"]==str(effect["before_revision"])
        and type(effect.get("after_revision")) is int and effect["after_revision"]==effect["before_revision"]+1
        and set(plan["parameters"])=={"quantity"} and type(plan["parameters"]["quantity"]) is int
        and type(effect.get("after_value")) is int and effect["after_value"]==plan["parameters"]["quantity"]
        and effect.get("target")==target and isinstance(effect.get("actor"),str) and effect["actor"]
        and all(type(effect.get(k)) is int and effect[k]>0 for k in ("epoch","fence"))
        and (operation=="set_quantity" and "compensates" not in effect
             or operation=="compensate" and isinstance(effect.get("compensates"),str) and effect["compensates"])):
        raise ValueError("ActionIntent is not a complete contract for this native conditional operation")
    digest=pin(plan)
    with admin.transaction():
        # Lock the same target as submit. Every policy revision preserves the previous immutable body.
        row=admin.execute("SELECT 1 FROM eaief_exec.targets WHERE tenant=%s AND id=%s FOR UPDATE",(tenant,target)).fetchone()
        if not row:raise ValueError("Unknown source target")
        admin.execute("""INSERT INTO eaief_exec.adopted_intents(tenant,target_id,digest,canonical_body)
            VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",(tenant,target,digest,rfc8785.dumps(plan)))
        admin.execute("UPDATE eaief_exec.targets SET plan_sha256=%s WHERE tenant=%s AND id=%s",(digest,tenant,target))
    return digest


def matches(plan,request):
    """The source's fixed fields describe exactly one approved native intent."""
    effect=plan["expected_effect"]
    return (plan["target_ref"]["tenant"]==request["tenant"] and plan["target_ref"]["id"]==request["target"]
            and plan["idempotency_key"]==request["intent"] and effect["operation"]==request["operation"]
            and effect["actor"]==request["actor"] and plan["environment"]==request["environment"]
            and plan["scope"]["purpose"]==request["purpose"] and effect["before_revision"]==request["revision"]
            and effect["epoch"]==request["epoch"] and effect["fence"]==request["fence"]
            and plan["parameters"]["quantity"]==request["value"] and effect.get("compensates")==request.get("compensates"))


class BoundConditionalSource(ConditionalSource):
    def submit(self,request,approval):
        typed(request)
        with self.connect() as db,db.transaction():
            tenant=request["tenant"]
            if self._identity(db,tenant,True)!=request["actor"]:
                raise PermissionError("Different source actor")
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",(tenant+"\x1f"+request["intent"],))
            row=db.execute("""SELECT t.plan_sha256,p.canonical_body FROM eaief_exec.targets t
                LEFT JOIN eaief_exec.adopted_intents p ON (p.tenant,p.target_id,p.digest)=(t.tenant,t.id,t.plan_sha256)
                WHERE t.tenant=%s AND t.id=%s FOR UPDATE OF t""",(tenant,request["target"])).fetchone()
            if not row or row[1] is None or not compare_digest(row[0],request["plan_sha256"]):
                return "denied"
            plan=json.loads(bytes(row[1]))
            if not compare_digest(pin(plan),row[0]) or not matches(plan,request):
                return "denied"
            # Run existing signature, withdrawal, version, receipt and mutation logic under the same locks.
            existing=copy(self)
            existing.connect=lambda:nullcontext(db)
            return ConditionalSource.submit(existing,request,approval)
