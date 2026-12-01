"""Run these programs with -B to keep the signed input tree read-only."""
import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter_ns


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument("--f1", required=True, type=Path, help="extracted signed EAIEF_F1.1_zh directory")
    parser.add_argument("--out", required=True, type=Path, help="new or empty evidence directory")
    args = parser.parse_args()
    args.f1 = args.f1.resolve()
    args.out = args.out.resolve()
    if args.out.exists() and any(args.out.iterdir()):
        parser.error("output directory must be empty")
    args.out.mkdir(parents=True, exist_ok=True)
    return args


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


class Recorder:
    def __init__(self, out):
        self.out = out
        self.events = []

    def check(self, case, expected, actual, **metadata):
        event = dict(case=case, expected=expected, actual=actual, passed=actual == expected, **metadata)
        self.events.append(event)
        with (self.out / 'results.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps(event, ensure_ascii=False, default=str) + '\n')

    def finish(self):
        failures = [e for e in self.events if not e['passed']]
        save(self.out / 'checks.json', {'checks': len(self.events), 'failed': failures})
        if failures:
            raise SystemExit(1)


def elapsed(start):
    return round((perf_counter_ns() - start) / 1e6, 6)
