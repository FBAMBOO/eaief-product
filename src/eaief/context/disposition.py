"""Explicit, source-bound operations on trusted, locally provisioned product service instances."""
from hashlib import sha256
import json
from pathlib import Path

from ._package import pin


class NativeDispositions:
    """The application supplies the installed port. The task authority pins that port and the request."""

    def __init__(self, contexts, *, metadata_access=None, relation_service=None, report_service=None):
        self.contexts = contexts
        self._metadata = metadata_access
        self._relations = relation_service
        self._reports = report_service

    arguments_sha256 = staticmethod(pin)

    @staticmethod
    def target_sha256(operation, port):
        if operation == "metadata_page":
            return pin([operation, str(port.source.root.resolve()), port.source.class_id,
                        port.source.catalog.ref, port.by_version])
        if operation == "relation":
            database = next(path for _, name, path in port.db.execute("PRAGMA database_list") if name == "main")
            if not database:
                raise ValueError("A durable instance is required for the registered relation target")
            return pin([operation, port.namespace, str(Path(database).resolve())])
        if operation == "report_release":
            return pin([operation, str(port.ledger.resolve()), str(port.authority.resolve()),
                        str(port.checkout.resolve()), port.repo, port.base])
        raise ValueError("Unknown native operation")

    def _open(self, ref, operation, arguments, port):
        if port is None:
            raise PermissionError("No provisioned local target for this operation")
        grant, packet = self.contexts._open(ref)
        binding = grant.get("native_disposition")
        keys = {"operation", "arguments_sha256", "target_sha256", "source_root", "source_sha256"}
        if (not isinstance(binding, dict) or set(binding) != keys or binding["operation"] != operation
                or binding["arguments_sha256"] != pin(arguments) or not isinstance(binding["source_root"], str)
                or not binding["source_root"] or binding["target_sha256"] != self.target_sha256(operation, port)):
            raise PermissionError("Native task, arguments or target are outside the current grant")
        matches = [d for d in packet["documents"] if d["root"] == binding["source_root"] and d["kind"] == "definition"]
        status = dict(operation=operation, status="pending_verification", source=None)
        if not matches:
            return status, None, grant
        if len(matches) != 1 or sha256(matches[0]["text"].encode()).hexdigest() != binding["source_sha256"]:
            raise PermissionError("Native operation lacks its registered source revision")
        doc = matches[0]
        try:
            fact = json.loads(doc["text"])
        except ValueError:
            fact = None
        status["source"] = dict(reference=doc["source_ref"], evidence=doc["evidence_ref"],
                                snapshot=doc["source_snapshot"], content_sha256=binding["source_sha256"])
        return status, fact if isinstance(fact, dict) else None, grant

    def metadata_page(self, ref, token, versions):
        """Read the first page using the approved source handshake and an offered client version."""
        args = dict(versions=versions)
        access = self._metadata
        outcome, fact, grant = self._open(ref, "metadata_page", args, access)
        if not fact:
            return outcome
        if not isinstance(versions,list) or not all(isinstance(v,str) and v for v in versions) or len(set(versions))!=len(versions):
            raise ValueError("Supply distinct client protocol versions")
        with access.source.catalog.registry._session() as (_, identity):
            if tuple(identity[:2]) != (ref["tenant"], grant["actor"]):
                raise PermissionError("Metadata source subject differs")
        version = fact.get("version")
        if not isinstance(version,str) or fact.get("mode") != "metadata_only" or not isinstance(fact.get("scope"),str):
            return outcome
        live = access.live(token,version)
        if (live[0],live[1],live[3]) != (ref["tenant"],fact["scope"],version):
            raise PermissionError("Metadata handshake and approved native source differ")
        if version not in versions:
            return dict(outcome, reason="VERSION_UNSUPPORTED", registered_version=version)
        page = access.page(token,version,None)
        self._open(ref,"metadata_page",args,access)
        return dict(outcome, status="metadata_page", version=version, refs=page["refs"], cursor=page["cursor"])

    def relation(self, ref, query):
        """Read current catalog witnesses and return the native resolution at the requested grain and instants."""
        relations = self._relations
        outcome, fact, grant = self._open(ref,"relation",query,relations)
        if not fact:
            return outcome
        if set(query)!={"use","name","unit","grain","domain","as_of","known_at"}:
            raise ValueError("Incomplete native relation query")
        if relations._identity() != (ref["tenant"],grant["actor"]):
            raise PermissionError("Relation source subject differs")
        if not all(isinstance(row,dict) and isinstance(row.get("evidence_digest"),str) for row in fact.values()):
            return outcome
        expected = {(source,row["evidence_digest"]) for source,row in fact.items()}
        result = relations.evaluate(**query)
        actual = {(w["source"],w["sha256"]) for w in result["witnesses"]}
        self._open(ref,"relation",query,relations)
        if not expected or actual!=expected or result["status"] not in ("candidate","conflict"):
            return outcome
        return dict(outcome,status=result["status"],native=result)

    def report_release(self, ref, plan_ref, request, ci_signature, release_signature):
        """Request an isolated signed release and read back the artifact from the native target."""
        args = dict(plan_ref=plan_ref,request=request)
        reports = self._reports
        def reopen():
            return self._open(ref,"report_release",args,reports)
        outcome, fact, grant = reopen()
        if not fact:
            return outcome
        if (not isinstance(request,dict) or not isinstance(plan_ref,dict) or request.get("verb")!="deploy"
                or request.get("tenant")!=ref["tenant"] or plan_ref.get("tenant")!=ref["tenant"]):
            raise PermissionError("Release target outside this native task")
        with reports.planner.contexts.catalog.registry._session() as (_, identity):
            if tuple(identity[:2])!=(ref["tenant"],grant["actor"]):
                raise PermissionError("Release subject differs from the authorized context")
        current_plan=reports.planner.reopen(plan_ref)
        if not isinstance(fact.get("build"),str) or not fact["build"]:
            return outcome
        if current_plan["digest"]!=request.get("plan_sha256") or request.get("build")!=fact["build"]:
            raise PermissionError("Approved source does not bind this plan and build")
        if fact.get("ci_status")!="pass" or fact.get("registered_signer_roles")!=["ci","release"]:
            return outcome
        supplied={"ci":ci_signature,"release":release_signature}
        if not all(isinstance(s,(bytes,type(None))) for s in supplied.values()):
            raise ValueError("Expected native detached signature bytes")
        present={role for role,s in supplied.items() if s}
        declared=fact.get("roles_with_current_signatures")
        if not isinstance(declared,list) or not all(isinstance(role,str) for role in declared) or set(declared)!=present:
            return outcome
        check=reports.release_readiness(plan_ref,request,ci_signature,release_signature)
        if present!={"ci","release"}:
            reopen()
            return dict(outcome,status="held",missing=check["missing"],readiness=check)
        image=reports.change(plan_ref,request,ci_signature,release_signature,revalidate=reopen)
        try:
            reopen()
            content=reports.readback(plan_ref,request["team"],request["watermark"],expected_image=image)
            reopen()
        except (ValueError,PermissionError):
            return dict(operation="report_release",status="release_readback_unverified")
        return dict(outcome,status="released",image=image,readback_sha256=sha256(content).hexdigest(),readiness=check)
