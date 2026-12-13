import os

from agent import settings


def test_load_env_reads_first_file_and_keeps_existing(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_MODELS", raising=False)
    monkeypatch.setenv("DATABASE_URL", "already-set")
    (tmp_path / ".env").write_text('# הערה\nLLM_MODELS="a,b"\nDATABASE_URL=other\nbroken line\n', encoding="utf-8")
    settings.load_env((tmp_path,))
    assert os.environ["LLM_MODELS"] == "a,b"
    assert os.environ["DATABASE_URL"] == "already-set"


def test_load_env_without_file_does_nothing(tmp_path):
    settings.load_env((tmp_path,))


def test_load_secrets_copies_simple_values_only(monkeypatch):
    monkeypatch.delenv("LLM_MODELS", raising=False)
    monkeypatch.delenv("SECTION", raising=False)
    settings.load_secrets({"LLM_MODELS": "x", "SECTION": {"nested": 1}})
    assert os.environ["LLM_MODELS"] == "x"
    assert "SECTION" not in os.environ
