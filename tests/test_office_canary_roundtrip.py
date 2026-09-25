import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
SCRIPT = SCRIPTS / "office_canary_roundtrip.py"
spec = spec_from_file_location("office_canary_roundtrip", SCRIPT)
assert spec and spec.loader
roundtrip = module_from_spec(spec)
spec.loader.exec_module(roundtrip)


def test_transition_uses_one_grant_then_executes_and_verifies(monkeypatch):
    calls = []
    monkeypatch.setattr(roundtrip, "_issue_grant", lambda desired, token: calls.append(("grant", desired, token)) or f"g-{desired}")
    monkeypatch.setattr(roundtrip, "_execute", lambda desired, grant: calls.append(("execute", desired, grant)))
    monkeypatch.setattr(roundtrip, "_verify", lambda desired: calls.append(("verify", desired)))
    roundtrip._transition(False, "secret")
    assert calls == [("grant", False, "secret"), ("execute", False, "g-False"), ("verify", False)]


def test_script_never_prints_token_contents():
    source = SCRIPT.read_text(encoding="utf-8")
    assert "print(token" not in source
    assert "print(TOKEN" not in source
