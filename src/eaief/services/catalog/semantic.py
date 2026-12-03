"""The local model is strictly data. Its two arrays use the registered catalogue payload schemas."""

from pathlib import PurePosixPath
from typing import Literal

from pydantic import JsonValue

from eaief.kernel.errors import InvalidValue
from eaief.model.base import Value
from eaief.model.payloads import registered_builtins, validate_instance


class SemanticModel(Value):
    version: Literal[1]
    definitions: tuple[dict[str, JsonValue], ...]
    relations: tuple[dict[str, JsonValue], ...]

    @classmethod
    def read(cls, raw: bytes) -> "SemanticModel":
        result = cls.model_validate_json(raw)
        schemas = dict(registered_builtins())
        for name, rows in (
            ("eaief.definition", result.definitions),
            ("eaief.relation", result.relations),
        ):
            for row in rows:
                validate_instance(schemas[name], row)
                if name == "eaief.relation":
                    value = row["conclusion"]
                    subjects = row["subjects"]
                    if (
                        not isinstance(value, dict)
                        or not isinstance(subjects, list)
                        or set(map(str, subjects)) != {value["source"], value["target"]}
                    ):
                        raise InvalidValue(
                            "The semantic relation must name its two exact subjects."
                        )
        return result


def local_locator(value: str) -> bool:
    path = PurePosixPath(value)
    return bool(
        value
        and path.as_posix() == value
        and not path.is_absolute()
        and not set(path.parts) & {".", ".."}
        and ":" not in value
        and "\\" not in value
        and path.suffix.lower() == ".json"
    )
