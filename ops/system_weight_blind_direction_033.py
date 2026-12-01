"""Record the supplemental diagnostic window without changing the signed holdout commitment."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_weight_blind_seal_033 import PANEL,BASE
from verify_system_policy_seal import now
from verify_system_reuse import checked,read,ref
from verify_system_root_causes_025 import immutable


def register():
    path=PANEL/'diagnostic-window.json'
    if path.exists():
        old=read(path);assert old['program']==ref(Path(__file__).resolve()) and checked(old['original_commitment'])
        return ref(path)
    primary=BASE/'review/overall-gate.json';observed=BASE/'gate/end.json'
    commitment=ref(PANEL/'commitment.json');plan=read(checked(commitment));checked(plan['sealed_gold']);checked(plan['public'])
    assert not (PANEL/'opened.json').exists() and not (PANEL/'release.json').exists() and not (BASE/'blind-native/end.json').exists()
    return immutable(path,dict(registered_at=now(),program=ref(Path(__file__).resolve()),original_commitment=commitment,
        original_trigger=plan['trigger'],unchanged_rule=plan['rule'],candidate=plan['candidate'],model_sha256=plan['model_sha256'],
        original_registered=ref(BASE/'gate/registration.json'),published_original_score=ref(primary) if primary.exists() else None,
        sealed_original_observations=ref(observed) if observed.exists() else None,sealed_gold=plan['sealed_gold'],public=plan['public'],
        gold_status='Ciphertext unopened, no fresh native conclusion at registration',
        direction='Supplement to the original holdout trigger in response to the instruction to execute all available isolated diagnostics. Execute and close the complete precommitted 288 observations regardless of outcome on the original panel. Both original limits must still pass for the existing confirmatory trigger; if either fails, report these results only as diagnostic. No changes to choices, source, oracle, model, margin, seeds or release gates. Record the role using independent original results and never overwrite the 0.5B or original 1.5B result.'))


if __name__=='__main__':print(register())
