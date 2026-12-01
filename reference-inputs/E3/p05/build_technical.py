"""Index actual computer-device and software taxonomy terms for the compound namespace veto."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_types import ARCHIVE_SHA, descendants


def main(archive, dest):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA:
        raise ValueError("WordNet source differs")
    with tarfile.open(archive) as src:
        lines = src.extractfile("dict/data.noun").read().decode().splitlines()
        idx = src.extractfile("dict/index.noun").read().decode().splitlines()
    children = defaultdict(set)
    domains = defaultdict(set)
    for line in lines:
        if line[0].isspace():
            continue
        v = line.split("|", 1)[0].split()
        i = 4 + 2 * int(v[3], 16)
        for n in range(i + 1, i + 1 + 4 * int(v[i]), 4):
            if v[n] in ("@", "@i"):
                children[v[n + 1]].add(v[0])
            if v[n] == ";c":
                domains[v[n + 1]].add(v[0])
    entries = {v[0]: v[-int(v[2]):] for line in idx if not line[0].isspace() for v in [line.split()]}
    roots = [entries[w][0] for w in ("digital_computer", "computer_software", "computer_network",
                                      "computer_hardware", "computer_system")]
    closed = descendants(children, roots)
    for discipline in ("computer_science", "electronics"):
        closed.update(domains[entries[discipline][0]])
    terms = {word: choice for word, senses in entries.items() if word.isalpha()
             for choice in [next((s for s in senses[:2] if s in closed), None)] if choice}
    dest.write_text(json.dumps(terms, sort_keys=True, separators=(",", ":")), "utf8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
