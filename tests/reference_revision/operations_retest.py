"""Run the same admitted six-series workload under durable WAL and persistent worker handles."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import operations_failover as prior


class ReportStorageMode:
    def __init__(self, pipe, settings):
        self.pipe = pipe
        self.settings = settings

    def send(self, message):
        if isinstance(message,dict) and "pid" in message:
            message = dict(message,**self.settings)
        self.pipe.send(message)

    def recv(self):
        return self.pipe.recv()


def wal_worker(module, path, keys, cipher, port, pipe):
    with closing(sqlite3.connect(path)) as db:
        mode = db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        strength = db.execute("PRAGMA synchronous").fetchone()[0]
        assert mode == "wal" and strength == 2
        observed = ReportStorageMode(pipe,dict(journal_mode=mode,synchronous=strength))
        original_worker(module,path,keys,cipher,port,observed)


original_worker = prior.native_worker


if __name__=="__main__":
    prior.FOLDER = prior.OUT/"operations-wal-006"
    prior.native_worker = wal_worker
    prior.run()
