from iot_discovery.auth import authorize


def test_control_token_can_load_from_systemd_credential(monkeypatch, tmp_path):
    token_file = tmp_path / "control_token"
    token_file.write_text("credential-secret", encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    monkeypatch.delenv("IOT_DISCOVERY_CONTROL_TOKEN", raising=False)
    decision = authorize("control", "Bearer credential-secret")
    assert decision.configured is True
    assert decision.allowed is True


def test_control_credential_takes_precedence_over_environment(monkeypatch, tmp_path):
    token_file = tmp_path / "control_token"
    token_file.write_text("credential-secret", encoding="utf-8")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(tmp_path))
    monkeypatch.setenv("IOT_DISCOVERY_CONTROL_TOKEN", "environment-secret")
    assert authorize("control", "Bearer credential-secret").allowed is True
    assert authorize("control", "Bearer environment-secret").allowed is False
