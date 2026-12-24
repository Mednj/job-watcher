"""Forgotten passwords: a one-time emailed link, for accounts that have an email."""

import re

import pytest
from fastapi.testclient import TestClient

from app import mailer
from app.config import Settings
from app.main import create_app

EMAIL = "mo@example.com"


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda settings, message, to: sent.append((message, to)))
    return sent


def make_client(tmp_path, **overrides):
    options = {
        "database": str(tmp_path / "jobs.sqlite3"),
        "access_token": "admin-password-123",
        "public_origin": "https://jobs.example.com",
        "smtp_username": "sender@example.com",
        "smtp_password": "app-password",
        **overrides,
    }
    return TestClient(create_app(Settings(**options), run_monitor=False))


@pytest.fixture
def client(tmp_path, mails):
    with make_client(tmp_path) as client:
        client.post(
            "/api/auth/register",
            json={"email": EMAIL, "password": "first-password", "privacy_accepted": True},
        )
        yield client


def ask(client, email=EMAIL, **extra):
    return client.post("/api/auth/forgot-password", json={"email": email, **extra})


def token_in(mail):
    text = mail[0].get_body(("plain",)).get_content()
    return re.search(r"https://jobs\.example\.com/#reset=([\w-]+)", text).group(1)


def use(client, token, password="second-password"):
    return client.post(
        "/api/auth/reset-password", json={"token": token, "new_password": password}
    )


def sign_in(client, password):
    return client.post("/api/auth/login", json={"username": EMAIL, "password": password})


def test_link_replaces_password_once_and_ends_sessions(client, mails):
    session = {"Authorization": "Bearer " + sign_in(client, "first-password").json()["token"]}
    assert client.post("/api/automation-key", headers=session).status_code == 201
    # A forged Host header must not end up in the emailed link.
    asked = client.post(
        "/api/auth/forgot-password", json={"email": " MO@Example.com "},
        headers={"Host": "evil.example"},
    )
    assert asked.status_code == 202
    assert mails[0][1] == EMAIL
    token = token_in(mails[0])

    assert use(client, token, "short").status_code == 422
    assert use(client, token).status_code == 200
    assert sign_in(client, "first-password").status_code == 401
    assert sign_in(client, "second-password").status_code == 200
    assert client.get("/api/auth/me", headers=session).status_code == 401
    store = client.app.state.store
    assert store.db.execute("SELECT count(*) FROM automation_keys").fetchone()[0] == 0
    assert use(client, token, "third-password").status_code == 400
    kinds = [row[0] for row in store.db.execute("SELECT kind FROM user_activity ORDER BY id")]
    assert kinds.count("password_reset_sent") == kinds.count("password_reset") == 1


def test_unknown_email_gets_the_same_answer_and_no_mail(client, mails):
    assert ask(client, "nobody@example.com").json() == ask(client).json()
    assert [to for _, to in mails] == [EMAIL]


def test_dead_links(client, mails):
    store = client.app.state.store
    ask(client)
    ask(client)
    assert use(client, token_in(mails[0])).status_code == 400  # replaced by the newer link
    with store.db:
        store.db.execute("UPDATE password_resets SET expires_at=1")
    assert use(client, token_in(mails[1])).status_code == 400
    ask(client)
    store.change_password(2, "first-password", "changed-password")
    assert use(client, token_in(mails[2])).status_code == 400
    assert use(client, "made-up").status_code == 400


def test_disabled_account_cannot_recover(client, mails):
    ask(client)
    client.app.state.store.set_user_active(2, False)
    assert use(client, token_in(mails[0])).status_code == 400
    ask(client)
    assert len(mails) == 1


def test_three_mails_an_hour_per_address(client, mails):
    assert [ask(client).status_code for _ in range(5)] == [202] * 5
    assert len(mails) == 3


def test_failed_mail_is_recorded_for_the_admin(client, monkeypatch):
    def fail(*args):
        raise OSError("smtp down")

    monkeypatch.setattr(mailer, "send", fail)
    assert ask(client).status_code == 202
    row = client.app.state.store.db.execute(
        "SELECT detail FROM user_activity WHERE kind='password_reset_failed'"
    ).fetchone()
    assert "OSError" in row[0]


def test_french_mail(client, mails):
    ask(client, language="fr")
    assert mails[0][0]["Subject"] == "Réinitialisez votre mot de passe Job Watcher"


def test_entry_is_hidden_until_mail_is_set_up(tmp_path, client):
    hidden = 'class="auth-switch hidden" id="forgot-entry"'
    assert hidden not in client.get("/").text
    for missing in ({"smtp_password": ""}, {"public_origin": ""}):
        with make_client(tmp_path, **missing) as off:
            assert hidden in off.get("/").text
            assert ask(off).status_code == 503


@pytest.mark.parametrize("port", [465, 587])
def test_smtp_is_always_encrypted_before_sign_in(monkeypatch, port):
    calls = []

    class Server:
        def __init__(self, host, port, timeout, context=None):
            calls.append("tls" if context else "plain")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def starttls(self, context):
            calls.append("tls")

        def login(self, username, password):
            calls.append("login")

        def send_message(self, message, to_addrs):
            calls.append(to_addrs)

    monkeypatch.setattr(mailer.smtplib, "SMTP", Server)
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", Server)
    settings = Settings(smtp_port=port, smtp_username="a@example.com", smtp_password="secret")
    message = mailer.reset_message("a@example.com", EMAIL, "https://x/#reset=t", "en", 60)
    mailer.send(settings, message, EMAIL)
    assert calls == (["tls"] if port == 465 else ["plain", "tls"]) + ["login", [EMAIL]]
    assert "secret" not in repr(settings)
