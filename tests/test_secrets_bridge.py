import os

from hotel_agent.ui import app as ui


def test_bridge_copies_secrets_into_environment(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setattr(
        ui.st, "secrets", {"GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "gemini-test"}
    )

    ui._bridge_secrets()

    assert os.environ["GEMINI_API_KEY"] == "test-key"
    assert os.environ["GEMINI_MODEL"] == "gemini-test"


def test_bridge_does_not_override_real_environment(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "from-shell")
    monkeypatch.setattr(ui.st, "secrets", {"GEMINI_API_KEY": "from-secrets"})

    ui._bridge_secrets()

    assert os.environ["GEMINI_API_KEY"] == "from-shell"


def test_bridge_ignores_missing_secrets_file(monkeypatch):
    class NoSecretsFile:
        def __iter__(self):
            raise FileNotFoundError("no secrets.toml")

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(ui.st, "secrets", NoSecretsFile())

    ui._bridge_secrets()  # must not raise

    assert "GEMINI_API_KEY" not in os.environ
