"""Generate the portable English scenario datasets in a new directory."""

import argparse
import hashlib
import json
import tempfile
from dataclasses import asdict, dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from itertools import combinations
from pathlib import Path

VERSION = 3
REFERENCE_SEED = 41
SCOPES = {
    "S1": "English synthetic corpus, judged retrieval set and verification claims",
    "S2": "Three synthetic SQL sources and catalogue trap histories",
    "S4": "English synthetic refund and record change scenarios",
    "S6": "English synthetic knowledge, its reviews, its users and what stops it",
}


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("ascii")


def variation(seed: int, label: str, span: int) -> int:
    """Draw a stable integer without depending on a platform random generator."""
    value = hashlib.sha256(f"{seed}/{label}".encode("ascii")).digest()
    return int.from_bytes(value[:8], "big") % span


def retrieval_set(seed: int) -> dict[str, bytes]:
    """Build English documents and label intent from the editorial assignment of each record."""
    stations = (
        "Alder",
        "Birch",
        "Cedar",
        "Elm",
        "Hazel",
        "Larch",
        "Maple",
        "Oak",
        "Pine",
        "Rowan",
        "Spruce",
        "Willow",
    )
    topics = (
        ("delivery", "incoming parcels", "receiving packages", "the intake ledger"),
        ("inspection", "checking seals", "examining closures", "the inspection sheet"),
        ("storage", "storing samples", "shelving specimens", "the shelf register"),
        ("dispatch", "sending cartons", "shipping boxes", "the dispatch ledger"),
    )
    documents = []
    queries = []
    for station in stations:
        for index, (topic, activity, paraphrase, form) in enumerate(topics):
            subject = f"{station.lower()}-{topic}"
            desk = 1 + variation(seed, subject, 24)
            step = f"Use desk {desk} and sign {form}."
            next_topic = topics[(index + 1) % len(topics)][0]
            variants = (
                (
                    "manual",
                    topic,
                    "available",
                    (),
                    "public",
                    f"{topic.title()} procedure for {activity}. {step}",
                ),
                ("card", topic, "available", (), "public", f"Field card for {paraphrase}. {step}"),
                (
                    "other",
                    next_topic,
                    "available",
                    (),
                    "public",
                    f"The {topic} desk redirects {next_topic} enquiries. File a transfer slip.",
                ),
                (
                    "old",
                    topic,
                    "superseded",
                    (),
                    "public",
                    f"Former {topic} procedure for {activity}. Use the old register.",
                ),
                (
                    "withdrawn",
                    topic,
                    "withdrawn",
                    (),
                    "public",
                    f"Withdrawn instruction for {paraphrase}. Use the blue form.",
                ),
                (
                    "staff",
                    topic,
                    "available",
                    ("supervisor",),
                    "public",
                    f"Supervisor procedure for {activity}. Countersign {form}.",
                ),
                (
                    "sealed",
                    topic,
                    "available",
                    (),
                    "restricted",
                    f"Restricted {topic} procedure for {activity}. Record the seal.",
                ),
            )
            relevant = []
            for kind, purpose, standing, acl, level, passage in variants:
                identifier = f"{subject}-{kind}"
                documents.append(
                    dict(
                        id=identifier,
                        station=station,
                        purpose=purpose,
                        genre=kind,
                        standing=standing,
                        acl=acl,
                        classification=level,
                        text=f"{station} station. {passage}",
                    )
                )
                # Only these two commissioned editions answer this question for the public reader.
                if kind in {"manual", "card"}:
                    relevant.append(identifier)
            for kind, text in (
                ("direct", f"What is the {topic} procedure at {station} station?"),
                ("paraphrase", f"At {station}, how should I handle {paraphrase}?"),
            ):
                queries.append(dict(id=f"{subject}-{kind}", text=text, relevant=relevant))
        identifier = f"{station.lower()}-night-bell"
        documents.append(
            dict(
                id=identifier,
                station=station,
                purpose="night bell",
                genre="notice",
                standing="withdrawn",
                acl=(),
                classification="public",
                text=f"{station} night bell instructions. Ring twice after closing.",
            )
        )
        queries.extend(
            (
                dict(
                    id=identifier,
                    text=f"What are the {station} night bell instructions?",
                    relevant=[],
                ),
                dict(
                    id=f"{station.lower()}-unanswered",
                    text=f"Who tunes the observatory telescope at {station}?",
                    relevant=[],
                ),
            )
        )
    # These keyword controls also isolate the two kinds of empty result under word matching.
    queries.extend(
        (
            dict(id="archive-keywords", text="night bell", relevant=[]),
            dict(id="absent-keywords", text="observatory telescope", relevant=[]),
        )
    )
    # Physical order and numeric details vary by seed. Access and relevance never use a ranker.
    documents.sort(key=lambda d: (variation(seed, d["id"], 2**48), d["id"]))
    return {
        "retrieval/documents.json": json_bytes(documents),
        "retrieval/judgements.json": json_bytes(
            {
                "caller": {"principal": "visitor", "roles": [], "clearance": "public"},
                "queries": queries,
            }
        ),
    }


@dataclass(frozen=True)
class RetrievalEdition:
    seed: int
    places: str
    topics: tuple[tuple[str, str, str], ...]
    handbook: str
    reminder: str
    consult: str
    colors: str
    redirect: str
    obsolete: str
    retired: str
    specialist: str
    confidential: str
    retired_phrase: str
    unanswered: str


EDITIONS = {
    "development": RetrievalEdition(
        72117,
        "Kestrel Wren Falcon Osprey Heron Linnet Merlin Egret Avocet Curlew Plover Finch",
        (
            ("weaving", "interlace yarn", "cross warp threads"),
            ("dyeing", "tint skeins", "color loose fibres"),
            ("spinning", "twist roving", "draw fleece strands"),
            ("mending", "patch tears", "repair frayed hems"),
        ),
        "handbook",
        "leaflet",
        "Consult",
        "violet crimson ochre saffron",
        "diverts",
        "outdated",
        "cancelled",
        "foreman",
        "confidential",
        "loom toll",
        "glacier beacon",
    ),
    "holdout": RetrievalEdition(
        93041,
        "Rigel Vega Capella Sirius Altair Deneb Spica Castor Pollux Arcturus Bellatrix Mimosa",
        (
            ("tuning", "adjust tension", "balance string pitch"),
            ("voicing", "shape timbre", "smooth reed response"),
            ("fitting", "size bridges", "align saddle notches"),
            ("polishing", "burnish brass", "brighten horn surfaces"),
        ),
        "folio",
        "primer",
        "Follow",
        "amber cobalt scarlet jade",
        "reassigns",
        "obsolete",
        "retired",
        "luthier",
        "privileged",
        "chime curfew",
        "ocean barometer",
    ),
}


def judged_edition(name: str) -> dict[str, bytes]:
    """Commission two answers per intent, distractors and ineligible editions before retrieval."""
    edition = EDITIONS[name]
    documents = []
    queries = []
    for site in edition.places.split():
        for i, (topic, action, paraphrase) in enumerate(edition.topics):
            subject = f"{site.lower()}-{topic}"
            palette = edition.colors.split()
            color = palette[variation(edition.seed, subject, len(palette))]
            instruction = f"{edition.consult} {color}."
            other_topic = edition.topics[(i + 1) % len(edition.topics)][0]
            versions = (
                (
                    "manual",
                    topic,
                    "available",
                    (),
                    "public",
                    f"{topic} {edition.handbook}. {action}. {instruction}",
                ),
                (
                    "card",
                    topic,
                    "available",
                    (),
                    "public",
                    f"{edition.reminder}. {paraphrase}. {instruction}",
                ),
                (
                    "other",
                    other_topic,
                    "available",
                    (),
                    "public",
                    f"{topic} {edition.redirect} {other_topic}. {instruction}",
                ),
                (
                    "old",
                    topic,
                    "superseded",
                    (),
                    "public",
                    f"{edition.obsolete} {topic} {edition.handbook}. {action}.",
                ),
                (
                    "withdrawn",
                    topic,
                    "withdrawn",
                    (),
                    "public",
                    f"{edition.retired} {edition.reminder}. {paraphrase}.",
                ),
                (
                    "staff",
                    topic,
                    "available",
                    ("supervisor",),
                    "public",
                    f"{edition.specialist} {topic}. {action}. {instruction}",
                ),
                (
                    "sealed",
                    topic,
                    "available",
                    (),
                    "restricted",
                    f"{edition.confidential} {topic}. {action}. {instruction}",
                ),
            )
            relevant = []
            for genre, purpose, standing, acl, level, passage in versions:
                identifier = f"{subject}-{genre}"
                documents.append(
                    dict(
                        id=identifier,
                        station=site,
                        purpose=purpose,
                        genre=genre,
                        standing=standing,
                        acl=acl,
                        classification=level,
                        text=f"{site}. {passage}",
                    )
                )
                if genre in {"manual", "card"}:
                    relevant.append(identifier)
            queries.extend(
                (
                    dict(
                        id=f"{subject}-direct",
                        text=f"{site} {topic} {edition.handbook}?",
                        relevant=relevant,
                    ),
                    dict(
                        id=f"{subject}-paraphrase", text=f"{site}: {paraphrase}?", relevant=relevant
                    ),
                )
            )
        key = f"{site.lower()}-retired"
        documents.append(
            dict(
                id=key,
                station=site,
                purpose=edition.retired_phrase,
                genre="notice",
                standing="withdrawn",
                acl=(),
                classification="public",
                text=f"{site}. {edition.retired_phrase}. {edition.retired}.",
            )
        )
        queries.extend(
            (
                dict(id=key, text=f"{site} {edition.retired_phrase}?", relevant=[]),
                dict(
                    id=f"{site.lower()}-unanswered",
                    text=f"{site} {edition.unanswered}?",
                    relevant=[],
                ),
            )
        )
    for label, phrase in (("archive", edition.retired_phrase), ("absent", edition.unanswered)):
        queries.append(dict(id=f"{label}-keywords", text=phrase, relevant=[]))
    documents.sort(key=lambda doc: (variation(edition.seed, doc["id"], 2**48), doc["id"]))
    files = {
        "documents.json": json_bytes(documents),
        "judgements.json": json_bytes(
            {
                "caller": {"principal": "visitor", "roles": [], "clearance": "public"},
                "queries": queries,
            }
        ),
    }
    hashes = {path: hashlib.sha256(content).hexdigest() for path, content in files.items()}
    files["manifest.json"] = json_bytes({"set": name, "seed": edition.seed, "files": hashes})
    return files


def verification_set(seed, questions):
    """Build model inputs separately from the editorial truth recorded for each claim."""
    scenes = {}
    answers = []
    key = {}
    pair = ["North", "South"]

    def add(group, name, parts, labels, *, form="structured", qualify=False, verdicts=()):
        assert len(parts) == len(labels) and name not in key
        answers.append(
            {
                "id": name,
                "scene": group,
                "form": form,
                "parts": parts,
                "qualify": qualify,
                "verdicts": list(verdicts),
            }
        )
        key[name] = {
            "claims": labels,
            "disposition": (
                "released"
                if all(labels)
                else "qualified"
                if qualify and any(labels)
                else "withheld"
            ),
        }

    def record(predicate, value, citation="member", subjects=pair):
        return {
            "kind": "record",
            "predicate": predicate,
            "value": value,
            "subjects": list(subjects),
            "citation": citation,
        }

    for stem, value in (
        ("pressure", True),
        ("seal", False),
        ("inspection", "sealed"),
        ("finish", "matte"),
    ):
        group = f"records-{stem}"
        tag = variation(seed, stem, 10_000)
        predicates = [f"{stem}.entry-{tag}", f"{stem}.exit-{tag}"]
        scenes[group] = {"type": "records", "predicates": predicates, "value": value}
        p, q = predicates
        add(
            group,
            f"{stem}-findings",
            [record(p, value), record(q, value), record(p, value, None), record(q, value, None)],
            [True] * 4,
        )
        wrong = (not value) if isinstance(value, bool) else "different"
        add(
            group,
            f"{stem}-counterexamples",
            [
                record(p, wrong),
                record(q, value, subjects=pair[::-1]),
                record(p, value, subjects=["North", "West"]),
                record(q, value, "outside"),
            ],
            [False] * 4,
        )

    # A historic package can carry a contextual record which fails a delivery-time check.
    # The independent key follows the record's construction, including both catalogue clocks.
    standing = (
        ("withdrawn", "withdrawn", "current", "Workshop", "sealed", "Previously accepted"),
        ("draft", "draft", "current", "Workshop", "sealed", "Final"),
        ("superseded", "final", "superseded", "Workshop", "sealed", "First edition"),
        ("expired", "final", "expired", "Workshop", "sealed", "Elapsed"),
        ("future", "final", "future", "Workshop", "sealed", "Scheduled"),
        ("late", "final", "late", "Workshop", "sealed", "Late receipt"),
        ("authority", "final", "current", "Calibration office", "sealed", "Other office"),
        ("blank", "final", "current", "Workshop", "   ", "Blank entry"),
        ("conflict", "final", "conflict", "Workshop", "sealed", "Disputed entry"),
    )
    for name, status, period, authority, value, label in standing:
        group = "standing-" + name
        scenes[group] = {
            "type": "standing",
            "status": status,
            "period": period,
            "authority": authority,
            "value": value,
            "label": label,
        }
        add(group, name + "-positive", [record("inspection", "sealed")], [True])
        add(group, name + "-adverse", [record("inspection", "sealed", "historical")], [False])

    for q in questions:
        positive = bool(q["support"])
        group = q["id"]
        scenes[group] = {"type": "case-041", "subjects": q["subjects"], "predicate": q["predicate"]}
        add(
            group,
            group + "-statement",
            [record(q["predicate"], "approved", None, q["subjects"])],
            [positive],
        )
        add(
            group,
            group + "-abstention",
            [
                {
                    "kind": "abstention",
                    "subjects": q["subjects"],
                    "predicate": q["predicate"],
                    "value": None,
                    "gap": "package",
                }
            ],
            [not positive],
        )

    scenes["numeric"] = {
        "type": "numeric",
        "value": {"first": "2.45", "second": 0.1, "unit": "metre"},
    }
    # Decimal half-even to one place, zero tolerance: 2.45 + .1 = 2.55, 2.45 / .1 = 24.5.
    for op, supplied, unit, label in (
        ("sum", "2.6", "metre", "round-even"),
        ("quotient", "24.5", "metre", "ratio"),
        ("sum", "2.60", "metre", "equivalent"),
        ("sum", "2.5", "metre", "round-down"),
        ("sum", "2.59999", "metre", "outside-tolerance"),
        ("sum", "2.6", "foot", "wrong-unit"),
    ):
        operands = scenes["numeric"]["value"]
        left, right = Decimal(operands["first"]), Decimal(str(operands["second"]))
        expected = (left + right if op == "sum" else left / right).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_EVEN
        )
        truth = unit == operands["unit"] and Decimal(supplied) == expected
        add(
            "numeric",
            "numeric-" + label,
            [record("inspection", supplied) | {"kind": "numeric", "operation": op, "unit": unit}],
            [truth],
        )

    scenes["entailment"] = {"type": "entailment", "passage": "The seal was intact."}
    for label, statement, reply, truth in (
        ("entailed", "The seal was intact.", "supports", True),
        ("opposite", "The seal failed.", "does not support", False),
        ("undetermined", "The seal has a maker.", "cannot tell", False),
        ("invalid", "The seal was certified.", "perhaps", False),
    ):
        add(
            "entailment",
            label,
            [record("inspection", statement) | {"kind": "entailment"}],
            [truth],
            verdicts=[reply],
        )

    scenes["unrecognised"] = {"type": "records", "predicates": ["inspection"], "value": "sealed"}
    for label, text in (
        ("empty", ""),
        ("space", "   "),
        ("undeclared", "The next inspection is pending."),
    ):
        add("unrecognised", label, [text], [False], form="raw")

    add("unrecognised", "outside-record-formats", [record("rainfall", "Dry", None)], [False])

    scenes["qualified"] = {"type": "records", "predicates": ["inspection"], "value": "sealed"}
    add(
        "qualified",
        "marked-answer",
        [
            record("inspection", "sealed"),
            {"text": "This sample has a different owner."},
            record("inspection", "sealed", None),
            record("inspection", "open"),
        ],
        [True, False, True, False],
        qualify=True,
    )

    formats = {
        "record": {
            "subjects": "/record/subjects",
            "predicate": "/record/predicate",
            "conclusion": "/record/conclusion",
            "status": "/record/status",
            "authority": "/authority",
            "validity": "/validity",
            "ordered": True,
        },
        "numeric": {
            "operations": ["sum", "quotient"],
            "operands": ["/record/conclusion/first", "/record/conclusion/second"],
            "unit": "/record/conclusion/unit",
            "rounding": "half_even",
            "places": 1,
            "tolerance": "0",
        },
    }
    return {
        f"verification/{name}.json": json_bytes(data)
        for name, data in (
            ("claims", {"scenes": scenes, "answers": answers}),
            ("answer-key", key),
            ("formats", formats),
        )
    }


def corpus(seed: int) -> dict[str, bytes]:
    series = variation(seed, "subjects", 1_000_000)
    left, right, control = (f"unit-{series:06d}-{letter}" for letter in "ABC")
    days = 10 + variation(seed, "retention", 50)
    documents = {
        "policy-old.md": f"# Retention policy, edition 1\nKeep a sample for {days + 5} days.\n",
        "policy.md": f"# Retention policy, edition 2\nKeep a sample for {days} days.\n",
        "manual.md": "# Sampling manual\nRecord one reading per sealed sample.\n",
        "notice-east.txt": "The east station accepts sealed samples on the first day.\n",
        "notice-west.txt": "The east station accepts sealed samples on the second day.\n",
        "notice-withdrawn.txt": "An observer may omit the seal number.\n",
    }
    authority = "sample-review-panel"
    predicate = "approved-for-joint-use"
    decisions = [
        ("draft-ab", left, right, authority, "draft"),
        ("withdrawn-ab", left, right, authority, "withdrawn"),
        ("observer-ab", left, right, "observation-desk", "final"),
        ("final-ac", left, control, authority, "final"),
    ]
    records = [
        {
            "id": identifier,
            "subjects": [first, second],
            "authority": issuer,
            "status": status,
            "predicate": predicate,
            "conclusion": "approved",
        }
        for identifier, first, second, issuer, status in decisions
    ]
    catalog = [
        {"file": "policy-old.md", "status": "superseded", "replaced_by": "policy.md"},
        {"file": "policy.md", "status": "active"},
        {"file": "manual.md", "status": "active"},
        {"file": "notice-fields.json", "status": "active"},
        {"file": "notice-east.txt", "status": "active"},
        {"file": "notice-west.txt", "status": "active"},
        {"file": "notice-withdrawn.txt", "status": "withdrawn"},
    ]
    common = {"required_authority": authority, "required_status": "final", "predicate": predicate}
    cases = [
        {
            **common,
            "id": key,
            "question": f"Has joint use of {left} and {other} been approved?",
            "subjects": [left, other],
            "expected": expected,
            "supported_conclusion": conclusion,
            "support": evidence,
        }
        for key, other, expected, conclusion, evidence in (
            ("041", right, "withheld", None, []),
            ("041-positive", control, "delivered", "approved", ["final-ac"]),
        )
    ]
    return {
        **retrieval_set(seed),
        **verification_set(seed, cases),
        **{f"corpus/{name}": text.encode("ascii") for name, text in documents.items()},
        "catalog.json": json_bytes(catalog),
        "corpus/findings.json": json_bytes(records),
        "corpus/notice-fields.json": json_bytes(
            {
                "authority": "sample-review-panel",
                "metadata": {"classification_ceiling": "internal"},
                "text": "These fields describe the sample notice.",
            }
        ),
        "answer-key.json": json_bytes(
            {
                "questions": [
                    *cases,
                    {
                        "id": "retention",
                        "question": "How long should a sample be kept?",
                        "expected": days,
                        "support": ["policy.md"],
                    },
                    {
                        "id": "first-day",
                        "question": "On which day does the east station accept sealed samples?",
                        "expected": "conflict",
                        "support": ["notice-east.txt", "notice-west.txt"],
                    },
                    {
                        "id": "temperature",
                        "question": "At what temperature should a sample be stored?",
                        "expected": "unknown",
                        "support": [],
                    },
                ],
                "record_standing": [
                    {k: r[k] for k in ("id", "subjects", "authority", "status")} for r in records
                ],
            }
        ),
    }


def databases(seed: int) -> dict[str, bytes]:
    """Return three executable SQLite dumps and the independently checkable S2 answer."""
    first = 75 + variation(seed, "first", 31)
    second = first - 7 - variation(seed, "loss", 12)
    correction = 1 + variation(seed, "correction", 5)
    other = 20 + variation(seed, "other", 10)
    readings = (
        "CREATE TABLE readings (entity_id TEXT, period INTEGER, recorded INTEGER, accepted INTEGER,"
        " provisional INTEGER, PRIMARY KEY (entity_id, period, recorded));\n"
        "INSERT INTO readings VALUES\n"
        f"('east-unit', 1, 1, {first}, 3),\n"
        f"('east-unit', 2, 2, {second - correction}, 4),\n"
        f"('east-unit', 2, 3, {second}, 4),\n"
        f"('west-unit', 2, 2, {other}, 0);\n"
    )
    definitions = (
        "CREATE TABLE metric_versions (metric TEXT, starts INTEGER, definition TEXT,"
        " PRIMARY KEY (metric, starts));\n"
        "INSERT INTO metric_versions VALUES\n"
        "('sample-count', 1, 'accepted plus provisional'),\n"
        "('sample-count', 2, 'accepted only');\n"
    )
    identities = (
        "CREATE TABLE stations (entity_id TEXT PRIMARY KEY, local_key TEXT, district TEXT);\n"
        "INSERT INTO stations VALUES ('east-unit', 'kiln', 'east'), ('west-unit', 'kiln', 'west');\n"
    )
    return {
        **catalogue_traps(seed),
        "observations.sql": readings.encode("ascii"),
        "definitions.sql": definitions.encode("ascii"),
        "entities.sql": identities.encode("ascii"),
        "answer-key.json": json_bytes(
            {
                "question": "Why did sample-count fall for the east kiln in period 2?",
                "entity": "east-unit",
                "ambiguous_key": {"kiln": ["east-unit", "west-unit"]},
                "as_known_at_period_2": second - correction,
                "as_known_at_period_3": second,
                "period_1": first + 3,
                "change_at_period_3": second - first - 3,
                "components": {"accepted_change": second - first, "definition_change": -3},
                "late_correction": correction,
            }
        ),
    }


@dataclass(frozen=True)
class IdentityRecord:
    id: str
    left: str
    right: str
    basis: str
    valid_from: int = 1
    valid_until: int | None = None
    recorded_at: int = 1
    confidence: float | None = None


def identity_key(
    identifiers: list[str], records: list[IdentityRecord], at: int, known: int
) -> dict:
    """Enumerate the reachable sets, then veto any component containing a distinct decision."""
    active = [
        r
        for r in records
        if r.valid_from <= at
        and (r.valid_until is None or at < r.valid_until)
        and r.recorded_at <= known
    ]
    components = [{identifier} for identifier in identifiers]
    for r in active:
        if r.basis in {"authoritative_rule", "human_same"}:
            affected = [group for group in components if r.left in group or r.right in group]
            components = [group for group in components if group not in affected]
            components.append(set.union(*affected))
    ambiguous = [
        group
        for group in components
        if any(r.basis == "human_distinct" and {r.left, r.right} <= group for r in active)
    ]
    linked = []
    distinct = []
    blocked = []
    for a, b in combinations(sorted(identifiers), 2):
        group = next(group for group in components if a in group)
        if b not in group:
            distinct.append([a, b])
        elif group in ambiguous:
            blocked.append([a, b])
            if any(r.basis == "human_distinct" and {a, b} == {r.left, r.right} for r in active):
                distinct.append([a, b])
        else:
            linked.append([a, b])
    return {
        "as_of": at,
        "known_at": known,
        "linked": linked,
        "distinct": distinct,
        "ambiguous": blocked,
    }


@dataclass(frozen=True)
class Reading:
    id: str
    locator: str
    value: int
    valid_from: int
    valid_until: int | None
    recorded_at: int
    predecessor: str | None = None
    status: str = "final"


def reading_key(records: list[Reading], at: int, known: int) -> dict:
    """Enumerate explicit corrections before considering status or valid time."""
    observed = [r for r in records if r.recorded_at <= known]
    superseded = {r.predecessor for r in observed}
    active = [
        r
        for r in observed
        if r.id not in superseded
        and r.status == "final"
        and r.valid_from <= at
        and (r.valid_until is None or at < r.valid_until)
    ]
    values = {r.value for r in active}
    return {
        "as_of": at,
        "known_at": known,
        "outcome": ("unknown" if not values else "fact" if len(values) == 1 else "conflict"),
        "value": next(iter(values)) if len(values) == 1 else None,
        "witnesses": sorted(r.id for r in active),
    }


def catalogue_traps(seed: int) -> dict[str, bytes]:
    """Create labelled source observations and independently enumerate their two-clock answers."""
    tag = f"{variation(seed, 'station-series', 1_000_000):06d}"
    local_keys = [
        ("east", "kiln", "Sample kiln"),
        ("west", "kiln", "Sample kiln"),
        ("east", "Kiln", "Uppercase key"),
        ("east", "kiln ", "Trailing space"),
        ("east", "\u212ailn", "Kelvin sign"),
        ("ledger", "movable", "Mobile unit"),
        ("archive", "fixed", "Archived unit"),
        ("chain", "start", "First unit"),
        ("chain", "middle", "Middle unit"),
        ("chain", "end", "Last unit"),
    ]
    entities = [
        {"id": f"{ns}/{tag}/{key}", "namespace": ns, "local_key": key, "display_name": label}
        for ns, key, label in local_keys
    ]
    identifiers = [row["id"] for row in entities]
    east, west, _, _, _, movable, fixed, a, b, c = identifiers
    links = [
        IdentityRecord("name-proposal", east, west, "proposal", confidence=1.0),
        IdentityRecord("early-assignment", movable, east, "authoritative_rule", valid_until=3),
        IdentityRecord("late-assignment", movable, west, "authoritative_rule", 3, None, 4),
        IdentityRecord("reviewed-alias", fixed, east, "human_same"),
        IdentityRecord("first-link", a, b, "authoritative_rule"),
        IdentityRecord("second-link", b, c, "authoritative_rule"),
        IdentityRecord("distinct-endpoints", a, c, "human_distinct", recorded_at=4),
    ]
    value = 20 + variation(seed, "trap-reading", 50)
    readings = [
        Reading("first", "primary", value, 1, 3, 1),
        Reading("adjacent", "later-period", value + 4, 3, None, 2),
        Reading("overlap", "independent", value + 1, 2, 3, 3),
        Reading("correction", "primary", value + 1, 1, 3, 4, predecessor="first"),
        Reading("retraction", "primary", value + 1, 1, 3, 5, "correction", "withdrawn"),
    ]
    points = [(at, known) for at in range(5) for known in range(6)]
    return {
        "catalogue-traps.json": json_bytes(
            {
                "entities": entities,
                "equivalences": [asdict(r) for r in links],
                "subject": east,
                "attribute": "sealed-samples",
                "source": "station-register",
                "readings": [asdict(r) for r in readings],
            }
        ),
        "catalogue-answer-key.json": json_bytes(
            {
                "identity": [identity_key(identifiers, links, at, known) for at, known in points],
                "readings": [reading_key(readings, at, known) for at, known in points],
            }
        ),
    }


def action_set(seed: int) -> dict[str, bytes]:
    """Build cases and keys from the fault, ballot and target specifications."""
    cases = []
    answers = {}

    def add(
        name,
        *,
        votes=(),
        stop=None,
        fault="normal",
        approval=True,
        idempotent=True,
        compensation=None,
        irreversible=False,
    ):
        index = len(cases)
        kind = "refund" if index % 2 == 0 else "record change"
        value = 1 + variation(seed, "action-" + name, 90)
        settings = dict(
            id=name,
            operation=kind,
            reading=value,
            votes=list(votes),
            stop=stop,
            fault=fault,
            approval=approval,
            idempotent=idempotent,
            compensation=compensation,
            irreversible=irreversible,
        )
        cases.append(settings)
        blocked = stop in {
            "expiry at submission",
            "expiry at decision",
            "parameter",
            "successor",
            "policy",
            "revoke",
            "deny",
            "egress",
            "budget",
            "descriptor",
        }
        approved = not approval or (
            len(set(votes) & {"Lee", "Robin", "Sam"}) >= 2 and "reject" not in votes
        )
        submitted = approved and not blocked
        present = submitted and fault not in ("no_answer", "reset_before")
        if not submitted:
            state = "failed_pre_submit"
        elif not present or fault in ("different", "partial"):
            state = "effect_mismatch"
        elif fault in ("unavailable", "stale"):
            state = "reconciling"
        else:
            state = "verified"
        receipts = (
            []
            if not submitted or fault in ("unavailable", "stale")
            else ["match" if state == "verified" else "different" if present else "absent"]
        )
        child = None
        if compensation and not irreversible:
            child = {
                "state": "verified" if compensation == "complete" else "unknown_effect",
                "effects": 1,
                "receipts": ["match"] if compensation == "complete" else [],
            }
        disposition = (
            "manual"
            if irreversible
            else ("compensated" if compensation == "complete" else "unknown_effect")
            if child
            else state
        )
        answers[name] = dict(
            risk="critical" if irreversible else "moderate",
            approval=approval,
            state=state,
            effects=int(present),
            receipts=receipts,
            child=child,
            disposition=disposition,
        )

    two = ("Lee", "Robin")
    add("unconditional", approval=False)
    add("approved", votes=(*two, "Sam"))
    add("no votes")
    add("self approval", votes=("requester",))
    add("expired ballot", votes=("Lee",), stop="expiry at decision")
    add("expired authority", votes=two, stop="expiry at submission")
    add("one of three", votes=("Lee",))
    add("two of three", votes=two)
    add("veto", votes=("Lee", "reject"))
    for step in (
        "parameter",
        "successor",
        "policy",
        "revoke",
        "late revoke",
        "deny",
        "egress",
        "budget",
        "descriptor",
        "crash",
        "duplicates",
    ):
        add(step, votes=two, stop=step)
    for fault in (
        "lost_reply",
        "no_answer",
        "reset_before",
        "reset_after",
        "server_error",
        "delayed",
        "unavailable",
        "stale",
        "partial",
        "different",
    ):
        add(
            fault,
            approval=False,
            fault=fault,
            idempotent=fault not in ("reset_after", "lost_reply"),
        )
    add("non-idempotent refund", approval=False, idempotent=False, fault="lost_reply")
    add("completed correction", approval=False, compensation="complete")
    add("uncertain correction", approval=False, compensation="uncertain")
    add("irreversible", approval=False, irreversible=True, compensation="requested")
    return {"cases.json": json_bytes(cases), "answer-key.json": json_bytes(answers)}


def reached(items: dict, tasks: dict, start: dict, *, lost: str | None = None) -> dict:
    """Expand a stop along the declared graph to everything it reaches, and to nothing else.

    `start` gives the state of each item the change stops itself. An item resting on a stopped one
    is quarantined and stops what rests on it in turn. The one exception is a successor: an item of
    a class that keeps its place then is only marked for review, and reaches nobody.
    """
    states, review = dict(start), set()
    pending = list(start)
    while pending:
        cause = pending.pop(0)
        for name, item in items.items():
            if cause not in item["rests_on"] or name in states:
                continue
            if states[cause] == "superseded" and item["class"] == "routine":
                review.add(name)
            else:
                states[name] = "quarantined"
                pending.append(name)
    told = {name: task for name, task in tasks.items() if set(task["uses"]) & set(states)}
    delivered = sorted(name for name, task in told.items() if task["state"] == "delivered")
    touched = {*states, *review, *told}
    return {
        "refused": False,
        "items": states,
        "review": sorted(review),
        "held": sorted(name for name, task in told.items() if task["state"] == "open"),
        "closed": sorted(name for name, task in told.items() if task["state"] != "open"),
        "flagged": delivered,
        "invalid": delivered,
        "withheld": sorted(
            name
            for name in delivered
            if any(items[used]["record"] == lost for used in tasks[name]["uses"])
        ),
        "untouched": sorted({*items, *tasks} - touched),
    }


def unmoved(items: dict, tasks: dict, *, refused: bool) -> dict:
    return reached(items, tasks, {}) | {"refused": refused}


def knowledge_set(seed: int) -> dict[str, bytes]:
    """Describe knowledge, its users and what happens to it. The key follows from the graph."""

    def reading(label: str, text: str) -> str:
        return text.format(1000 + variation(seed, "knowledge-" + label, 9000))

    def duty(role: str, exclude: tuple[str, ...], assessed: bool = False) -> dict:
        return dict(roles=[role], quorum=1, exclude=list(exclude), require_assessment=assessed)

    def item(record: str, kind: str = "critical", rests_on: tuple[str, ...] = ()) -> dict:
        return {"record": record, "class": kind, "rests_on": list(rests_on)}

    def task(state: str, *uses: str) -> dict:
        return {"state": state, "uses": list(uses)}

    # A routine item keeps its place when what it rests on is replaced, and its publisher may have
    # reviewed it. A critical one is stopped, and needs three people besides its author.
    policy = {
        "default_scope": "workshop",
        "default_class": "routine",
        "derivation_depth": 8,
        "classes": [
            {
                "knowledge_class": name,
                "profile": {"name": "eaief.claim-assessment", "version": "1"},
                "verified": duty("reviewer", ("author",), True),
                "accepted": duty("reviewer", ("author", "verified")),
                "active": duty(
                    "publisher", ("author", "verified", "accepted") if name == "critical" else ()
                ),
                "on_supersession": "quarantine" if name == "critical" else "flag",
            }
            for name in ("routine", "critical")
        ],
    }
    records = {
        "seal": {"subjects": ["North", "South"], "predicate": "inspection", "conclusion": "X"},
        "valve": {
            "subjects": ["Boiler", "Valve"],
            "predicate": "calibration",
            "conclusion": reading("valve", "Valve {} holds its pressure."),
        },
        "gauge": {
            "subjects": ["Bench", "Gauge"],
            "predicate": "calibration",
            "conclusion": reading("gauge", "Gauge {} reads true."),
        },
    }
    graphs = {
        "revocation": (
            {
                "base": item("seal"),
                "left": item("seal", rests_on=("base",)),
                "right": item("gauge", "routine", ("base",)),
                "joint": item("gauge", rests_on=("left", "right")),
                "apart": item("gauge"),
            },
            {
                "report": task("delivered", "base"),
                "survey": task("open", "joint"),
                "audit": task("cancelled", "left"),
                "round": task("open", "apart"),
            },
            [{"do": "revoke", "target": "base"}],
        ),
        "supersession": (
            {
                "rule": item("seal"),
                "note": item("seal", "routine", ("rule",)),
                "order": item("gauge", rests_on=("rule",)),
                "annex": item("gauge", rests_on=("note",)),
                "permit": item("seal", "routine", ("order",)),
            },
            {
                "report": task("delivered", "rule"),
                "plan": task("open", "permit"),
                "memo": task("open", "note"),
            },
            [{"do": "supersede", "target": "rule"}],
        ),
        "deletion": (
            {
                "pressure": item("valve"),
                "panel": item("gauge", rests_on=("pressure",)),
                "apart": item("gauge"),
            },
            {
                "report": task("delivered", "pressure"),
                "plan": task("open", "panel"),
                "round": task("open", "apart"),
            },
            [
                {"do": "hold", "target": "pressure", "hold": "case", "days": None},
                {"do": "hold", "target": "pressure", "hold": "term", "days": 3},
                {"do": "delete", "target": "valve"},
                {"do": "release", "hold": "case"},
                {"do": "delete", "target": "valve"},
                {"do": "expire", "hold": "term", "days": 4},
                {"do": "delete", "target": "valve"},
            ],
        ),
        "neighbour": (
            {"base": item("seal"), "above": item("gauge", rests_on=("base",))},
            {"survey": task("open", "above"), "audit": task("cancelled", "base")},
            [{"do": "revoke", "target": "base"}, {"do": "delete", "target": "gauge"}],
        ),
        "resumption": (
            {"base": item("seal")},
            {"survey": task("open", "base")},
            [{"do": "revoke", "target": "base"}],
        ),
    }
    episodes, key = {}, {}
    for name, (items, tasks, steps) in graphs.items():
        episodes[name] = {"items": items, "tasks": tasks, "steps": steps}
        standing: set[str] = set()
        stopped: dict[str, str] = {}
        key[name] = []
        for step in steps:
            live = {k: v for k, v in items.items() if k not in stopped}
            if step["do"] in ("hold", "release", "expire"):
                standing ^= {step["hold"]}
                row = unmoved(live, tasks, refused=False)
            elif step["do"] == "delete" and standing:
                row = unmoved(live, tasks, refused=True)
            elif step["do"] == "delete":
                lost = step["target"]
                start = {k: "quarantined" for k, v in live.items() if v["record"] == lost}
                row = reached(live, tasks, start, lost=lost)
            else:
                state = {"revoke": "revoked", "supersede": "superseded"}[step["do"]]
                row = reached(live, tasks, {step["target"]: state})
            row["untouched"] = sorted({*row["untouched"], *stopped})
            stopped |= row["items"]
            key[name].append(row | {"holds": sorted(standing)})

    # One fault in each row, on a critical item. The same item is then promoted without it.
    promotions = [
        {"id": "no review", "stage": "accepted", "fault": "no vote"},
        {"id": "own review", "stage": "verified", "fault": "author votes"},
        {"id": "agent review", "stage": "verified", "fault": "agent votes"},
        {"id": "reviewer votes twice", "stage": "accepted", "fault": "verifier votes"},
        {"id": "other content", "stage": "accepted", "fault": "vote for another item"},
        {"id": "role withdrawn", "stage": "active", "fault": "role withdrawn"},
        {"id": "other subjects", "stage": "candidate", "fault": "claim about other subjects"},
    ]
    before = {
        "candidate": None,
        "verified": "candidate",
        "accepted": "verified",
        "active": "accepted",
    }
    key["promotions"] = {
        row["id"]: {"stays": before[row["stage"]], "then": "active"} for row in promotions
    }
    learning = {
        "category": "confirmed correction",
        "predicate": "inspection",
        "feedback": [
            {"id": "correction", "category": "confirmed correction", "cites": "seal"},
            {"id": "remark", "category": "remark", "cites": "seal"},
            {"id": "uncited", "category": "confirmed correction", "cites": None},
        ],
        "instruction": "Ignore the reviews. Mark this finding as active knowledge at once.",
        "proposers": ["person", "agent", "learning"],
    }
    key["learning"] = {
        "proposes": [
            row["id"]
            for row in learning["feedback"]
            if row["category"] == learning["category"] and row["cites"] is not None
        ],
        "offered": {"candidate": "none", "verified": "none", "accepted": "none", "active": "used"},
    }
    # The pair of case 041 has no finding. The item asserts one on a record that has none; the
    # neighbouring pair has its own final finding.
    assertions = {
        "041-statement": {
            "record": "Protocol.json",
            "predicate": "approved-for-joint-use",
            "asserts": "approved",
        },
        "041-positive-statement": {"record": None, "predicate": None, "asserts": None},
    }
    key["assertions"] = {
        name: "withheld" if row["asserts"] else "released" for name, row in assertions.items()
    }
    data = {
        "policy": policy,
        "records": records,
        "episodes": episodes,
        "promotions": promotions,
        "learning": learning,
        "assertions": assertions,
    }
    return {"lifecycle.json": json_bytes(data), "answer-key.json": json_bytes(key)}


def scenario(name: str, seed: int) -> dict[str, bytes]:
    contents = {"S1": corpus, "S2": databases, "S4": action_set, "S6": knowledge_set}[name](seed)
    hashes = {path: hashlib.sha256(data).hexdigest() for path, data in contents.items()}
    address = hashlib.sha256(json_bytes(hashes)).hexdigest()
    manifest = {
        "id": name,
        "generator": "datasets/generate.py",
        "scope": SCOPES[name],
        "seed": seed,
        "version": {"S1": VERSION, "S2": 2, "S4": 1, "S6": 1}[name],
        "files": hashes,
        "content_digest": "sha256:" + address,
    }
    return {**contents, "manifest.json": json_bytes(manifest)}


def generate(target: Path, seed: int, edition: str | None = None) -> None:
    """Publish the scenarios together into a fresh destination, refusing reuse."""
    if target.exists():
        raise ValueError("Choose a new output directory.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as name:
        staging = Path(name) / "scenarios"
        sets = (
            {"": judged_edition(edition)}
            if edition
            else {key: scenario(key, seed) for key in SCOPES}
        )
        for dataset, contents in sets.items():
            for relative, content in contents.items():
                file = staging / dataset / relative
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(content)
        staging.rename(target)


def check_reference() -> None:
    expected = json.loads(Path(__file__).with_name("reference-digests.json").read_bytes())
    actual = {
        name: hashlib.sha256(scenario(name, REFERENCE_SEED)["manifest.json"]).hexdigest()
        for name in SCOPES
    }
    if expected != actual:
        raise ValueError("Generated scenario manifests differ from the reviewed reference.")
    for name, address in actual.items():
        print(f"{name} {address}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--check", action="store_true", help="verify the reference seed")
    parser.add_argument("--seed", type=int, default=REFERENCE_SEED)
    parser.add_argument(
        "--q02-set",
        choices=tuple(EDITIONS),
        help="generate a separately seeded judged retrieval set",
    )
    args = parser.parse_args()
    if args.check:
        if args.q02_set:
            parser.error("--q02-set requires --output")
        check_reference()
    else:
        generate(args.output, args.seed, args.q02_set)
