"""Release the independently committed answer material only after its complete prediction manifest exists."""
from datetime import datetime,timezone
import hashlib,json,os,sys
from pathlib import Path
import win32crypt
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ref,read,checked
from verify_system_policy_seal import BASE,wire,write
def reveal():
    frozen=ref(OUT.parent/"evaluation/policy-quality-020/run-001/sealed-predictions.json");result=read(checked(frozen));protocol=read(checked(result["protocol"]))
    lock=ref(BASE/"commitment.json");c=read(checked(lock));assert protocol["commitment"]==lock and c["panel"]==protocol["public_panel"]
    expected={(q["id"],mode) for q in read(checked(c["panel"])) for mode in ("native_full","scoped")}
    assert {(r["id"],r["arm"]) for r in result["rows"]}==expected and len(result["rows"])==96 and len(expected)==96 and all(checked(v) for v in result["artifacts"])
    assert c["registered_at"]<=protocol["registered_at"]<=min(r["started"] for r in result["rows"])<=max(r["finished"] for r in result["rows"])<=result["sealed_at"]
    destination=BASE/"answers.json";index=BASE/"released.json"
    if not destination.exists():
        location=Path(os.environ["LOCALAPPDATA"])/"EAIEF/independent-oracles/policy-holdout-001.dpapi";_,key=win32crypt.CryptUnprotectData(location.read_bytes(),None,None,None,0)
        sealed=checked(c["oracle_ciphertext"]).read_bytes();plaintext=AESGCM(key).decrypt(sealed[:12],sealed[12:],b"EAIEF synthetic policy holdout 001")
        assert hashlib.sha256(plaintext).hexdigest()==c["oracle_plaintext_sha256"];write(destination,plaintext)
    assert ref(destination)["sha256"]==c["oracle_plaintext_sha256"]
    if not index.exists():write(index,wire(dict(released_at=datetime.now(timezone.utc).isoformat(),answers=ref(destination),commitment=lock,predictions=frozen,controller=ref(Path(__file__).resolve()))))
    assert read(index)["predictions"]==frozen
    return ref(index)
if __name__=="__main__":print(reveal())
