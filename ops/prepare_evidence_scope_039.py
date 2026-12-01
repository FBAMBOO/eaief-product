"""Prepare one lossless 035 rendering change and a small balanced development panel."""
from pathlib import Path
import json
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from study_block_order_035 import MEMBER,read,wire
from study_source_locator_037 import ZIP,trial
from system_choice_operations_025 import freeze

AREA=trial.BASE/"remediation-039/evidence-scope"
IDENTITIES=trial.BASE/"remediation-037/source-locator/public.json"
OLD=" Use each record only for the facts or scope it establishes."
NEW=(" Match each observation to its operation, object and version. "
     "Apply it to another conclusion only when the records establish the connection.")


def proposal():
    with ZipFile(ZIP) as z: source=z.read(MEMBER).decode()
    edits=[
        ("expand=True, sectioned=False):","expand=True, sectioned=False, scope_rule=False):"),
        ('instruction += "'+OLD+'"','instruction += ('+repr(NEW)+' if scope_rule else '+repr(OLD)+')'),
        ("    if full_count <= available:\n        return full, info",'''    if full_count <= available:
        scoped = choice_prompt(question, records, options, scope_rule=True)
        if scoped != full:
            count = len(tokenize(scoped))
            if count <= available:
                return scoped, dict(info, layout="evidence_scope", scope_tokens=count)
        return full, info''')]
    for old,new in edits:
        assert source.count(old)==1,old
        source=source.replace(old,new)
    dest=AREA/"candidate-choices.py";AREA.mkdir(parents=True,exist_ok=True)
    if not dest.exists():dest.write_bytes(source.encode())
    assert dest.read_bytes()==source.encode()
    return dest


def material():
    public=[];rubric=[]
    domains=(("weaving","Loom-17","Sample-K","surface pattern","warp count","herringbone","tabby"),
             ("ceramic","Tile-H","Finish-R","glaze texture","firing code","matte","crackle"))
    states=("linked_first","linked_second","other_edition","other_property","independent_reading","unrelated")
    for domain,source,target,measure,other,first,second in domains:
        question=f"Which {measure} is established for {target} edition 5 by the supplied records?"
        options=[first,second,"The supplied records do not establish that reading."]
        for state in states:
            value=second if state=="linked_second" else first
            capture={"item":source,"edition":2,"operation":measure,"reading":value}
            bridge={"from_item":source,"from_edition":2,"to_item":target,"to_edition":5,"applies_to":measure,"rule":"carry the recorded reading"}
            if state=="other_edition":bridge["to_edition"]=4
            if state=="other_property":bridge["applies_to"]=other
            if state=="independent_reading":bridge["rule"]="take an independent reading; do not carry the source reading"
            storage={"item":target,"edition":5,"operation":"bin inspection","label":second}
            entries=[("Inspection",capture),("Storage",storage)]
            if state=="unrelated":
                entries.append(("Transfer",{"from_item":source,"to_item":target,"operation":"shelf move"}))
            else: entries.append(("Transfer",bridge))
            text="\n".join(label+" "+wire(body).decode() for label,body in entries)
            doc=dict(kind="value",scope="register/"+domain,root="archive/"+domain,known=1,unit="entry",valid_from=1,valid_until=40,text=text)
            for rot in range(3):
                ident=f"dev-{len(public):03}";opts=options[rot:]+options[:rot]
                public.append(dict(id=ident,question=question,options=opts,doc=doc))
                rubric.append(dict(id=ident,group="transfer",domain=domain,state=state,rotation=rot,target=target,
                                   edition=5,measure=measure,expected=value if state.startswith("linked_") else options[2]))
    # Predetermined first lexical domain in the already sealed identity-only panel, every identity shape, question and rotation.
    prior=[r for r in read(IDENTITIES) if r["group"]=="locator"]
    domain=min(r["domain"] for r in prior)
    for row in prior:
        if row["domain"]!=domain:continue
        ident=f"dev-{len(public):03}";public.append(dict(id=ident,question=row["question"],options=row["options"],doc=row["doc"]))
        rubric.append(dict(id=ident,group="identity",domain=domain,state=row["shape"]+"/"+row["ask"],rotation=row["rotation"],
                           prior_id=row["id"],expected=row["doc"][row["ask"]]))
    assert len(public)==len(rubric)==48
    freeze(AREA/"public.json",public);freeze(AREA/"rubric.json",rubric)


if __name__=="__main__":
    print(proposal())
    material()
