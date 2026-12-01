"""Register the isolated locator package's actual original and fresh results on its own subject."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_observed import finish
from verify_system_reuse import OUT,checked,read,ref


def verify():
    base=OUT.parent/"remediation-037"
    score=ref(base/"rendering/review/disposition.json");decision=read(checked(score))
    grade=read(checked(decision["links"]["original"]));transfer=read(checked(decision["links"]["blind"]))
    end=grade["sealed"];exec_=read(checked(end));reg=exec_["registration"];plan=read(checked(reg))
    assert grade["registration"]==reg and plan["candidate"]==exec_["candidate"]==decision["candidate"]
    assert plan["candidate"]==ref(OUT.parent/"release-037/candidate/EAIEF-REF.zip") and decision["model"]==transfer["weights"]
    assert not decision["development_admissible"] and not decision["original_met"] and not decision["blind_met"]
    rows=[];windows=[]
    for mode in ("fixed","free"):
        segment=exec_["regimes"][mode]
        assert not decision["regimes"][mode]["original_pass"] and not decision["regimes"][mode]["blind_pass"]
        n=0
        for pin in segment["rows"]:
            with closing(sqlite3.connect(checked(pin).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
                count,first,last=db.execute("select count(*),min(started),max(finished) from cells").fetchone()
            windows.append((first,last,pin));n+=count
        assert n==144
        rows+=segment["rows"]+segment["sources"]
    first=min(t[0] for t in windows);last=max(t[1] for t in windows)
    assert plan["registered_at"]<=first<=last<=exec_["finished"]
    return finish("locator-qualification-037",Path(__file__).resolve(),reg,end,[("TRIAL-I-EVALUATION","FAIL",
        "The 037 source locator failed both original and both prospective transfer noninferiority limits and the independently registered identity-reading development gate. The results are bound to this isolated package and the original 0.5B subject.",score)],
        plan["public_metadata"],[score,*decision["links"].values(),*rows],first,last,[end,*[p for a,b,p in windows if a==first or b==last]],
        "Actual local original two-arm gate with matched fixed/free budgets and the separately sealed corroborating business transfer panel. The raw clock window is for the original gate.")


if __name__=="__main__":print(verify())
