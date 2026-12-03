import asyncio

import pytest
from pydantic import SecretStr

from eaief.adapters.secrets import EnvironmentSecretProvider, FileSecretProvider
from eaief.kernel.errors import InvalidValue, SecretUnavailable
from eaief.kernel.secrets import SecretReference, resolve_secret
from eaief.ports import SecretProvider

pytestmark = pytest.mark.contract


@pytest.mark.parametrize("provider_name", ["env", "file"])
def test_provider_contract(provider_name, tmp_path):
    name = "SAMPLE_KEY"
    value = "synthetic secret\r\n"
    (tmp_path / name).write_bytes(value.encode("utf-8"))
    providers = {
        "env": EnvironmentSecretProvider({name: value, "EMPTY": ""}),
        "file": FileSecretProvider(tmp_path),
    }
    (tmp_path / "EMPTY").touch()
    reference = SecretReference.parse(f"secret://{provider_name}/{name}")
    result = asyncio.run(resolve_secret(reference, providers))
    assert isinstance(result, SecretStr)
    assert result.get_secret_value() == value
    assert value not in str(result) and value not in repr(result)
    for missing in ("UNKNOWN", "EMPTY"):
        with pytest.raises(SecretUnavailable):
            asyncio.run(resolve_secret(SecretReference(provider_name, missing), providers))
    with pytest.raises(InvalidValue):
        asyncio.run(providers[provider_name].resolve("../outside"))
    with pytest.raises(SecretUnavailable):
        asyncio.run(resolve_secret(reference, {}))


def test_secret_reference_syntax():
    assert SecretReference.parse("secret://custom/file-name.v1") == SecretReference(
        "custom", "file-name.v1"
    )
    for bad in (
        "raw-value",
        "secret://env/",
        "secret:///x",
        "secret://ENV/name",
        "secret://file/..",
        "secret://file/../x",
        "secret://file/%2f",
        "secret://file/C:\\file",
        "secret://file/name.",
        "secret://env/key#fragment",
        "secret://env/name?query=yes",
    ):
        with pytest.raises(InvalidValue):
            SecretReference.parse(bad)


def test_file_provider_rejects_directory_invalid_utf8_and_escape(tmp_path):
    root = tmp_path / "secrets"
    root.mkdir()
    (root / "folder").mkdir()
    (root / "broken").write_bytes(b"\xff")
    external = tmp_path / "outside"
    external.write_text("synthetic", encoding="utf-8")
    (root / "alias").symlink_to(external)
    for name in ("folder", "broken", "alias"):
        with pytest.raises(SecretUnavailable):
            asyncio.run(FileSecretProvider(root).resolve(name))
    (root / "key").write_bytes(b"allowed")
    assert asyncio.run(FileSecretProvider(root).resolve("key")).get_secret_value() == "allowed"


def test_third_party_provider_can_implement_the_public_port():
    class ExampleProvider(SecretProvider):
        async def resolve(self, name: str) -> SecretStr:
            if name != "sample":
                raise SecretUnavailable("Unknown sample.")
            return SecretStr("synthetic")

    providers = {"example": ExampleProvider()}
    assert (
        asyncio.run(
            resolve_secret(SecretReference("example", "sample"), providers)
        ).get_secret_value()
        == "synthetic"
    )
    with pytest.raises(SecretUnavailable):
        asyncio.run(resolve_secret(SecretReference("example", "absent"), providers))
