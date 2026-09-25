from importlib.metadata import version
from zoneinfo import ZoneInfo


def test_tzdata_dependency_and_legacy_aliases_are_available():
    assert version('tzdata') == '2026.4'
    assert str(ZoneInfo('US/Eastern')) == 'US/Eastern'
    assert str(ZoneInfo('EST5EDT')) == 'EST5EDT'
    assert str(ZoneInfo('America/New_York')) == 'America/New_York'
