"""Derive operating-function, place-head and premises-part evidence from WordNet 3.0."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys
import tarfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "e2"))
from build_wordnet import ARCHIVE_SHA, ROOTS


def descendants(children, roots):
    found = set(roots)
    pending = list(roots)
    while pending:
        for child in children[pending.pop()] - found:
            found.add(child)
            pending.append(child)
    return found


def build(archive):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA:
        raise ValueError("WordNet archive digest")
    with tarfile.open(archive) as source:
        data = source.extractfile("dict/data.noun").read().decode().splitlines()
        index = source.extractfile("dict/index.noun").read().decode().splitlines()
    children = defaultdict(set)
    classes = {}
    wholes = defaultdict(set)
    for line in data:
        if line[0].isspace():
            continue
        tokens = line.split("|", 1)[0].split()
        offset, lex = tokens[:2]
        classes[offset] = lex
        ptr = 4 + 2 * int(tokens[3], 16)
        for j in range(ptr + 1, ptr + 1 + 4 * int(tokens[ptr]), 4):
            if tokens[j] in ("@", "@i"):
                children[tokens[j + 1]].add(offset)
            if tokens[j] == "#p":
                wholes[offset].add(tokens[j + 1])
    premises = descendants(children, ["03953020", "04602044"])  # place of business / workplace
    locations = descendants(children, set(ROOTS) | {"02914991", "08633957"})  # complexes and ports of entry
    work = descendants(children, ["00575741", "01090446"])  # productive work / commerce
    result = {typ: {} for typ in ("function", "head", "part", "operating_place")}
    for line in index:
        if line[0].isspace():
            continue
        tokens = line.split()
        form = tokens[0]
        if not re.fullmatch("[a-z]+(?:_[a-z]+){0,3}", form):
            continue
        senses = tokens[-int(tokens[2]):]
        if senses[0] in locations and ("_" in form or len(senses) == 1):
            result["operating_place"][form.replace("_", " ")] = senses[0]
        if "_" in form:
            continue
        function = next((s for s in senses[:4] if s in work), None)
        head = next((s for s in senses[:3] if s in locations or classes[s] == "15"), None)
        whole = sorted(wholes[senses[0]] & premises)
        if function:
            result["function"][form] = function
        if head:
            result["head"][form] = head
        if whole:
            result["part"][form] = [senses[0], whole[0]]
    return result


if __name__ == "__main__":
    result = build(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(result, sort_keys=True, separators=(",", ":")), "utf8")
