"""Covering index entries for task versions, model inputs and their observations."""

from sqlalchemy import Column, Integer, MetaData, Table, Text


def context_links(metadata: MetaData) -> Table:
    return Table(
        "context_reference_links",
        metadata,
        Column("tenant", Text, primary_key=True),
        Column("relation", Text, primary_key=True),
        Column("parent_id", Text, primary_key=True),
        Column("parent_revision", Integer, primary_key=True),
        Column("child_id", Text, primary_key=True),
        Column("child_revision", Integer, primary_key=True),
    )
