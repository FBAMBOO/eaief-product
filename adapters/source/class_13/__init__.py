"""Read a local topic partition and checkpoint its authorized, contiguous message prefix."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from ..scoped import ScopedSource, Unavailable, resource


def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()


def project(root,item):
    with closing(sqlite3.connect(resource(root,"stream.sqlite").as_uri()+"?mode=ro",uri=True)) as db:
        row=db.execute("SELECT body FROM partition_revision WHERE tenant=? AND source_key=? AND revision=?",
                       (item["delegated_tenant"],item["source_key"],item["source_revision"])).fetchone()
    if not row or not isinstance(row[0],bytes) or sha256(row[0]).hexdigest()!=item.get("native_sha256"):
        raise Unavailable("Missing stream revision")
    try:
        batch=json.loads(row[0])
    except (UnicodeError,ValueError) as exc:
        raise Unavailable("Invalid partition data") from exc
    policy=item.get("source_policy")
    if not isinstance(batch,dict) or not isinstance(policy,dict):
        raise Unavailable("Missing partition contract")
    partition=batch.get("partition")
    permitted=policy.get("partitions")
    topic=batch.get("topic")
    if (not isinstance(topic,str) or not topic or topic!=policy.get("topic") or type(partition) is not int or
            partition<0 or not isinstance(permitted,list) or not all(type(p) is int for p in permitted) or
            partition not in permitted or type(policy.get("max_batch")) is not int or
            not 1<=policy["max_batch"]<=1024 or not isinstance(batch.get("messages"),list)):
        raise Unavailable("Unknown topic, partition or backpressure bound")
    offsets={}
    ids={}
    for event in batch["messages"]:
        if (not isinstance(event,dict) or set(event)!={"offset","id","key","value","delete"} or
                type(event["offset"]) is not int or not 0<=event["offset"]<2**63 or
                not isinstance(event["id"],str) or not event["id"] or not isinstance(event["key"],str) or
                not event["key"] or type(event["delete"]) is not bool or
                (event["delete"] and event["value"] is not None)):
            raise Unavailable("Invalid stream event")
        identity={k:event[k] for k in ("key","value","delete")}
        if (event["offset"] in offsets and encode(offsets[event["offset"]])!=encode(event) or
                event["id"] in ids and ids[event["id"]]!=encode(identity)):
            raise Unavailable("Conflicting offset or message identity")
        offsets[event["offset"]]=event
        ids[event["id"]]=encode(identity)
    return {"topic":topic,"partition":partition,"max_batch":policy["max_batch"],
            "messages":[offsets[k] for k in sorted(offsets)]}


class EventStream(ScopedSource):
    def __init__(self,catalog,native_root):
        super().__init__(catalog,native_root,"S13",project)

    def consume(self,source_key):
        if self.closed:
            raise Unavailable("Source port is closed")
        before=self._authority()
        path,tenant,actor,grant=before[:4]
        record=self.call("fetch",source_key)
        subscription=(tenant,actor,grant["epoch"],record["topic"],record["partition"])
        # The source ledger transaction serializes the native grant, source offset and checkpoint.
        with closing(sqlite3.connect(path,timeout=8)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if self._authority()!=before or self.call("fetch",source_key)!=record:
                raise Unavailable("Source changed before consumption")
            db.execute("CREATE TABLE IF NOT EXISTS consumer(tenant,actor,epoch INTEGER,source_key,topic,partition INTEGER,"
                       "state BLOB,PRIMARY KEY(tenant,actor,epoch,source_key,topic,partition))")
            predicate="tenant=? AND actor=? AND epoch=? AND topic=? AND partition=?"
            existing=db.execute("SELECT source_key,state FROM consumer WHERE "+predicate,subscription).fetchall()
            if len(existing)>1:
                raise Unavailable("Historical subscription has ambiguous checkpoints; source reconciliation required")
            anchor=existing[0][0] if existing else source_key
            key=(*subscription[:3],anchor,*subscription[3:])
            state=(json.loads(existing[0][1]) if existing else {"checkpoint":-1,"objects":{},"identities":{},"offsets":{}})
            applied=0
            for event in record["messages"]:
                offset=event["offset"]
                pin=sha256(encode(event)).hexdigest()
                if offset<=state["checkpoint"]:
                    if state["offsets"].get(str(offset))!=pin:
                        raise Unavailable("Acknowledged offset changed")
                    continue
                if offset!=state["checkpoint"]+1 or applied==record["max_batch"]:
                    break
                mid=event["id"]
                ident=sha256(encode([event["key"],event["value"],event["delete"]])).hexdigest()
                if mid in state["identities"] and state["identities"][mid]!=ident:
                    raise Unavailable("Acknowledged message identity changed")
                if mid not in state["identities"]:
                    state["identities"][mid]=ident
                    if event["delete"]:
                        state["objects"].pop(event["key"],None)
                    else:
                        state["objects"][event["key"]]=event["value"]
                state["offsets"][str(offset)]=pin
                state["checkpoint"]=offset
                applied+=1
            db.execute("INSERT INTO consumer VALUES(?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET state=excluded.state",
                       (*key,encode(state)))
            if self._authority()!=before or self.call("fetch",source_key)!=record:
                raise Unavailable("Delegation changed before acknowledgment")
        return {"topic":key[-2],"partition":key[-1],"committed_ack":state["checkpoint"],
                "applied":applied,"objects":state["objects"],"consumed_ids":sorted(state["identities"])}
