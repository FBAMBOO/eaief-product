"""Read a deployment-selected versioned requirement profile as validated JSON data."""

from dataclasses import asdict
from pathlib import Path

from pydantic import Field

from eaief.kernel.canonical import canonical_json
from eaief.model import Requirement, RequirementProfile
from eaief.model.base import Positive, Text, Value
from eaief.model.information import LifecycleStatus
from eaief.model.tasks import KnowledgeSelector

from .proposals import RequirementDraft
from .store import reference


class ConfiguredRequirement(RequirementDraft):
    id: Text
    revision: Positive


class ProfileTemplate(Value):
    id: Text
    revision: Positive
    task_type: Text
    lifecycle_status: LifecycleStatus
    requirements: tuple[ConfiguredRequirement, ...]
    knowledge: tuple[KnowledgeSelector, ...] = Field(default=(), exclude_if=lambda v: not v)

    @classmethod
    def read(cls, path: Path) -> "ProfileTemplate":
        return cls.model_validate_json(path.read_bytes())

    def records(
        self, tenant: str, author: str, at: str
    ) -> tuple[RequirementProfile, tuple[Requirement, ...]]:
        envelope = {"tenant": tenant, "created_by": author, "created_at": at}
        members = tuple(
            Requirement.model_validate_json(canonical_json(r.model_dump(mode="json") | envelope))
            for r in self.requirements
        )
        profile = RequirementProfile.model_validate_json(
            canonical_json(
                self.model_dump(mode="json", exclude={"requirements"})
                | envelope
                | {"requirements": [asdict(reference(member)) for member in members]}
            )
        )
        return profile, members
