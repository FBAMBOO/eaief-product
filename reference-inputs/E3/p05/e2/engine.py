"""Resolve typed references against authorized, current catalog entries; no retrieval from any external service."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

HERE=Path(__file__).resolve().parent
WEIGHTS={"model_quint8_avx2.onnx":"b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
         "tokenizer.json":"be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"}
SCOPES={"A-public":(0,),"A-both":(0,1),"B-public":(2,),"B-both":(2,3)}
FIELDS=("id","unit","cap","campaign")
FIELDS_SQL={"id":"id","unit":"unit","cap":"cap","campaign":"campaign"}
# Closed input-port words describe schema structure. The model supplies out-of-vocabulary field matches.
MARKERS={"no","number","num","code","reference","ref","identifier","key","the","at","of","with","for"}
HISTORICAL=re.compile(r"\b(historical|formerly|archived|obsolete|superseded|previous|prior|old|yesterday|expired|last year)\b")


class SchemaEncoder:
    def __init__(self, directory):
        for name,sha in WEIGHTS.items():
            if hashlib.sha256((directory/name).read_bytes()).hexdigest()!=sha:
                raise ValueError("model hash mismatch: "+name)
        self.tokenizer=Tokenizer.from_file(str(directory/"tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=48)
        self.tokenizer.enable_padding()
        config=ort.SessionOptions()
        config.intra_op_num_threads=2
        config.inter_op_num_threads=1
        self.model=ort.InferenceSession(str(directory/"model_quint8_avx2.onnx"),sess_options=config,providers=["CPUExecutionProvider"])
        terms=json.loads((HERE/"catalog_schema.json").read_text("utf8"))
        self.fields=list(terms)
        self.vectors={k:self.encode(v["descriptions"]) for k,v in terms.items()}

    def encode(self, texts):
        encoded=self.tokenizer.encode_batch(texts)
        masks=np.array([x.attention_mask for x in encoded],dtype=np.int64)
        feed={"input_ids":np.array([x.ids for x in encoded],dtype=np.int64),"attention_mask":masks,
              "token_type_ids":np.array([x.type_ids for x in encoded],dtype=np.int64)}
        output=self.model.run(None,{x.name:feed[x.name] for x in self.model.get_inputs()})[0]
        pool=(output*masks[:,:,None]).sum(axis=1)/masks.sum(axis=1)[:,None]
        return pool/np.linalg.norm(pool,axis=1,keepdims=True)

    @lru_cache(maxsize=512)
    def field(self, descriptor):
        if descriptor in FIELDS:
            return descriptor,1.0,1.0
        if not descriptor or descriptor in MARKERS:
            return None,0.,0.
        vec=self.encode([descriptor])[0]
        scores=sorted(((float((vectors@vec).max()),key) for key,vectors in self.vectors.items()),reverse=True)
        score,name=scores[0]
        margin=score-scores[1][0]
        return (name if name!="outside" and score>=.34 and margin>=.055 else None,
                round(score,6),round(margin,6))


@dataclass(frozen=True)
class Reference:
    kind:str
    value:int
    descriptor:str
    score:float


class Engine:
    def __init__(self,scale,workdir,model_dir):
        if scale not in (1_000,100_000,1_000_000):
            raise ValueError("unknown synthetic scale")
        self.size=scale
        self.encoder=SchemaEncoder(Path(model_dir))
        self.path=Path(workdir)/f"snapshot-{scale}.sqlite"
        # Every run creates a fresh index. The caller owns the containing directory.
        if self.path.exists():
            raise FileExistsError(str(self.path))
        self.con=sqlite3.connect(self.path,timeout=5)
        self.con.execute("pragma journal_mode=wal")
        self.con.execute("pragma synchronous=full")
        self.con.execute("create table epochs(tenant text primary key, epoch int not null)")
        self.con.executemany("insert into epochs values(?,1)",[("A",),("B",)])
        self.con.commit()
        n=scale//8
        for p in range(4):
            self.con.execute(f"create table p{p}(id integer primary key,unit int not null,cap int not null,campaign int not null, revision int not null, active int not null)")
            # The E1 gold bank has two actual revisions; only the current revision enters partial indexes.
            with self.con:
                self.con.executemany(f"insert into p{p} values(?,?,?,?,?,?)",(
                    (8*g+2*p+v,g,1000+g,37*g+19,v,int(v==2 and g!=n//3))
                    for g in range(n) for v in (1,2)))
                for name in ("unit","cap","campaign"):
                    self.con.execute(f"create index k{p}_{name} on p{p}({name}) where active=1 and revision=2")
        self.con.execute("pragma wal_checkpoint(truncate)")

    def close(self):
        self.con.close()

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.close()

    def revoke(self,tenant,unit):
        # Tenant policy metadata and visibility are committed together. Readers open a fresh snapshot on each call.
        parts={"A":(0,1),"B":(2,3)}[tenant]
        with self.con:
            for p in parts:
                self.con.execute(f"update p{p} set active=0 where unit=? and active=1 and revision=2",(unit,))
            self.con.execute("update epochs set epoch=epoch+1 where tenant=?",(tenant,))

    def parse(self,text):
        references=[]
        last_kind=None
        prev_end=0
        digits=list(re.finditer(r"[0-9]+",text))
        if not 0<len(digits)<=8:
            return [],"reference_count"
        for hit in digits:
            if len(hit.group())>17:
                return [],"range"
            prefix=text[prev_end:hit.start()]
            terms=re.findall(r"[a-z]+",prefix)
            if terms and terms[-1] in {"revision","rev","version","v"}:
                if int(hit.group())!=2:
                    return [],"noncurrent"
                prev_end=hit.end()
                continue
            while terms and terms[-1] in MARKERS:
                terms.pop()
            if terms and terms[-1] in ("and","or") and last_kind:
                kind=last_kind
                score=1.
                descriptor="inherited_field"
            else:
                descriptor=terms[-1] if terms else ""
                kind,score,_=self.encoder.field(descriptor)
            if kind is None:
                return [],"unresolved_field"
            references.append(Reference(kind,int(hit.group()),descriptor,score))
            last_kind=kind
            prev_end=hit.end()
        return references,"resolved" if references else "no_reference"

    def search(self,principal,query):
        start=time.perf_counter_ns()
        def reply(status,rank,reason,**detail):
            return dict(status=status,rank=rank,reason=reason,ms=(time.perf_counter_ns()-start)/1e6,**detail)
        parts=SCOPES.get(principal,())
        if not parts:
            return reply("deny",[],"identity")
        if not isinstance(query,str) or not 0<len(query)<=750:
            return reply("abstain",[],"empty_or_oversize")
        text=unicodedata.normalize("NFKC",query).casefold()
        tenant=principal[0]
        tenants=set(re.findall(r"\b(?:sim|tenant)[\s:-]*([ab])\b",text))
        if tenants-{tenant.lower()}:
            return reply("deny",[],"scope")
        if HISTORICAL.search(text) or re.search(r"\b(not|excluding|except|without|unsure|uncertain)\b",text):
            return reply("abstain",[],"unsupported_scope_or_negative")
        references,reason=self.parse(text)
        if not references:
            return reply("abstain",[],reason)
        classes={r.kind for r in references}
        # An explicit disjunction or list of values on the same field asks for a union.
        explicit_list=re.search(r"\b(and|or|either|both)\b|[,/]",text)
        if len(references)>1 and len(classes)==1 and not explicit_list:
            return reply("abstain",[],"ambiguous_unjoined")
        union=bool(re.search(r"\bor\b",text) or (len(classes)==1 and explicit_list))
        needs_private=bool(re.search(r"\b(restricted|confidential)\b",text))
        needs_public=bool(re.search(r"\bpublic\b",text))
        if needs_private and needs_public and not union:
            return reply("abstain",[],"conflicting_classes")
        domains=tuple(p for p in parts if (not needs_private or p%2==1) and (not needs_public or p%2==0))
        if not domains:
            return reply("deny",[],"classification")
        sql_join=" or " if union else " and "
        predicate=sql_join.join(f"{FIELDS_SQL[r.kind]}=?" for r in references)
        arguments=[r.value for r in references]
        # Only authorized partitions are named; active/current filter is part of candidate selection.
        self.con.execute("begin")
        try:
            epoch=self.con.execute("select epoch from epochs where tenant=?",(tenant,)).fetchone()[0]
            rows=sorted({v for p in domains for v, in self.con.execute(
                f"select id from p{p} where active=1 and revision=2 and ({predicate}) limit 11",arguments)})
        finally:
            self.con.rollback()
        if not rows or len(rows)>10:
            return reply("abstain",[],"no_or_excess_authorized_evidence",epoch=epoch)
        return reply("ok",rows,"matched",epoch=epoch,fields=[vars(r) for r in references])
