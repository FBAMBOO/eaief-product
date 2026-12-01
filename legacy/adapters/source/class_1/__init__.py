"""Read a parameterized customer measure from the explicitly delegated warehouse endpoint."""
from ..native_records import port,read_db,require
from math import isfinite


def project(root,event,row,policy):
    require(row["operation"]=="select" and row["endpoint"]==policy["endpoint"]=="warehouse-reader","read-only endpoint")
    require(row["grain"]=="customer" and type(row["remaining_ms"]) is int and row["remaining_ms"]>0,"grain or deadline")
    require(row["customer"]==event["source_key"],"unbound customer")
    with read_db(root,policy["warehouse"]) as db:
        shape=[r[1] for r in db.execute("PRAGMA table_info(customer_measure)")]
        require(shape==["tenant","principal","customer","revision","net","watermark"],"warehouse schema drift")
        records=db.execute("SELECT net,watermark FROM customer_measure WHERE tenant=? AND principal=? AND customer=? AND revision=?",
                           (event["delegated_tenant"],event["delegated_principal"],row["customer"],event["source_revision"])).fetchall()
    require(len(records)==1 and type(records[0][0]) in (int,float) and isfinite(records[0][0]) and
            type(records[0][1]) is int and type(row["watermark"]) is int and row["watermark"]>=0 and
            records[0][1]==row["watermark"],"unavailable measure, version or watermark")
    return dict(customer=row["customer"],net=records[0][0],watermark=records[0][1])


def open_source(catalog,native_root):
    return port(catalog,native_root,"S01",project)
