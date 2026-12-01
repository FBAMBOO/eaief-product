"""Stage the literal-tokenizer member from the installed and independently reviewed host component."""
from hashlib import sha256
from importlib.util import module_from_spec,spec_from_file_location
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_evaluation_choices import MODEL,TEMP
from verify_system_reuse import ROOT,OUT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/'remediation-034/host-staging'
SOURCE=OUT.parent/'remediation-033/native-context-slot/installable/independent-review.json'
MEMBER='tests/context/native_model.py'
OLD=b'"--stdin","--ids","--no-bos"'
NEW=b'"--stdin","--ids","--no-bos","--no-escape"'


def run():
    reviewed=read(SOURCE)
    assert ref(SOURCE)['sha256']=='17ced2e6969ddbee2f64378d7cd4f15b9714c1a4b0e9351ed28066194e3b397f'
    with ZipFile(checked(reviewed['component'])) as component:
        prior=component.read('native_model.py')
        profile=json.loads(component.read('profile.json'))
    assert sha256(prior).hexdigest()==profile['installed_sha256']
    assert profile['member']==MEMBER and profile['base']==reviewed['archive']
    assert prior.count(OLD)==1 and b'--no-escape' not in prior
    material=prior.replace(OLD,NEW)
    path=AREA/MEMBER
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():
        with path.open('xb') as f:f.write(material)
    assert path.read_bytes()==material and material.replace(NEW,OLD)==prior
    spec=spec_from_file_location('staged_literal_host',path)
    host=module_from_spec(spec);spec.loader.exec_module(host)
    model=host.LocalModel(ROOT/'.runtime/verified',TEMP/'e3q11-llama',MODEL)
    cases=[r'Filed\nunder A.', 'Filed\nunder A.',r'A\tB', 'A\tB',r'Folder C:\drafts\Q1', "And ordinary ASCII."]
    observations=[]
    for string in cases:
        tokens=model.tokenize(string)
        cli=str(model.runtime/'llama-tokenize.exe')
        direct=json.loads(subprocess.run([cli,'-m',str(model.weights),'--stdin','--ids','--no-bos','--no-escape'],
            input=string.encode(),capture_output=True,check=True).stdout)
        assert tokens==direct
        observations.append(dict(string=string,token_ids=tokens))
    assert observations[0]['token_ids']!=observations[1]['token_ids']
    assert observations[2]['token_ids']!=observations[3]['token_ids']
    return immutable(AREA/'member-review.json',dict(scope='Staged host member only; product promotion requires separate combined gates.',
        program=ref(Path(__file__).resolve()),component_review=ref(SOURCE),base=reviewed['archive'],component=reviewed['component'],
        prior_member_sha256=profile['installed_sha256'],staged_member=ref(path),member_name=MEMBER,
        one_occurrence_byte_substitution=dict(before=OLD.decode(),after=NEW.decode(),reversed_bytes_match_component=True),
        verification_attribution='All host launch, wire admission and profile selection bytes match the previously installed component. The matching material excludes benchmark sources or scoring artifacts.',
        weights=model.weights_sha256,tokenizer=model.pins['llama-tokenize.exe'],tokenizer_checks=observations))


if __name__=='__main__':print(run())
