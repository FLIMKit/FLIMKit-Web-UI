import pytest

pytest.importorskip('tkinter')

from flimkit import plugins
from flimkit.plugins import registry
from flimkit.utils import config_manager

from flimkit_web_ui import server

pytestmark = pytest.mark.skipif(server.register_setting is None,
                                reason='this FLIMKit has no plugin settings')


class Config:

    def __init__(self, values):
        self.values = values

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(config_manager.cfg, '_global', {})
    monkeypatch.setattr(config_manager.cfg, '_project', {})
    monkeypatch.setattr(config_manager.cfg, 'save', lambda: None)
    monkeypatch.delenv('FLIMKIT_WEB_HOST', raising=False)
    monkeypatch.delenv('FLIMKIT_WEB_PORT', raising=False)
    monkeypatch.delenv('FLIMKIT_WEB_PASSWORD', raising=False)

    def register(values=None):
        monkeypatch.setattr(server, 'plugin_config', lambda name: Config(values or {}))
        for setting_id in (server.HOST_SETTING, server.PORT_SETTING):
            registry._settings.pop(setting_id, None)
        server.register_settings()
    register()
    yield register
    for setting_id in (server.HOST_SETTING, server.PORT_SETTING):
        registry._settings.pop(setting_id, None)


def test_defaults_are_this_computer_and_8766(fresh):
    assert plugins.get_setting(server.HOST_SETTING) == '127.0.0.1'
    assert plugins.get_setting(server.PORT_SETTING) == 8766
    assert server._address() == ('127.0.0.1', 8766)


def test_the_host_setting_is_used(fresh):
    plugins.set_setting(server.HOST_SETTING, '0.0.0.0')
    assert server._address()[0] == '0.0.0.0'


def test_a_port_setting_is_a_chosen_port(fresh):
    plugins.set_setting(server.PORT_SETTING, 14600)
    assert server._address()[1] == 14600
    assert server._chosen_port()


def test_the_default_port_still_moves_when_taken(fresh):
    assert not server._chosen_port()


def test_environment_beats_the_settings(fresh, monkeypatch):
    plugins.set_setting(server.HOST_SETTING, '0.0.0.0')
    plugins.set_setting(server.PORT_SETTING, 14600)
    monkeypatch.setenv('FLIMKIT_WEB_HOST', '127.0.0.1')
    monkeypatch.setenv('FLIMKIT_WEB_PORT', '14700')
    assert server._address() == ('127.0.0.1', 14700)


def test_an_existing_config_becomes_the_default(fresh):
    fresh({'host': '0.0.0.0', 'port': 9001})
    assert plugins.get_setting(server.HOST_SETTING) == '0.0.0.0'
    assert server._address() == ('0.0.0.0', 9001)
    assert server._chosen_port()


def test_an_unlisted_host_in_the_config_is_kept_as_a_choice(fresh):
    fresh({'host': '192.168.1.5'})
    setting = registry._settings[server.HOST_SETTING]
    assert '192.168.1.5' in [v for v, _ in setting.choices]
    assert server._address()[0] == '192.168.1.5'


def test_a_bad_port_in_the_config_falls_back_to_8766(fresh):
    fresh({'port': 'eighty'})
    assert plugins.get_setting(server.PORT_SETTING) == 8766


def test_the_network_without_a_password_is_flagged(fresh, monkeypatch):
    assert server.exposure_note('127.0.0.1') == ''
    assert 'FLIMKIT_WEB_PASSWORD' in server.exposure_note('0.0.0.0')
    monkeypatch.setenv('FLIMKIT_WEB_PASSWORD', 'secret')
    assert server.exposure_note('0.0.0.0') == ''
