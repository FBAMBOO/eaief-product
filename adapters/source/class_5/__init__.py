"""Compile the approved tenant-grain net measure under the delegated native warehouse scope."""
from ..native_records import port,read_db,require
from math import isfinite


def project(root,event,row,policy):
    measure=event["source_key"]
    require(row["metric_id"]==measure==policy["metric_id"] and row["dialect"]=="sqlite" and
            row["aggregation"]=="sum" and row["measure"]=="net" and row["grain"]=="tenant" and row["filter"]=="tenant","unsupported definition")
    with read_db(root,policy["record_store"]) as db:
        names=db.execute("SELECT object_id FROM metric_title WHERE tenant=? AND principal=? AND title=?",
                         (event["delegated_tenant"],event["delegated_principal"],row["title"])).fetchall()
    require(names==[(measure,)],"ambiguous display name")
    with read_db(root,policy["warehouse"]) as db:
        n,valid,total=db.execute("SELECT count(*),count(CASE WHEN typeof(net) IN ('integer','real') THEN 1 END),"
                                 "sum(CASE WHEN typeof(net) IN ('integer','real') THEN net END) FROM semantic_sales "
                                 "WHERE tenant=? AND principal=? AND metric_revision=?",
                                 (event["delegated_tenant"],event["delegated_principal"],event["source_revision"])).fetchone()
    require(n and n==valid and total is not None and isfinite(total),"missing or nonnumeric scoped measure inputs")
    return dict(metric=measure,grain="tenant",value=total,version=event["source_revision"])


def open_source(catalog,native_root):
    return port(catalog,native_root,"S05",project)
