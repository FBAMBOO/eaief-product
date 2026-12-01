"""Derive a versioned English location lexicon from published WordNet hypernyms, without benchmark input."""
from collections import defaultdict
import argparse
import hashlib
import json
import re
import tarfile
from pathlib import Path

ROOTS={"02913152":"building","03315023":"facility","03953020":"place of business",
       "04602044":"workplace","08220714":"administrative division","08651247":"land site",
       "08627161":"premises"}
ARCHIVE_SHA="658b1ba191f5f98c2e9bae3e25c186013158f30ef779f191d2a44e5d25046dc8"


def build(archive,output):
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=ARCHIVE_SHA:
        raise ValueError("WordNet database integrity")
    output.mkdir(parents=True,exist_ok=True)
    with tarfile.open(archive) as src:
        nouns=src.extractfile("dict/data.noun").read().decode().splitlines()
        ix=src.extractfile("dict/index.noun").read().decode().splitlines()
    children=defaultdict(set)
    for line in nouns:
        if not line[0].isdigit():continue
        row=line.split("|",1)[0].split()
        ptr=4+2*int(row[3],16)
        for start in range(ptr+1,ptr+1+4*int(row[ptr]),4):
            if row[start] in ("@","@i"):
                children[row[start+1]].add(row[0])
    closure=set(ROOTS)
    pending=list(ROOTS)
    while pending:
        for child in children[pending.pop()]:
            if child not in closure:
                closure.add(child);pending.append(child)
    terms={}
    for line in ix:
        if line[0].isspace():continue
        row=line.split(); count=int(row[2])
        senses=row[-count:]
        # Require at least one of the two most frequent noun senses to be a location subtype.
        matched=[x for x in senses[:2] if x in closure]
        if matched and re.fullmatch("[a-z]+(?:_[a-z]+){0,3}",row[0]):
            terms[row[0].replace("_"," ")]=matched
    (output/"place-nouns.json").write_text(json.dumps(terms,sort_keys=True,indent=1),encoding="utf8")
    (output/"wordnet-LICENSE.txt").write_text("\n".join(re.sub(r"^\s*\d+ ","",line).rstrip() for line in nouns[:29])+"\n",encoding="utf8")
    print("roots",len(ROOTS),"synsets",len(closure),"terms",len(terms))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("archive",type=Path);p.add_argument("output",type=Path)
    a=p.parse_args();build(a.archive,a.output)
