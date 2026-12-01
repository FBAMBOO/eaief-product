"""Resolve a governed registry asset with an original owner and version-qualified parent list."""
from ..native_records import port,require


def project(root,event,row,policy):
    asset,rev=event["source_key"],event["source_revision"]
    require(isinstance(policy["scopes"],list) and all(isinstance(s,str) for s in policy["scopes"]) and
            "assets:read" in policy["scopes"] and row["asset_id"]==asset and type(row["published_revision"]) is int
            and row["published_revision"]==rev and type(policy["min_revision"]) is int and rev>=policy["min_revision"],"catalog scope or lag")
    require(isinstance(row["owner"],str) and row["owner"].strip() and isinstance(row["parents"],list) and
            all(isinstance(p,str) and p.strip() for p in row["parents"]),"asset owner or lineage")
    locator=f"catalog://{asset}@{rev}"
    require(row["locator"]==locator,"asset revision locator")
    return dict(asset_id=asset,revision=rev,owner=row["owner"],lineage=row["parents"],locator=locator)


def open_source(catalog,native_root):
    return port(catalog,native_root,"S02",project)
