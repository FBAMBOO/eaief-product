"""Independently register and score the 043 installed-receiver replay on the same linked 042 native sample."""
from pathlib import Path
import sys

SELF=Path(__file__).resolve()
sys.path.insert(0,str(SELF.parent))
from verify_claim_contract_transfer_042 import audit,register

if __name__=='__main__':
    print(register('043',SELF) if sys.argv[1:]==['register'] else audit('043',SELF))
