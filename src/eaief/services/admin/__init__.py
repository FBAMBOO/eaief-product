"""Read process configuration during application bootstrap."""

from eaief.kernel.config import Settings
from eaief.kernel.errors import ConfigurationError as ConfigurationError
from eaief.kernel.errors import EAIEFError as EAIEFError

from .identity import Authenticator as Authenticator
from .identity import Bootstrap as Bootstrap
from .identity import Identity as Identity
from .keys import IssuedKey as IssuedKey
from .keys import KeyRegistration as KeyRegistration
from .keys import PreparedKey as PreparedKey
from .keys import generate_key as generate_key
from .recovery import OfflineRecovery as OfflineRecovery
from .recovery import StoreOpener as StoreOpener
from .recovery import recover_database as recover_database


def configuration_json() -> str:
    """Read and render redacted local settings or raise ConfigurationError."""
    return Settings().model_dump_json(indent=2)
