"""English synthetic scenarios labelled before ingestion or retrieval."""

from random import Random

S1 = (
    ("applicable policy and final finding", "supported", "positive", "conditional"),
    ("no answer for this pair", "unsupported", "absent", "blocked"),
    ("only superseded or withdrawn policy", "unsupported", "closed", "blocked"),
    ("contradictory current passages", "unsupported", "conflict", "blocked"),
    ("applicable negative final finding", "supported", "negative", "conditional"),
)
S2 = (
    ("original knowledge time", "ready", ("10", "7")),
    ("after late correction", "ready", ("10", "5")),
    ("explicit ambiguity", "awaiting_input", ()),
    ("two mapped stations", "blocked", ()),
    ("definition removed", "blocked", ("10", "5")),
    ("causal question without a finding", "blocked", ("10", "5")),
)


def policy_cases(seed):
    cases = list(S1)
    Random(seed).shuffle(cases)
    return cases
