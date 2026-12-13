from __future__ import annotations

from ira import config


def test_gemini_api_key_loads_from_env_file(tmp_path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text('# comment\nGEMINI_API_KEY="test-key"\nGEMINI_MODEL=custom-model\n', encoding="utf-8")
    monkeypatch.setattr(config, "ENV_PATH", env_file)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

    assert config.gemini_api_key() == "test-key"
    assert config.gemini_model() == "custom-model"


def test_environment_wins_over_env_file(tmp_path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=from-file\n", encoding="utf-8")
    monkeypatch.setattr(config, "ENV_PATH", env_file)
    monkeypatch.setenv("GEMINI_API_KEY", "from-environment")

    assert config.gemini_api_key() == "from-environment"


def test_missing_env_file_is_fine(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config, "ENV_PATH", tmp_path / "missing.env")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    assert config.gemini_api_key() is None
