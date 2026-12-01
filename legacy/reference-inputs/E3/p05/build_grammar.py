"""Lookup lexical parts of speech for the left-hand side of a canonical ID operator."""
import json
from pathlib import Path
import sys
import tarfile
import hashlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_types import ARCHIVE_SHA

archive = Path(sys.argv[1])
assert hashlib.sha256(archive.read_bytes()).hexdigest() == ARCHIVE_SHA
with tarfile.open(archive) as z:
    def words(pos):
        return {l.split()[0].lower() for l in z.extractfile("dict/index."+pos).read().decode().splitlines()
                if not l[0].isspace() and l.split()[0].isalpha()}
    noun, verb, adj, adv = [words(s) for s in ("noun", "verb", "adj", "adv")]
    data = {"verb_only": sorted(verb - noun), "adjective":sorted(adj - noun), "adverb":sorted(adv - noun)}
Path(sys.argv[2]).write_text(json.dumps(data,separators=(",",":")), "utf8")
