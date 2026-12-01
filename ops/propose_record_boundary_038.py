"""Build the isolated source-boundary proposal from the literal 035 product member."""
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study_source_locator_037 import ZIP, MEMBER, trial

AREA = trial.BASE / "remediation-038/record-boundary"


def build():
    with ZipFile(ZIP) as z:
        source = z.read(MEMBER).decode()
    helper = r'''def _record_limits(text):
    limits = []
    for number, line in enumerate(text.split("\n"), 1):
        starts = [p for p in (line.find("{"), line.find("[")) if p >= 0]
        if not starts:
            continue
        start = min(starts)
        if start and not line[start - 1].isspace():
            continue
        try:
            value = json.loads(line[start:])
        except json.JSONDecodeError as exc:
            limits.append(f"line {number}: JSON unreadable at character {start + exc.pos + 1}")
            continue
        except RecursionError:
            limits.append(f"line {number}: JSON nesting exceeds parser capacity")
            continue
        todo = [("", value)]
        paths = []
        while todo:
            path, node = todo.pop()
            if node is None:
                paths.append(path)
            elif isinstance(node, dict):
                for key, child in reversed(node.items()):
                    todo.append((path + "/" + key.replace("~", "~0").replace("/", "~1"), child))
            elif isinstance(node, list):
                todo.extend((path + "/" + str(i), node[i]) for i in range(len(node) - 1, -1, -1))
        if paths:
            limits.append(f"line {number}: explicitly null at " + _quote(paths))
    return "; ".join(limits)


'''
    # The ordinary rendition, source line order and locator fields all remain verbatim.
    edits = [
        ("def _multiline_records(records, sectioned):", helper + "def _multiline_records(records, sectioned, limits):"),
        ('            body = record.pop("text")', '            body = record.pop("text")\n            notes = _record_limits(body) if limits and not sectioned else ""'),
        ('safe += "\\nSource attributes: " + _quote(record)', 'safe += "\\nSource attributes: " + _quote(record)\n                if notes:\n                    safe += "\\nSource limits: " + notes'),
        ("expand=True, sectioned=False):", "expand=True, sectioned=False, limits=False):"),
        ("_multiline_records(records, sectioned)\n", "_multiline_records(records, sectioned, limits)\n"),
        ("    if full_count <= available:\n        return full, info", '''    if full_count <= available:
        annotated = choice_prompt(question, records, options, limits=True)
        if annotated != full:
            count = len(tokenize(annotated))
            if count <= available:
                return annotated, dict(info, layout="source_limits", source_limits_tokens=count)
        return full, info''')]
    for old, new in edits:
        assert source.count(old) == 1, old
        source = source.replace(old, new)
    staged = AREA / "candidate-choices.py"
    AREA.mkdir(parents=True, exist_ok=True)
    if not staged.exists():
        staged.write_bytes(source.encode())
    assert staged.read_bytes() == source.encode()
    return staged


if __name__ == "__main__":
    print(build())
