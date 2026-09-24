from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-kasa-credentials.sh"
EXAMPLE = ROOT / "deploy" / "kasa-credentials.conf.example"


def test_installer_keeps_password_out_of_command_line_and_environment():
    text = INSTALLER.read_text()
    assert 'read -r -s -p "TP-Link/Kasa account password:' in text
    assert "install -m 0600" in text
    assert "LoadCredential=kasa_username:" in text
    assert "LoadCredential=kasa_password:" in text
    assert "Environment=IOT_DISCOVERY_KASA_PASSWORD" not in text
    assert "IOT_DISCOVERY_KASA_PASSWORD=" not in text


def test_systemd_example_uses_credentials_not_environment():
    text = EXAMPLE.read_text()
    assert "LoadCredential=kasa_username:" in text
    assert "LoadCredential=kasa_password:" in text
    assert "Environment=" not in text
