"""Predict dispositions and positions from fixture labels before constructing either version."""


def positions(labels, left, right, old_pins, new_pins):
    before = {label: n for n, label in enumerate(left)}
    after = {label: n for n, label in enumerate(right)}
    result = []
    for key, label in enumerate(labels):
        replacement = None
        if label == "revision":
            kind, replacement = "replacement", "revision"
        elif label in ("text", "shorten-again"):
            # The old strategy keeps the full segment for "text" and takes a longer
            # prefix for "shorten-again". Each side keeps the full segment if pinned.
            both_whole = key in new_pins and (label == "text" or key in old_pins)
            kind, replacement = ("retention", None) if both_whole else ("replacement", "text")
        else:
            kind = label
        pins = (key in old_pins, key in new_pins) if replacement else (None, None)
        result.append((kind, replacement, before.get(key), after.get(key), *pins))
    return sorted(result, key=lambda row: (row[2] is None, row[3] if row[2] is None else row[2]))
