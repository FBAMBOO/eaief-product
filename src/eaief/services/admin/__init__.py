"""Read process configuration during application bootstrap."""

from eaief.kernel.config import Settings
from eaief.kernel.errors import ConfigurationError as ConfigurationError
from eaief.kernel.errors import EAIEFError as EAIEFError


def configuration_json() -> str:
    """Read and render redacted local settings or raise ConfigurationError."""
    return Settings().model_dump_json(indent=2)
