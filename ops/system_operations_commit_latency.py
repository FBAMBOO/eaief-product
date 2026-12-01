"""Compare releases with a fixed, synthetic acknowledgement delay after actual durable commits."""
import argparse
from pathlib import Path
import sqlite3
import sys
from time import perf_counter_ns, sleep

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_operations as trial


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze","run","worker"])
    parser.add_argument("args", nargs="+")
    args=parser.parse_args()
    if args.action=="worker":
        phase,mode,work,dest,port = args.args
        version=Path(dest).resolve().parents[1].name
    else:
        version,=args.args
    if version not in {"013","015"}:
        raise ValueError("Protocol compares builds 013 and 015")
    original=trial.OUT/"protocol.json"
    if version!="013":
        trial.ZIP=trial.OUT/version/"candidate/EAIEF-REF.zip"
    trial.OUT=trial.OUT/"commit-latency"/version
    trial.SCRIPT=Path(__file__).resolve()
    base_protocol=trial.protocol
    def model():
        plan=base_protocol()
        previous=trial.read(original)
        assert all(plan[k]==v for k,v in previous.items() if k not in ("runner","candidate"))
        plan.update(original_protocol=trial.ref(original),workload_runner=previous["runner"],
                    injected_commit_reply_delay_seconds=.004,
                    experiment="Controlled overhead following successful native COMMIT. All operations, offered load, WAL durability, independent receiver, limits and accounting match the unmodified reference run. Local resource model only.")
        return plan
    trial.protocol=model
    if args.action=="freeze":
        trial.OUT.mkdir(parents=True,exist_ok=True)
        path=trial.OUT/"protocol.json"
        if not path.exists():trial.save(path,model())
        assert trial.read(path)==model()
        print(trial.ref(path))
    elif args.action=="run":
        trial.execute()
    else:
        work,dest=Path(work),Path(dest)
        sys.path.insert(0,str(work/"package"))
        from manager import Deployments
        delay=trial.read(trial.OUT/"protocol.json")["injected_commit_reply_delay_seconds"]
        commits=[]
        class TimedConnection(sqlite3.Connection):
            def __exit__(self,*exception):
                had_transaction=self.in_transaction
                result=super().__exit__(*exception)
                if had_transaction and exception[0] is None:
                    committed=perf_counter_ns()
                    sleep(delay)
                    commits.append([committed,perf_counter_ns()])
                return result
        def timed_db(self,*,shared=False):
            db=sqlite3.connect(self.database,uri=True,timeout=15,check_same_thread=not shared,factory=TimedConnection)
            db.row_factory=sqlite3.Row
            return db
        Deployments._db=timed_db
        trial.worker(phase,mode,work,dest,int(port))
        trial.save(dest/(phase+"-commit-replies.json"),commits)
