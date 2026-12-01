"""Bind the signed Relation API and prior SDK receipts to the actual blind-request surface."""
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

BASE=ROOT/'evidence/system-revision/005/remediation-040/identity-catalog-binding'


def verify():
    native=read(BASE/'native.json'); plan=read(checked(native['protocol']));local=ref(BASE/'independent-review.json'); review=read(checked(local))
    inputs=ROOT/'.runtime/verified'; f1=inputs/'F11'; manifest=f1/'f1/SIGNING_MANIFEST.sha256'; fingerprint=ref(manifest)['sha256']
    spec=read(ROOT/'contracts/import.json'); assert spec['f1_subject_sha256']==fingerprint
    contracts=('eaief.v2.schema.json','openapi.v2.json','modules.json','trusted_producers.json','command_permissions.json')
    pins={}; lines=dict(reversed(line.split('  ',1)) for line in manifest.read_text('utf8').splitlines())
    for n in contracts:
        k='contracts/'+n; pins[n]=ref(f1/k); assert pins[n]['sha256']==lines[k]==spec['members']['F11/'+k]
    sdk=ROOT/'contracts/sdk/client.py'
    for p in plan['packages'].values():
        with ZipFile(checked(p)) as z:
            assert z.read('contracts/import.json')==(ROOT/'contracts/import.json').read_bytes() and z.read('contracts/sdk/client.py')==sdk.read_bytes()
    schema=read(checked(pins[contracts[0]]))['$defs']; r=schema['Relation']; c=schema['Cmd_propose_relation']
    for d in (r,c):
        assert {'source','target','kind','evidence_refs'}<=set(d['required']) and all(d['properties'][k]['$ref']=='#/$defs/Ref' for k in ('source','target'))
    assert 'same_entity' in r['properties']['kind']['enum'] and 'candidate_same_entity' in r['properties']['kind']['enum']
    assert any(set(rule['if']['properties']['status']['enum'])=={'verified','accepted'} and rule['then']['properties']['evidence_refs']['minItems']>=1 for rule in r['allOf'])
    ops={op['operationId']:(verb,path,op) for path,verbs in read(checked(pins[contracts[1]]))['paths'].items() for verb,op in verbs.items()}
    endpoints={}
    for n in ('list_relations','get_relations','propose_relation'):
        verb,path,op=ops[n];fields={p['name'] for p in op['parameters'] if p['in']=='query'}
        assert not {'source','target'}.intersection(fields)
        endpoints[n]=dict(verb=verb,path=path,query=sorted(fields),permission=op['x-required-permission'],roles=op.get('x-eligible-roles'))
    sdk_review=ROOT/'evidence/W01-T03/independent-core-002/review.json'; past=read(sdk_review);assert past['status']=='ACCEPTED'
    for n,h in past['raw_evidence'].items(): assert ref(ROOT/n)['sha256']==h
    f=sdk_review.parent/'full-fresh/receipts.jsonl'; receipts={d['operation']:d for line in f.read_text('utf8').splitlines() if (d:=json.loads(line))['operation'] in endpoints}
    record=receipts['get_relations']['reply'];assert record==receipts['list_relations']['reply']['items'][0]
    assert (record['kind'],record['status'],record['evidence_refs'])==('candidate_same_entity','candidate',[]) and record['source']==record['target']
    assert [(receipts[n]['status'],receipts[n]['denied']) for n in endpoints]==[(200,401),(200,401),(202,403)]
    ids={tuple(re.search(r'compare (id-[0-9a-f]+) with (id-[0-9a-f]+)\.',q['question']).groups()) for q in read(checked(read(checked(read(checked(plan['identity_native']))['registration']))['public']))}
    assert len(ids)==6 and all(record['source']['id'] not in pair and record['target']['id'] not in pair for pair in ids)
    module=next(m for m in read(checked(pins['modules.json'])) if m['id']=='M03');assert 'Can not append message to mh folder: %s: No such folder' in module['rules']
    previous=ROOT/'evidence/W04-S04/independent-root-003';s04=read(previous/'review.json');assert s04['status']=='ACCEPTED' and s04['extra']==s04['extra_pass']==5
    checks=read(previous/'oracle/checks.json');assert len(checks)==5 and all(c['passed'] for c in checks)
    assert review['original_blind_totals']==dict(n=288,definition_documents=0,native_relation_grants=0)
    return immutable(BASE/'typed-surface-review.json',dict(program=ref(Path(__file__).resolve()),baseline_manifest=ref(manifest),contract_members=pins,
        sdk=ref(sdk),zip_subjects=plan['packages'],historical_sdk_review=ref(sdk_review),historical_http=ref(f),
        previously_supported_ontology_source=ref(previous/'review.json'),previous_ontology_controls=ref(previous/'oracle/checks.json'),
        native_relation_study=local,typed_operations=endpoints,relation_kind_examples=['candidate_same_entity','same_entity','incompatible'],
        candidate_relation_previously_read=record,original_distinct_business_pairs=len(ids),matched_prior_typed_relations=0,
        interpretation="The separate F11 Relation record supports exact revisioned source and target references. Verified/accepted require evidence references; a successful proposal admission does not publish a verified record. The SDK expects an injected authorization, a checked per-reference resolver and a nominated HTTP transport. Previously accepted isolated GETs returned one candidate with no evidence and identical endpoint references; this is not an established cross-register relationship. None of the prior candidate endpoints equals the blind locator pairs. No typed relation lookup or trusted subject-to-reference binding was granted on the 288 ordinary choice requests. M03 native mapping and S04 source classification establish only their documented scope."))


if __name__=='__main__':print(verify())
