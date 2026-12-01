"""Compile the finite synthetic ReportSpec/1 data and layout profile to Microsoft RDL 2016."""
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

NS="http://schemas.microsoft.com/sqlserver/reporting/2016/01/reportdefinition"
TYPES={"Team":"String","Item":"String","Units":"Integer"}


def elt(parent,name,value=None,**attr):
    node=ET.SubElement(parent,name,attr)
    if value is not None:node.text=value
    return node


def textbox(parent,name,expr,big=False):
    node=elt(parent,"Textbox",Name=name)
    run=elt(elt(elt(elt(node,"Paragraphs"),"Paragraph"),"TextRuns"),"TextRun")
    elt(run,"Value",expr)
    if big:
        style=elt(run,"Style");elt(style,"FontSize","16pt");elt(style,"FontWeight","Bold")
    return node


def dimensions(node,top,left,height,width):
    for tag,value in [("Top",top),("Left",left),("Height",height),("Width",width)]:
        elt(node,tag,value)


def compile_spec(spec):
    if set(spec)!={"schema","dataset","filter","detail","order","measures"} or spec["schema"]!=1:
        raise ValueError("unknown profile")
    ds=spec["dataset"];f=spec["filter"];d=spec["detail"];o=spec["order"];m=spec["measures"]
    if ds!="TeamRows" or set(f)!={"field","operator","parameter"} or f["field"] not in ("Team","Item") or f["operator"]!="eq" or f["parameter"]!="Team":
        raise ValueError("dataset or filter")
    if len(d)!=2 or d[0] not in ("Item","Team") or d[1]!="Units":
        raise ValueError("detail fields")
    if set(o)!={"field","direction"} or o["field"] not in d or o["direction"] not in ("Ascending","Descending"):
        raise ValueError("ordering")
    if m!=[{"operation":"count_rows"},{"operation":"sum","field":"Units"}]:
        raise ValueError("measure signature")
    root=ET.Element("Report",{"xmlns":NS})
    source=elt(elt(root,"DataSources"),"DataSource",Name="LocalObject")
    cp=elt(source,"ConnectionProperties")
    elt(cp,"DataProvider","System.Data.DataSet");elt(cp,"ConnectString","/* local object */")
    dataset=elt(elt(root,"DataSets"),"DataSet",Name=ds)
    query=elt(dataset,"Query");elt(query,"DataSourceName","LocalObject")
    elt(query,"CommandText","/* rows supplied by the caller */")
    fields=elt(dataset,"Fields")
    for name in TYPES:elt(elt(fields,"Field",Name=name),"DataField",name)
    filt=elt(elt(dataset,"Filters"),"Filter")
    elt(filt,"FilterExpression","=Fields!"+f["field"]+".Value");elt(filt,"Operator","Equal")
    elt(elt(filt,"FilterValues"),"FilterValue","=Parameters!"+f["parameter"]+".Value")
    param=elt(elt(root,"ReportParameters"),"ReportParameter",Name=f["parameter"])
    elt(param,"DataType",TYPES[f["field"]]);elt(param,"Prompt",f["field"])
    section=elt(elt(root,"ReportSections"),"ReportSection")
    body=elt(section,"Body");items=elt(body,"ReportItems")
    summary=f'="{f["field"]} " & Parameters!{f["parameter"]}.Value & " | Count " & CountRows("{ds}") & " | Total " & Sum(Fields!{m[1]["field"]}.Value,"{ds}")'
    dimensions(textbox(items,"Summary",summary,True),"0.1in","0.1in","0.4in","5.5in")
    table=elt(items,"Tablix",Name="Items");tb=elt(table,"TablixBody");cols=elt(tb,"TablixColumns")
    for width in ("2.2in","1.1in"):elt(elt(cols,"TablixColumn"),"Width",width)
    row=elt(elt(tb,"TablixRows"),"TablixRow");elt(row,"Height","0.32in");cells=elt(row,"TablixCells")
    for name in d:textbox(elt(elt(cells,"TablixCell"),"CellContents"),"Value"+name,"=Fields!"+name+".Value")
    column_members=elt(elt(table,"TablixColumnHierarchy"),"TablixMembers")
    for _ in d:elt(column_members,"TablixMember")
    member=elt(elt(elt(table,"TablixRowHierarchy"),"TablixMembers"),"TablixMember")
    elt(member,"Group",Name="Detail");sort=elt(elt(member,"SortExpressions"),"SortExpression")
    elt(sort,"Value","=Fields!"+o["field"]+".Value");elt(sort,"Direction",o["direction"])
    elt(table,"DataSetName",ds);dimensions(table,"0.6in","0.1in","0.32in","3.3in")
    elt(body,"Height","2in");elt(section,"Width","5.7in");page=elt(section,"Page")
    for tag,value in [("PageHeight","3.2in"),("PageWidth","6.3in"),("LeftMargin","0.2in"),
                      ("RightMargin","0.2in"),("TopMargin","0.2in"),("BottomMargin","0.2in")]:
        elt(page,tag,value)
    ET.indent(root)
    return ET.tostring(root,encoding="utf-8",xml_declaration=True)


if __name__=="__main__":
    Path(sys.argv[2]).write_bytes(compile_spec(json.loads(Path(sys.argv[1]).read_text("utf8"))))
