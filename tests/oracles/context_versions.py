"""Compare construction labels and original ordering, independently of package code."""


def positions(labels, left, right):
    before = {label: n for n, label in enumerate(left)}
    after = {label: n for n, label in enumerate(right)}
    return sorted(
        [(kind, before.get(key), after.get(key)) for key, kind in enumerate(labels)],
        key=lambda row: (row[1] is None, row[2] if row[1] is None else row[1]),
    )
