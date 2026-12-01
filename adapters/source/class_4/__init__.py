"""Read optional tenant-scoped ontology bindings for a declared source identity."""
from ..native_records import port,read_db,require


def project(root,event,row,policy):
    entity=event["source_key"]
    require(isinstance(entity,str) and entity.strip() and row["source_ref"]==entity,"unbound source instance")
    if policy["profile"]=="none":
        return dict(via="declared_source",entity=entity)
    require(policy["profile"] in ("partial","mature"),"unknown ontology profile")
    with read_db(root,policy["record_store"]) as db:
        actual=db.execute("SELECT type_id,link,action,function_id FROM graph_binding "
                          "WHERE tenant=? AND principal=? AND object_id=? AND revision=?",
                          (event["delegated_tenant"],event["delegated_principal"],entity,event["source_revision"])).fetchall()
    require(len(actual)==1 and all(isinstance(v,str) and v.strip() for v in actual[0]),"missing instance grant or ambiguous mapping")
    kind,link,action,function=actual[0]
    return dict(via="mapped",entity=entity,type=kind,link=link,action=action,function=function)


def open_source(catalog,native_root):
    return port(catalog,native_root,"S04",project)
