"""Synthetic view fixtures for X-SCOPE-W11-U01...U09, backed by the signed P01 command authority."""
from contextlib import closing
from html import escape
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import parse_qs


# Each row names the actual signed command, the PRD actor, and the independent projection for the view.
VIEWS = {
    "U01":("Task Workspace", "create_task", "requester", {"Original hint":"Comparison of monthly synthesis samples", "Stage":"G0", "Incomplete":"Clarification of scope"}),
    "U02":("Source Registry", "register_source", "source_admin", {"Document Reference":"ref:sim-reader", "Source":"19", "Delete Status":"Not deleted"}),
    "U03":("Information Explorer", "propose_relation", "steward", {"Evidentiary references":"ev:sim-31", "revision number":"2", "Known Time":"2026-11-25T00:00:00Z"}),
    "U04":("Context Inspector", "project_context", "requester", {"Visible Atoms":"Public summary", "Budget":"80", "Modelage":"Non-observable"}),
    "U05":("Plan & Review", "propose_plan", "analyst", {"Proposal":"Draft synthesizing query", "Inspection":"To be validated", "Execution status":"Not implemented"}),
    "U06":("Approval Inbox", "decide_approval", "approver", {"Binding digest":"sha256:"+"0"*64, "Scope":"SIM", "Risk.":"Local Plugins"}),
    "U07":("Execution & Recovery", "reconcile_execution", "operator", {"Effects":"unknown_effect", "Follow-up":"Audit", "Last reply":"Unknown"}),
    "U08":("Knowledge Governance", "verify_knowledge", "verifier", {"revision number":"2", "Publishing Status":"Not published", "Rationale":"Pending verification"}),
    "U09":("Evaluation / Ops", "start_benchmark", "evaluator", {"Example measured":"1", "Other results":"Not measured", "Costs":"Unknown"}),
}
OPERATIONS = {
    "U01":{"create_task":"requester","clarify_task":"requester","propose_requirements":"requester","cancel_task":"requester","resume_task":"requester"},
    "U02":{"register_source":"source_admin","refresh_source":"source_admin","revoke_source":"source_admin"},
    "U03":{"register_type":"schema_steward","propose_information":"steward","propose_relation":"steward","resolve_conflict":"steward"},
    "U04":{"project_context":"requester"},
    "U05":{"propose_plan":"analyst","validate_plan":"validator","request_approval":"requester"},
    "U06":{"decide_approval":"approver","revoke_approval":"approver"},
    "U07":{"reconcile_execution":"operator","request_compensation":"operator","cancel_task":"operator"},
    "U08":{"propose_knowledge":"author","verify_knowledge":"verifier","accept_knowledge":"business_approver","publish_knowledge":"publisher","revoke_knowledge":"publisher"},
    "U09":{"start_benchmark":"evaluator"},
}


class ViewFixture:
    def __init__(self, inputs):
        sys.path.insert(0, str(inputs / "F11/f1/p01"))
        import test_p01 as signed
        self.signed = signed
        self.fixture = signed.ContractTests()
        self.fixture.setUp()
        self.unavailable = set()
        self.partial = set()
        self.revoked = set()
        self.generation = {(tenant,n):1 for n in VIEWS for tenant in ("sim","second")}
        self.records = {(tenant,n): {"tenant":tenant, "id":n+"-1" if tenant=="sim" else n+"-other",
                                    "private":"SIM-MUST-NEVER-APPEAR", **fields}
                        for n, (_, _, _, fields) in VIEWS.items() for tenant in ("sim","second")}

    def __call__(self, env, start):
        parts = env["PATH_INFO"].strip("/").split("/")
        def reply(status, value):
            phrases = {200:"OK", 202:"Accepted", 400:"Bad Request",403:"Forbidden", 404:"Not Found", 409:"Conflict", 422:"Invalid", 503:"Unavailable"}
            start(str(status)+" "+phrases.get(status, "Response"), [("Content-Type","application/json; charset=utf-8"),("Cache-Control","no-store")])
            return [json.dumps(value,ensure_ascii=False).encode()]

        if len(parts)!=2 or parts[1] not in VIEWS:
            return reply(404, {"state":"error"})
        group, node = parts
        name, command, role, fields = VIEWS[node]
        if group == "view":
            html = (Path(__file__).with_name("view.html")).read_text(encoding="utf8")
            start("200 OK", [("Content-Type","text/html; charset=utf-8"),("Cache-Control","no-store")])
            options = "".join(f'<option value="{action}">{action}</option>' for action in OPERATIONS[node])
            return [html.replace("$NAME",escape(name)).replace("$NODE",node).replace("$ACTION",command).replace("$OPTIONS",options).encode()]
        if group != "api":
            return reply(404, {"state":"error"})
        # Authorization is evaluated before lookup, search, pagination or export.
        token = env.get("HTTP_AUTHORIZATION","").removeprefix("Bearer ")
        tenant, _, actor = token.partition(":")
        if token not in self.fixture.app.identities or actor not in OPERATIONS[node].values() or node in self.revoked:
            return reply(403, {"state":"denied"})
        if node in self.unavailable:
            return reply(503, {"state":"error"})
        if env["REQUEST_METHOD"] == "GET":
            query = parse_qs(env["QUERY_STRING"])
            item = self.records[(tenant,node)]
            projection = {k:item[k] for k in ("id", *fields) if k in item}
            display = [projection] if query.get("q",[""])[0] in json.dumps(projection,ensure_ascii=False) else []
            if query.get("cursor",[""])[0] == node+"-end":
                display = []
            if display and node in self.partial:
                display = [{k:v for k,v in projection.items() if k != list(fields)[-1]}]
            state = "empty" if not display else "partial" if node in self.partial else "ready"
            return reply(200, dict(state=state, items=display, version=self.generation[tenant,node],
                                   next_cursor=node+"-end" if display else None))
        if env["REQUEST_METHOD"] != "POST":
            return reply(404, {"state":"error"})
        def unique(pairs):
            result=dict(pairs)
            if len(result)!=len(pairs):
                raise ValueError("duplicate member")
            return result
        try:
            size=int(env.get("CONTENT_LENGTH") or 0)
            if not 1<=size<=65536:
                raise ValueError("frame size")
            request=json.loads(env["wsgi.input"].read(size).decode("utf-8"),object_pairs_hook=unique)
        except (ValueError,UnicodeError,RecursionError):
            return reply(400, {"state":"error"})
        if (not isinstance(request,dict) or set(request)!={"operation","version","key"} or
                type(request["version"]) is not int or not 1<=request["version"]<2**53 or
                not isinstance(request["key"],str) or not 1<=len(request["key"].strip())<=256 or
                not isinstance(request["operation"],str) or request["operation"] not in OPERATIONS[node]):
            return reply(422, {"state":"error"})
        command = request["operation"]
        if actor != OPERATIONS[node][command]:
            return reply(403, {"state":"denied"})
        if request["version"] != self.generation[tenant,node]:
            return reply(409, {"state":"stale"})
        # The trusted fixture owns the input, identity, revision and target; every port invokes the same signed authority.
        status, body = self.fixture.call(command, role=actor, tenant=tenant, key=request["key"])
        if status == 202:
            self.generation[tenant,node] += 1
        return reply(status, {"state":"accepted" if status==202 else "denied", "operation":body})


if __name__ == "__main__":
    import argparse
    import http.client
    parser = argparse.ArgumentParser(description="In-process experiment CLI using the same HTTP boundary as the browser.")
    parser.add_argument("port",type=int)
    parser.add_argument("node",choices=VIEWS)
    parser.add_argument("role")
    parser.add_argument("--command-key")
    parser.add_argument("--revision",type=int)
    parser.add_argument("--operation")
    args = parser.parse_args()
    headers = {"Authorization":"Bearer sim:"+args.role}
    with closing(http.client.HTTPConnection("127.0.0.1",args.port,timeout=5)) as conn:
        command = dict(operation=args.operation or VIEWS[args.node][1],key=args.command_key,version=args.revision)
        conn.request("POST" if args.command_key else "GET","/api/"+args.node,
                     json.dumps(command).encode() if args.command_key else None,headers)
        resp = conn.getresponse()
        print(json.dumps([resp.status,json.load(resp)]))
