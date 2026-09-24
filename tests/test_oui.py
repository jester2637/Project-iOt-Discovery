from iot_discovery.oui import load_oui_database, parse_oui_lines, vendor_for_mac


def test_parse_oui_lines():
    vendors = parse_oui_lines([
        "00-11-22   (hex)\t\tExample Corp\n",
        "001122     (base 16)\t\tExample Corp\n",
    ])
    assert vendors == {"001122": "Example Corp"}


def test_vendor_for_mac_uses_local_database(tmp_path):
    source = tmp_path / "oui.txt"
    source.write_text("001122     (base 16)\t\tExample Corp\n", encoding="utf-8")
    load_oui_database.cache_clear()
    assert vendor_for_mac("00:11:22:AA:BB:CC", str(source)) == "Example Corp"


def test_vendor_for_mac_skips_locally_administered_addresses(tmp_path):
    source = tmp_path / "oui.txt"
    source.write_text("021122     (base 16)\t\tShould Not Match\n", encoding="utf-8")
    load_oui_database.cache_clear()
    assert vendor_for_mac("02:11:22:AA:BB:CC", str(source)) is None
