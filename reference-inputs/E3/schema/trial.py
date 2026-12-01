"""Bind the report compiler to the publisher's unchanged 2016 schemas and a closed extension profile."""
import argparse
import hashlib
import json
import sys
from copy import deepcopy
from pathlib import Path
from lxml import etree as E

NS="http://schemas.microsoft.com/sqlserver/reporting/2016/01/reportdefinition"
FONT=NS+"/defaultfontfamily"
PREFIX="Microsoft.ReportingServices.ReportProcessing.ReportPublishing."
RESOURCE_LOCK={"ReportDefinition.xsd":"9025c2dff79b567ff88574232983dab6d54df52718ba87cccaa9a634c3c5e48c",
               "DefaultFontFamily.xsd":"52054a0f64bb8a0189aded7690a9360d87fafff733898bc5699af8155729aae3"}
def sha(raw): return hashlib.sha256(raw).hexdigest()

def admitted(doc,base,font):
    if not base.validate(doc): return False
    fonts=0
    for node in doc.iter():
        if not isinstance(node.tag,str): continue
        tag=E.QName(node)
        if any(E.QName(k).namespace is not None for k in node.attrib): return False
        if "MustUnderstand" in node.attrib:
            tokens=node.attrib["MustUnderstand"].split()
            if node is not doc or any(node.nsmap.get(p)!=FONT for p in tokens):return False
        if tag.namespace==NS: continue
        if node.getparent() is not doc or node.tag!="{"+FONT+"}DefaultFontFamily" or not font.validate(node): return False
        fonts+=1
    return fonts<=1

def main(cache,e2,published,out):
    parser=E.XMLParser(no_network=True,resolve_entities=False)
    schemas={}
    inputs={}
    for key,name in (("core","ReportDefinition.xsd"),("font","DefaultFontFamily.xsd")):
        data=(cache/(PREFIX+name)).read_bytes()
        if sha(data)!=RESOURCE_LOCK[name]:raise ValueError("Resource digest differs from the pinned publisher package: "+name)
        inputs[PREFIX+name]=sha(data)
        schemas[key]=E.XMLSchema(E.fromstring(data,parser))
    pub=published.read_bytes()
    assert sha(pub)==json.loads((e2/"build/asset-lock.json").read_bytes())["sha256"]["xsd"]
    try:E.XMLSchema(E.fromstring(pub,parser))
    except E.XMLSchemaParseError as err: published_status=str(err)
    else: raise ValueError("Appendix version changed")
    checks=[]
    def check(name,doc,expected):
        actual=admitted(doc,schemas["core"],schemas["font"])
        checks.append(dict(name=name,xsd_only=schemas["core"].validate(doc),expected=expected,actual=actual,xml_sha256=sha(E.tostring(doc))))
    for path in [e2/"build/evidence/synthetic.rdl",*sorted((e2/"reporting/bridge/results").glob("*.rdl"))]:
        doc=E.fromstring(path.read_bytes(),parser)
        check(path.name,doc,True)
    def extension(tag,where=None,repeat=False,nested=False):
        d=deepcopy(doc)
        parent=d if where is None else d.find(".//{"+NS+"}"+where)
        el=E.SubElement(parent,tag);el.text="Arial"
        if repeat:parent.append(deepcopy(el))
        if nested:E.SubElement(el,"{"+FONT+"}Style")
        return d
    fonttag="{"+FONT+"}DefaultFontFamily"
    check("known_font",extension(fonttag),True)
    check("wrong_scope",extension(fonttag,"Body"),False)
    check("bad_font_body",extension(fonttag,nested=True),False)
    check("duplicate_font",extension(fonttag,repeat=True),False)
    check("unknown_extension",extension("{urn:unqualified}Setting"),False)
    check("authoring_metadata_outside_profile",extension("{"+NS+"/authoringmetadata}AuthoringMetadata"),False)
    invalid=deepcopy(doc);invalid.set("MustUnderstand","noSuchPrefix")
    check("unknown_required_namespace",invalid,False)
    invalid=deepcopy(doc);invalid.find(".//{"+NS+"}DataType").text="Impossible"
    check("bad_core_type",invalid,False)
    out.write_text(json.dumps(dict(package_sha256="364524d2d9959c9ee0a726aa27e70cc25a8cd083fdcd497fdce96ad14e5ebc0c",resources=inputs,
       publisher_appendix_sha256=sha(pub),unmodified_appendix_error=published_status,checks=checks,engine=E.LXML_VERSION,libxml=E.LIBXML_VERSION,python=sys.version),indent=2),"utf8")
    assert all(r["expected"]==r["actual"] for r in checks)
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for n in ("cache","e2","published","out"):p.add_argument(n,type=Path)
    main(**vars(p.parse_args()))

