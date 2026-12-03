"""Lexical candidate selection and live object visibility in one database statement."""

import json
import re
from collections import Counter
from hashlib import sha256
from typing import Literal

from sqlalchemy import Boolean, ColumnElement, literal_column

from eaief.kernel.errors import InvalidValue
from eaief.model import SearchQuery
from eaief.model.object_access import Audience
from eaief.ports.index_storage import validate_query


def words(text: str) -> list[str]:
    """Return Unicode word tokens, independent of locale and database collation."""
    return re.findall(r"[^\W_]+", text.casefold())


def lexemes(terms: set[str]) -> list[str]:
    """Encode words as literal, bounded native lexemes on both database parsers."""
    return sorted("w" + sha256(word.encode("utf-8")).hexdigest() for word in terms)


def score(terms: set[str], body: str) -> float:
    """Sum saturated within-segment term frequencies and normalize by the query size."""
    counts = Counter(words(body))
    return sum(counts[t] / (1 + counts[t]) for t in sorted(terms)) / len(terms)


def lexical_statement(
    postgres: bool, view: Audience, query: SearchQuery, terms: set[str], *, vector: bool = False
) -> tuple[str, dict[str, object]]:
    """Join native matches to their indexed and head revisions before exposing any candidate."""
    validate_query(query)
    assert query.as_of is not None
    params: dict[str, object] = {
        "tenant": view.caller.tenant,
        "at": query.as_of.replace(tzinfo=None).isoformat(timespec="microseconds"),
        "history": query.history,
        "terms": (" | " if postgres else " OR ").join(lexemes(terms)),
    }

    def field(document: str, *path: str, array: bool = False) -> str:
        # All document and path names come from this module. All caller values are binds.
        if postgres:
            operator = "#>" if array else "#>>"
            return f"({document} {operator} '{{{','.join(path)}}}')"
        return f"json_extract({document}, '$.{'.'.join(path)}')"

    def clause(sql: str) -> ColumnElement[bool]:
        return literal_column(sql, Boolean())

    def access(document: str) -> ColumnElement[bool]:
        acl = field(document, "acl", array=True)

        def tenant_is(tenant: str) -> ColumnElement[bool]:
            params["tenant"] = tenant
            return clause(f"{field(document, 'tenant')} = :tenant")

        def member(
            values: frozenset[str], key: Literal["levels", "readers"]
        ) -> ColumnElement[bool]:
            params[key] = json.dumps(sorted(values))
            elements = (
                f"jsonb_array_elements_text(CAST(:{key} AS jsonb))"
                if postgres
                else f"json_each(:{key})"
            )
            if key == "levels":
                return clause(
                    f"{field(document, 'classification')} IN (SELECT value FROM {elements})"
                )
            entries = f"jsonb_array_elements_text({acl})" if postgres else f"json_each({acl})"
            return clause(
                f"EXISTS (SELECT 1 FROM {entries} AS a JOIN {elements} AS b ON a.value = b.value)"
            )

        length = "jsonb_array_length" if postgres else "json_array_length"
        return view.permits(
            tenant_is,
            lambda v: member(v, "levels"),
            clause(f"{length}({acl}) = 0"),
            lambda v: member(v, "readers"),
        )

    def wire(column: str) -> str:
        return (
            f"CAST(convert_from({column}, 'UTF8') AS jsonb)"
            if postgres
            else f"CAST({column} AS TEXT)"
        )

    head = wire("h.document")
    obj = wire("r.wire")
    current = wire("c.wire")
    active_revision = f"CAST({field(head, 'object_ref', 'revision')} AS INTEGER)"
    until = f"rtrim({field(obj, 'validity', 'valid_until')}, 'Z')"
    start = f"rtrim({field(obj, 'validity', 'valid_from')}, 'Z')"
    join = "" if postgres else "JOIN segment_fts ON segment_fts.rowid = s.segment_id"
    match = "segment_fts MATCH :terms"
    if vector:
        join = ""
        match = "s.embedding IS NOT NULL AND s.embedder = :embedder AND s.dimension = :dimension"
        params.update(embedder=query.embedder, dimension=query.dimension)
    elif postgres:
        params["keys"] = lexemes(terms)
        match = """s.segment_id IN (
            SELECT p.segment_id FROM index_postings AS p
            WHERE p.tenant = :tenant AND p.lexeme = ANY(CAST(:keys AS text[]))
        ) AND s.lexemes @@ to_tsquery('simple', :terms)"""
    source_revision = f"CAST({field(obj, 'provenance', 'source', 'revision')} AS INTEGER)"
    narrow = []
    if query.sources:
        sources = []
        for i, source in enumerate(query.sources):
            if source.tenant != view.caller.tenant:
                raise InvalidValue("Choose a source revision in the caller's tenant.")
            params[f"source_{i}"] = source.id
            params[f"revision_{i}"] = source.revision
            sources.append(f"(s.source_id = :source_{i} AND {source_revision} = :revision_{i})")
        narrow.append("(" + " OR ".join(sources) + ")")
    for i, predicate in enumerate(query.filters):
        op = "=" if predicate.operator == "eq" else "<>"
        narrow.append(f"r.state {op} :status_{i}")
        params[f"status_{i}"] = predicate.operand
    allowed_filter = "".join(" AND " + cond for cond in narrow)
    sql = f"""
        SELECT s.object_id, s.revision, s.locator, s.body, r.state, s.embedding, s.source_id, {source_revision} AS source_revision,
               s.revision <> c.revision AS old, {until} <= :at AS expired
          FROM index_segments AS s {join}
          JOIN object_heads AS h ON h.tenant = s.tenant AND h.owner = s.source_id AND h.key = s.head_key
          JOIN revisions AS r ON r.tenant = s.tenant AND r.model = 'InformationObject'
                AND r.identifier = s.object_id AND r.revision = s.revision
          JOIN revisions AS c ON c.tenant = s.tenant AND c.model = r.model
                AND c.identifier = s.object_id AND c.revision = {active_revision}
         WHERE s.tenant = :tenant AND {match} {allowed_filter}
           AND s.generation = COALESCE((SELECT generation FROM index_positions WHERE tenant = :tenant), 'initial')
           AND {field(head, "object_ref", "tenant")} = s.tenant
           AND {field(head, "object_ref", "id")} = s.object_id
           AND {field(head, "locator")} = {field(obj, "provenance", "locator")}
           AND CAST({field(head, "deleted")} AS BOOLEAN) IS FALSE
           AND CAST({field(head, "withheld")} AS BOOLEAN) IS FALSE
           AND ({access(obj)}) AND ({access(current)})
           AND {start} <= :at AND (:history OR (
               s.revision = c.revision AND r.state NOT IN ('superseded', 'revoked')
               AND ({until} IS NULL OR {until} > :at)))
    """
    return sql, params
