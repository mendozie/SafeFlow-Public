import os
from unittest.mock import patch

import pytest

from desktop.runtime import Commands, Stopped, check_version, configure
from desktop.storage import DesktopError, Profile, profile_lock


def test_desktop_owner_can_close_registration(tmp_path):
    profile = Profile(tmp_path, {"user": "test-db", "django": "test-key"})
    with patch.dict(os.environ, {"SAFEFLOW_REGISTRATION_ENABLED": "0", "PGHOST": "unused"}, clear=True):
        configure(tmp_path, profile)
        assert os.environ.get("SAFEFLOW_REGISTRATION_ENABLED") == "0"
        assert "PGHOST" not in os.environ


def test_pipe_password_keeps_spaces_and_command_like_contents():
    commands = Commands()
    commands.receive("PASSWORD  STOP  \r\n")
    assert commands.password() == " STOP  "
    commands.receive("PASSWORD \n")
    assert commands.password() == ""
    commands.receive("STOP\n")
    with pytest.raises(Stopped):
        commands.password()


def test_pipe_bom_is_consumed_only_at_start_of_first_command():
    commands = Commands()
    value = "\ufeffsample\ufeff"
    commands.receive("\ufeffPASSWORD " + value + "\n")
    commands.receive("PASSWORD second\n")
    assert commands.password() == value
    assert commands.password() == "second"
    commands.receive("\ufeffSTOP\n")
    commands.check()
    commands.receive("STOP\n")
    with pytest.raises(Stopped):
        commands.check()


def test_unknown_database_and_missing_owned_database_are_preserved(tmp_path):
    database = tmp_path / "pgdata"
    database.mkdir()
    marker = database / "PG_VERSION"
    marker.write_text("18")
    with pytest.raises(DesktopError):
        Profile.open(tmp_path)
    assert marker.read_text() == "18"
    assert not (tmp_path / "profile.dat").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop profile")
def test_source_startup_then_first_desktop_open(tmp_path, monkeypatch):
    from bank.local_secrets import installation_key

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("SAFEFLOW_SECRET_KEY", raising=False)
    source_key = installation_key()
    desktop_root = tmp_path / "SafeFlow"
    with profile_lock(desktop_root):
        desktop = Profile.open(desktop_root)
        independent = desktop.values["django"] != source_key
        assert independent
    with profile_lock(desktop_root):
        reopened = Profile.open(desktop_root)
        same_profile = reopened.values == desktop.values
        assert same_profile


def test_profile_survives_reopen_and_rejects_a_second_owner(tmp_path):
    (tmp_path / "b179.enabled").touch()
    with profile_lock(tmp_path):
        profile = Profile.open(tmp_path)
        with pytest.raises(DesktopError):
            with profile_lock(tmp_path):
                pytest.fail("overlapping owner")
        profile.values["cluster_id"] = "123456789"
        profile.save()
    with profile_lock(tmp_path):
        with pytest.raises(DesktopError):
            Profile.open(tmp_path)


def test_stable_version_follows_beta_and_cannot_be_downgraded():
    assert check_version("0.1.0-beta.1", "0.1.0")
    assert not check_version("0.1.0", "0.1.0")
    with pytest.raises(DesktopError):
        check_version("0.1.0", "0.1.0-beta.1")


def test_static_and_api_share_origin_and_foreign_host_is_rejected(tmp_path):
    pytest.importorskip("waitress")
    pytest.importorskip("whitenoise")
    from desktop.web import application

    (tmp_path / "index.html").write_text("stand", encoding="utf-8")
    def api(environ, start_response):
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"api"]

    app = application(api, tmp_path)
    def request(path, host):
        status = []
        from wsgiref.util import setup_testing_defaults
        env = {"PATH_INFO": path, "HTTP_HOST": host}
        setup_testing_defaults(env)
        response = app(env, lambda code, headers: status.append(code))
        try:
            return status[0], b"".join(response)
        finally:
            if hasattr(response, "close"):
                response.close()

    assert request("/", "127.0.0.1:12345") == ("200 OK", b"stand")
    assert request("/api/session/", "127.0.0.1:12345") == ("200 OK", b"api")
    assert request("/", "external.invalid")[0].startswith("400")
