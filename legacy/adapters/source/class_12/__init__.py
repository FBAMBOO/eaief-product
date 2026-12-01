"""Read one authorized trace revision from a local telemetry store."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from ..scoped import ScopedSource, Unavailable, resource


def project(root, item):
    policy = item.get("source_policy", {})
    if not isinstance(policy,dict) or not isinstance(policy.get("sensitivities"),list):
        raise Unavailable("Telemetry scope unavailable")
    with closing(sqlite3.connect(resource(root,"telemetry.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        row = db.execute("SELECT body FROM trace_revision WHERE tenant=? AND source_key=? AND revision=?",
                         (item["delegated_tenant"],item["source_key"],item["source_revision"])).fetchone()
    if not row or not isinstance(row[0],bytes) or sha256(row[0]).hexdigest() != item.get("native_sha256"):
        raise Unavailable("Telemetry source revision unavailable")
    try:
        data = json.loads(row[0])
    except (UnicodeError,ValueError) as exc:
        raise Unavailable("Invalid telemetry data") from exc
    if (not isinstance(data,dict) or data.get("sensitivity")!="fixture-visible" or
            data["sensitivity"] not in policy["sensitivities"] or not isinstance(data.get("trace"),str) or
            not data["trace"] or type(data.get("offset")) is not int or data["offset"]<0 or
            type(data.get("sampled")) is not bool or not isinstance(data.get("events"),list)):
        raise Unavailable("Telemetry observation incomplete or outside scope")
    observed = {}
    for event in data["events"]:
        if (not isinstance(event,dict) or not isinstance(event.get("id"),str) or not event["id"] or
                type(event.get("event_time")) is not int or
                event.get("kind","log") not in ("log","metric","trace")):
            raise Unavailable("Unverifiable telemetry event")
        value = (event["event_time"],event.get("kind","log"))
        if event["id"] in observed and observed[event["id"]]!=value:
            raise Unavailable("Conflicting event identity")
        observed[event["id"]]=value
    ordered=sorted(observed,key=lambda ident:(observed[ident][0],ident))
    return {"trace":data["trace"],"events":ordered,"times":[observed[k][0] for k in ordered],
            "kinds":[observed[k][1] for k in ordered],"watermark":data["offset"],"sampled":data["sampled"],
            "sensitivity":data["sensitivity"],"coverage":"incomplete" if not ordered or data["sampled"] else "observed",
            "business_effect":"unknown"}


def open_source(catalog, native_root):
    return ScopedSource(catalog,native_root,"S12",project)
