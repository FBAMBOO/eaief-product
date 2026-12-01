"""Parse original RDL and check the selected dataset against an independent shared source."""
from hashlib import sha256
from xml.etree import ElementTree as ET
from ..native_records import port,read_db,require,resource,Unavailable


def project(root,event,row,policy):
    p=resource(root,row["rdl_path"])
    require(p.stat().st_size<=262144,"RDL exceeds declared parser budget")
    raw=p.read_bytes()
    require(sha256(raw).hexdigest()==row["rdl_sha256"] and b"<!DOCTYPE" not in raw.upper(),"RDL revision changed")
    try: tree=ET.fromstring(raw)
    except ET.ParseError as exc:raise Unavailable("invalid RDL") from exc
    datasets=[d for d in tree.findall(".//{*}DataSet") if d.get("Name")==row["dataset"]]
    require(len(datasets)==1,"unknown or ambiguous dataset")
    ds=datasets[0]
    queries=ds.findall("./{*}Query")
    require(len(queries)==1,"ambiguous query")
    selectors=queries[0].findall("./{*}DataSourceName")
    commands=queries[0].findall("./{*}CommandText")
    require(len(selectors)==1 and len(commands)==1 and selectors[0].text,"ambiguous source or command")
    sources=[s for s in tree.findall(".//{*}DataSource") if s.get("Name")==selectors[0].text]
    require(len(sources)==1,"unknown or ambiguous shared source")
    refs=[r.text for r in sources[0].findall("./{*}DataSourceReference")]
    require(len(refs)==1 and refs[0],"unknown or ambiguous shared reference")
    query=commands[0].text
    require(isinstance(query,str) and query and not query.lstrip().startswith("="),"dynamic query")
    with read_db(root,policy["record_store"]) as db:
        allowed=db.execute("SELECT definition FROM report_source WHERE tenant=? AND principal=? AND source_id=? AND revision=?",
                           (event["delegated_tenant"],event["delegated_principal"],refs[0],event["source_revision"])).fetchall()
    require(allowed==[(query,)],"shared source authorization or definition changed")
    return dict(dataset=row["dataset"],source=refs[0],revision=event["source_revision"],
                parameters=[p.get("Name") for p in tree.findall(".//{*}ReportParameter")],rdl_sha256=row["rdl_sha256"])


def open_source(catalog,native_root):
    return port(catalog,native_root,"S03",project)
