"""Run the same predeclared native boundary and withdrawal suite for the dictionary candidate."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_framed_choice_033 as native

native.AREA=native.trial.BASE/"remediation-033/dictionary-literal-development"
native.DEST=native.AREA/"native"
native.ZIP=native.AREA/"candidate/EAIEF-REF.zip"
native.SELF=Path(__file__).resolve()

if __name__=="__main__":
    if sys.argv[1:2]==["worker"]:
        native.worker(Path(sys.argv[2]))
    else:
        import study_dictionary_choice_033 as dictionary
        dictionary.configure()
        print(native.run())
