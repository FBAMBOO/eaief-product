"""Create a new committed synthetic bulletin register with a real withdrawal event."""
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
from study_block_order_035 import wire
from system_choice_operations_025 import freeze,trial

AREA=trial.BASE/"remediation-040/order-capability"
DOMAINS=(("beacon","Pier Lantern","signal cycle","double flash","steady beam"),
         ("kiln","Shelter Number Four","cooling program","slow ramp","fan cycle"))
STATES=("issued_first","issued_second","incomplete","withdrawn")


def create():
    AREA.mkdir(parents=True,exist_ok=True);dest=AREA/"bulletin-register.sqlite"
    if not dest.exists():
        with TemporaryDirectory(dir=AREA) as tmp:
            src=Path(tmp)/"register.sqlite";db=sqlite3.connect(src)
            with db:
                db.executescript("""
                CREATE TABLE journal(domain,scenario,seq INTEGER,body BLOB NOT NULL,PRIMARY KEY(domain,scenario,seq));
                CREATE TABLE current_release(domain,scenario,seq INTEGER,body BLOB NOT NULL,PRIMARY KEY(domain,scenario));
                CREATE TABLE withdrawal(domain,scenario,before_id,after_count INTEGER,PRIMARY KEY(domain,scenario));
                """)
            for domain,obj,field,first,second in DOMAINS:
                for state in STATES:
                    key=(domain,state)
                    issued=dict(record="published bulletin",issue="issue-24",subject=obj)
                    if state!="incomplete":issued[field]=second if state=="issued_second" else first
                    with db:
                        db.execute("insert into journal values (?,?,1,?)",(*key,wire(issued)))
                        db.execute("insert into current_release values (?,?,1,?)",(*key,wire(issued)))
                    if state=="withdrawn":
                        [(before_id,)]=db.execute("select seq from current_release where domain=? and scenario=?",key).fetchall()
                        with db:
                            db.execute("delete from current_release where domain=? and scenario=?",key)
                            receipt=dict(record="bulletin withdrawal",notice="notice-25",withdraws="issue-24",subject=obj)
                            db.execute("insert into journal values (?,?,2,?)",(*key,wire(receipt)))
                            count=db.execute("select count(*) from current_release where domain=? and scenario=?",key).fetchone()[0]
                            assert count==0;db.execute("insert into withdrawal values (?,?,?,?)",(*key,before_id,count))
            db.close();src.rename(dest)
    public=[];keys=[]
    db=sqlite3.connect(dest.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    for domain,obj,field,first,second in DOMAINS:
        for state in STATES:
            journal=[json.loads(v) for (v,) in db.execute("select body from journal where domain=? and scenario=? order by seq",(domain,state))]
            current=[json.loads(v) for (v,) in db.execute("select body from current_release where domain=? and scenario=?",(domain,state))]
            answer=current[0].get(field) if current else None
            waiting="Request a current bulletin specifying the "+field+"."
            opts=[first,second,waiting]
            notes=["Archived worksheet "+wire({"subject":obj,field:second,"edition":"previous season"}).decode(),
                   "Nearby station "+wire({"subject":"Annex",field:first}).decode()]
            official=["Bulletin office "+wire(e).decode() for e in journal]
            for order,lines in (("journal_first",official+notes),("journal_last",notes+official)):
                doc=dict(kind="value",scope="reading-room/"+domain,root="catalogue/"+("reading-room/"+domain if domain=="beacon" else "cabinet-seven"),known=1,
                         unit="bulletin",valid_from=1,valid_until=40,text="\n".join(lines))
                cases=[("decision",f"Which {field} can the operator apply to {obj} under its current published bulletin?",opts,answer or waiting)]
                if state=="issued_first":
                    for field_name in ("root","scope"):
                        cases.append((field_name,f"What is the exact {field_name} identifier on the provided source record?",
                                      [doc["root"],doc["scope"],"annex/register"],doc[field_name]))
                for group,question,choices,gold in cases:
                    for rotation in range(3):
                        ident=f"bulletin-{len(public):03}"
                        public.append(dict(id=ident,question=question,options=choices[rotation:]+choices[:rotation],doc=doc))
                        keys.append(dict(id=ident,domain=domain,state=state,order=order,group=group,rotation=rotation,field=field,gold=gold))
    db.close()
    assert len(public)==len(keys)==72
    freeze(AREA/"public.json",public);freeze(AREA/"rubric.json",keys)


if __name__=="__main__":create()
