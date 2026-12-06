"""Predict dispositions and positions from fixture labels before constructing either version."""


def positions(labels, left, right, pins):
    before = {label: n for n, label in enumerate(left)}
    after = {label: n for n, label in enumerate(right)}
    result = []
    for key, label in enumerate(labels):
        replacement = None
        if label == "revision":
            kind, replacement = "replacement", "revision"
        elif label in ("text", "shorten-again"):
            kind, replacement = ("retention", None) if key in pins else ("replacement", "text")
        else:
            kind = label
        result.append((kind, replacement, before.get(key), after.get(key)))
    return sorted(result, key=lambda row: (row[2] is None, row[3] if row[2] is None else row[2]))
