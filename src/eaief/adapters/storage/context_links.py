"""Write a context reference index entry in its record's own transaction."""

from typing import Literal

from sqlalchemy import insert

from eaief.kernel.refs import Ref

from .connection import Scope
from .schema import reference_links


async def index_reference(
    scope: Scope,
    relation: Literal["task-package", "package-input", "input-observation"],
    parent: Ref,
    identifier: str,
    revision: int,
) -> None:
    await scope.db.execute(
        insert(reference_links).values(
            tenant=scope.tenant,
            relation=relation,
            parent_id=parent.id,
            parent_revision=parent.revision,
            child_id=identifier,
            child_revision=revision,
        )
    )
