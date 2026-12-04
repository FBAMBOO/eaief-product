"""Prepare an API credential on the caller and describe its public registration."""

import hashlib
import re
import secrets
from dataclasses import dataclass, field

from pydantic import SecretStr

from eaief.kernel.canonical import digest
from eaief.kernel.clock import SystemClock
from eaief.kernel.errors import InvalidValue
from eaief.kernel.ids import IdGenerator, parse_id


@dataclass(frozen=True)
class KeyRegistration:
    """The service receives only a canonical identifier and the SHA-256 verifier."""

    identifier: str
    verifier: str = field(repr=False)

    def __post_init__(self) -> None:
        parse_id(self.identifier, expected_prefix="key")
        if not isinstance(self.verifier, str) or not re.fullmatch(r"[0-9a-f]{64}", self.verifier):
            raise InvalidValue("Supply a canonical SHA-256 credential verifier.")


def registration_arguments(registration: KeyRegistration | None) -> dict[str, str]:
    """Retain the legacy fingerprint for receipt-only lookups."""
    if registration is None:
        return {}
    if not isinstance(registration, KeyRegistration):
        raise InvalidValue("Supply a public key registration.")
    return {
        "registration": digest({"id": registration.identifier, "verifier": registration.verifier})
    }


@dataclass(frozen=True)
class IssuedKey:
    """Public service receipt, including receipts created before verifier registration."""

    identifier: str

    def take(self) -> SecretStr:
        """Keep the public receipt's refusal of secret disclosure."""
        raise InvalidValue("This receipt contains no key material.")


@dataclass(repr=False)
class PreparedKey:
    """The caller can submit the registration repeatedly and transfer the secret once."""

    registration: KeyRegistration
    _value: SecretStr | None = field(repr=False)

    @property
    def identifier(self) -> str:
        return self.registration.identifier

    def take(self) -> SecretStr:
        if self._value is None:
            raise InvalidValue("Key material has already been disclosed.")
        value, self._value = self._value, None
        return value


def generate_key() -> PreparedKey:
    """Generate the complete credential locally, before submitting a registration."""
    identifier = IdGenerator(SystemClock()).new("key")
    value = identifier + "." + secrets.token_urlsafe(32)
    registration = KeyRegistration(identifier, hashlib.sha256(value.encode()).hexdigest())
    return PreparedKey(registration, SecretStr(value))
