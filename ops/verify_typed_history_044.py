"""Apply the registered 043 byte-for-byte historical replay to the 044 distribution."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_claim_lifecycle_history_043 as previous
from package_typed_claims_044 import AREA, PARENT

if __name__=="__main__":
    previous.AREA,previous.PARENT,previous.HERE=AREA,PARENT,Path(__file__).resolve()
    print(previous.verify(sys.argv[1] if len(sys.argv)>1 else "verify"))
