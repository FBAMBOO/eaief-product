"""Shared immutable wire types and content addressing for domain revisions."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, ClassVar, Self, cast

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    JsonValue,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.config import ExtraValues
from pydantic_core import CoreSchema, core_schema

from eaief.kernel.canonical import canonical_json, digest
from eaief.kernel.clock import as_utc
from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import parse_id

Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
Digest = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
Instant = Annotated[datetime, AfterValidator(as_utc)]
Positive = Annotated[int, Field(ge=1)]
Count = Annotated[int, Field(ge=0)]
Score = Annotated[float, Field(ge=0, le=1)]
JSONSchema = dict[str, JsonValue]
UUID7 = r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"


@dataclass(frozen=True, slots=True, init=False)
class JsonObject:
    """Own an immutable snapshot of an I-JSON object. Invalid values raise InvalidValue."""

    _canonical: bytes

    def __init__(self, value: dict[str, JsonValue]) -> None:
        if not isinstance(value, dict):
            raise InvalidValue("An object with string keys is required.")
        object.__setattr__(self, "_canonical", canonical_json(value))

    def unpack(self) -> dict[str, JsonValue]:
        """Return a fresh JSON tree. Editing the result cannot change the snapshot."""
        return cast(dict[str, JsonValue], json.loads(self._canonical))

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source_type: object, handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        tree = handler.generate_schema(dict[str, JsonValue])
        parse = core_schema.no_info_after_validator_function(cls, tree)
        return core_schema.json_or_python_schema(
            json_schema=parse,
            python_schema=core_schema.union_schema([core_schema.is_instance_schema(cls), parse]),
            serialization=core_schema.plain_serializer_function_ser_schema(
                cls.unpack, return_schema=tree
            ),
        )


class Value(BaseModel):
    """Strict, frozen contract value. Invalid fields raise a redacted kernel problem."""

    model_config = ConfigDict(
        strict=True, frozen=True, extra="forbid", allow_inf_nan=False, hide_input_in_errors=True
    )

    @classmethod
    def __get_pydantic_core_schema__(
        cls, source_type: type[BaseModel], handler: GetCoreSchemaHandler
    ) -> CoreSchema:
        schema = handler(source_type)

        def check_python(
            value: object, validate: core_schema.ValidatorFunctionWrapHandler
        ) -> object:
            try:
                return validate(value)
            except ValidationError as error:
                raise cls._problem(error) from None

        # A Python wrap callback materialises JSON as Python containers. Keep JSON in the
        # native parser so strict wire dates, enums, arrays and dataclass refs retain JSON semantics.
        return core_schema.json_or_python_schema(
            json_schema=schema,
            python_schema=core_schema.no_info_wrap_validator_function(check_python, schema),
            ref=schema.get("ref"),
        )

    @classmethod
    def _problem(cls, error: ValidationError) -> InvalidValue:
        issue = error.errors(include_input=False, include_context=False)[0]
        return InvalidValue(f"Invalid {cls.__name__} field ({issue['type']}).")

    @classmethod
    def model_validate_json(
        cls,
        json_data: str | bytes | bytearray,
        *,
        strict: bool | None = None,
        extra: ExtraValues | None = None,
        context: object = None,
        by_alias: bool | None = None,
        by_name: bool | None = None,
    ) -> Self:
        """Decode strict wire JSON or raise a redacted kernel problem for invalid input."""
        try:
            return super().model_validate_json(
                json_data,
                strict=strict,
                extra=extra,
                context=context,
                by_alias=by_alias,
                by_name=by_name,
            )
        except ValidationError as error:
            raise cls._problem(error) from None

    def model_copy(self, *, update: Mapping[str, object] | None = None, deep: bool = False) -> Self:
        """Return this immutable value. Construct a new validated value to apply changes."""
        if update:
            raise InvalidValue("Create a validated value to change revision content.")
        return self


class Revision(Value):
    """Tenant-owned immutable revision. A supplied digest must match its canonical content."""

    prefix: ClassVar[str]
    id: Text
    tenant: Text
    revision: Positive
    created_at: Instant
    created_by: Text
    digest: Digest = Field(default_factory=str)

    @field_validator("id")
    @classmethod
    def _identifier(cls, value: str) -> str:
        if cls is Revision:
            raise InvalidValue("Choose a concrete revision type with an identifier prefix.")
        parse_id(value, expected_prefix=cls.prefix)
        return value

    @model_validator(mode="after")
    def _bind_content(self) -> Self:
        # Identity and authorship describe the revision, not its domain content.
        content = self.model_dump(
            mode="json", exclude={"id", "tenant", "revision", "created_at", "created_by", "digest"}
        )
        actual = digest(content)
        if self.digest and self.digest != actual:
            raise InvalidValue("The supplied digest does not match revision content.")
        object.__setattr__(self, "digest", actual)
        return self
