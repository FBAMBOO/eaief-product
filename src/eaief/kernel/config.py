"""Validated settings from defaults, local TOML, environment and explicit arguments."""

from collections.abc import Mapping
from tomllib import TOMLDecodeError
from typing import Annotated, Literal, TypedDict, Unpack

from pydantic import AfterValidator, Field, SecretStr, ValidationError, field_serializer
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    SettingsError,
    TomlConfigSettingsSource,
)

from .context import ControlMode
from .errors import ConfigurationError, InvalidValue
from .secrets import SecretReference


def _validate_reference(value: SecretStr) -> SecretStr:
    SecretReference.parse(value.get_secret_value())
    return value


class _Overrides(TypedDict, total=False):
    log_level: str
    control_mode: str
    secrets: Mapping[str, str | SecretStr]


class Settings(BaseSettings):
    """Load effective foundation settings or raise a redacted ConfigurationError."""

    model_config = SettingsConfigDict(
        env_prefix="EAIEF_",
        toml_file="eaief.toml",
        extra="forbid",
        hide_input_in_errors=True,
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    control_mode: ControlMode = ControlMode.HYBRID
    secrets: dict[str, Annotated[SecretStr, AfterValidator(_validate_reference)]] = Field(
        default_factory=dict
    )

    def __init__(self, **values: Unpack[_Overrides]) -> None:
        if values.keys() - type(self).model_fields.keys():
            raise ConfigurationError("Unknown configuration option.")
        try:
            super().__init__(**values)
        except (
            ValidationError,
            SettingsError,
            TOMLDecodeError,
            UnicodeError,
            OSError,
            InvalidValue,
        ):
            raise ConfigurationError(
                "Check the settings and secret references in the configuration sources."
            ) from None

    @field_serializer("secrets")
    def _redact(self, references: dict[str, SecretStr]) -> dict[str, str]:
        return dict.fromkeys(references, "**********")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Return explicit arguments, environment and TOML in descending priority."""
        return init_settings, env_settings, TomlConfigSettingsSource(settings_cls)
