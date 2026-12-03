import json
import os

import pytest

from eaief.kernel.config import Settings
from eaief.kernel.context import ControlMode
from eaief.kernel.errors import ConfigurationError

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def settings_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in os.environ.copy():
        if key.upper().startswith("EAIEF_"):
            monkeypatch.delenv(key)
    return tmp_path


def test_configuration_precedence(settings_directory, monkeypatch):
    assert Settings().log_level == "INFO"
    (settings_directory / "eaief.toml").write_text(
        'log_level = "WARNING"\ncontrol_mode = "eaief_controlled"\n', encoding="utf-8"
    )
    assert Settings().log_level == "WARNING"
    monkeypatch.setenv("EAIEF_LOG_LEVEL", "ERROR")
    assert Settings().log_level == "ERROR"
    settings = Settings(log_level="DEBUG")
    assert settings.log_level == "DEBUG"
    assert settings.control_mode is ControlMode.EAIEF_CONTROLLED


def test_reference_redaction_across_sources(settings_directory, monkeypatch):
    (settings_directory / "eaief.toml").write_text(
        '[secrets]\none = "secret://file/from-file"\n', encoding="utf-8"
    )
    monkeypatch.setenv("EAIEF_SECRETS", '{"two":"secret://env/FROM_ENV"}')
    settings = Settings(secrets={"three": "secret://env/FROM_ARG"})
    assert settings.secrets["two"].get_secret_value() == "secret://env/FROM_ENV"
    assert json.loads(settings.model_dump_json())["secrets"] == dict.fromkeys(
        ["one", "two", "three"], "**********"
    )
    assert "secret://" not in repr(settings)


@pytest.mark.parametrize(
    "source", ["toml", "malformed_toml", "env", "malformed_env", "arg", "extra"]
)
def test_bad_sources_do_not_expose_the_input(source, settings_directory, monkeypatch):
    marker = "private-example-value"
    args = {}
    if source == "toml":
        (settings_directory / "eaief.toml").write_text(
            f'[secrets]\none = "{marker}"', encoding="utf-8"
        )
    elif source == "malformed_toml":
        (settings_directory / "eaief.toml").write_text(f'[broken "{marker}"', encoding="utf-8")
    elif source == "env":
        monkeypatch.setenv("EAIEF_SECRETS", json.dumps({"one": marker}))
    elif source == "malformed_env":
        monkeypatch.setenv("EAIEF_SECRETS", marker)
    elif source == "arg":
        args = {"secrets": {"one": marker}}
    else:
        args = {"unexpected": marker}
    with pytest.raises(ConfigurationError) as caught:
        Settings(**args)
    assert marker not in str(caught.value.problem_details())
