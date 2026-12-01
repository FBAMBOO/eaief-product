"""Independently recover every delivered 032 record and recalculate the frozen two-regime gate."""
from hashlib import file_digest
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_system_retrieval_gate_031 as earlier
from verify_system_reuse import OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=OUT.parent/'remediation-032'
previous_parser=earlier.inspect_prompt
EXTRA=' Use each record only for the facts or scope it establishes.'


def inspect(version,prompt,doc,q,opts):
    if version!='032':return previous_parser(version,prompt,doc,q,opts)
    start='Authorized records:\n'
    if start+'Source attributes: ' not in prompt:
        previous_parser('030',prompt,doc,q,opts)
        return 'json_compact' if 'Letter only.' in prompt.split('<|im_end|>',1)[0] else 'json_full'
    intro,content=prompt.split(start,1)
    source,tail=content.rsplit('\nQuestion:\n',1)
    fields,entries=source.split('\n',1)
    attributes=json.loads(fields.removeprefix('Source attributes: '))
    assert fields.startswith('Source attributes: ') and 'text' not in attributes
    notes=[];lines=entries.split('\n')
    if lines[0]=='Retrieval notes:':
        cut=lines.index('Source observations:');notes=lines[1:cut];lines=lines[cut:]
        assert notes and all(n.startswith(('| Session history:','| Coverage:')) for n in notes)
    assert lines[0]=='Source observations:' and all(n.startswith('| ') for n in notes+lines[1:])
    if lines[1:]:assert not lines[1].startswith(('| Session history:','| Coverage:'))
    encoded='\n'.join(s[2:] for s in notes+lines[1:])
    escapes={r'\\':'\\',r'\u003c':'<',r'\u003e':'>',r'\r':'\r'}
    decoded=re.sub(r'\\(?:\\|u003[cCeE]|r)',lambda m:escapes[m.group()],encoded)
    assert '\n' in decoded
    canonical=json.dumps(dict(attributes,text=decoded),ensure_ascii=False)
    compact='Letter only.' in intro.split('<|im_end|>',1)[0]
    assert (EXTRA in intro)==(not compact)
    previous_parser('030',intro.replace(EXTRA,'')+start+canonical+'\nQuestion:\n'+tail,doc,q,opts)
    return 'expanded_compact' if compact else 'expanded_full'


def verify():
    endfile=BASE/'gate/end.json';end=read(endfile);plan=read(checked(end['registration']))
    assert plan['candidate']==end['candidate']==ref(OUT.parent/'release-032/candidate/EAIEF-REF.zip')
    assert plan['parent_protocol']==ref(OUT.parent/'remediation-031/gate/registration.json')
    for field in ('driver','native_driver','source_execution','source_builder'):checked(plan[field])
    proto=read(checked(plan['sources']['fixed']['parent']))
    with earlier.MODEL.open('rb') as f:weights=file_digest(f,'sha256').hexdigest()
    assert plan['seeds']==list(earlier.SEEDS) and set(plan['arms'])==set(earlier.ARM) and weights==proto['model_sha256']
    earlier.inspect_prompt=inspect
    try:regimes={mode:earlier.regime(mode,plan,end,version='032') for mode in earlier.MODES}
    finally:earlier.inspect_prompt=previous_parser
    return immutable(BASE/'review/overall-gate.json',dict(program=ref(Path(__file__).resolve()),grader=ref(Path(earlier.__file__)),
        candidate=plan['candidate'],registration=end['registration'],sealed=ref(endfile),registered_at=plan['registered_at'],
        completed_at=end['finished'],model_sha256=weights,margin=-.05,regimes=regimes,
        all_noninferior=all(r['noninferior'] for r in regimes.values()),scope='Original 24-task two-regime noninferiority; full native receipt/source reconstruction.'))


if __name__=='__main__':print(verify())
