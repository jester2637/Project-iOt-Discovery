"""SmartThings UUID review queue tests: suggestions are NEVER identity proof."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import stat

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location(
    "phase2_smartthings_review", SCRIPTS / "phase2_smartthings_review.py"
)
assert SPEC and SPEC.loader
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)
UUID1 = "7adcad5d-916f-42c6-8c5d-eae5b808d350"
UUID2 = "7adcad5d-916f-42c6-8c5d-eae5b808d351"


def pi(pid="p1", alias="Kitchen Island", model="HS200", mac="1c:61:b4:aa:00:01"):
    return {
        "id": pid, "names": ["Different mDNS name"],
        "mac_addresses": [mac], "model": model,
        "metadata": {"kasa": {"authenticated_alias": alias}}
    }


def ha(hid="h1", uuid=UUID1, name="Kitchen Island", model="HS200(US)",
       manufacturer="TP-LINK"):
    return {
        "id": hid, "name": name, "name_by_user": None,
        "model": model, "manufacturer": manufacturer,
        "identifiers": [["smartthings", uuid]],
        "connections": [],
    }


def ent(hid="h1", platform="smartthings"):
    return {"device_id": hid, "platform": platform, "entity_id": "switch.anything"}


def test_name_model_are_only_suggestions_even_when_unique():
    result=m.smartthings_review([pi()], [ha()], [ent()])
    s=result["summary"]
    assert s["smartthings_ha_devices"]==1
    assert s["unique_valid_smartthings_vendor_ids"]==1
    assert s["review_only_unique_alias_model"]==1
    assert s["confirmed_smartthings_to_project_iot_links"]==0
    assert s["registry_mutations"]==0
    assert result["review_queue"][0]["status"]=="review_only_unique_alias_model"
    assert result["review_queue"][0]["review_candidate_project_ids"]==["p1"]
    assert UUID1 not in str(s) and "Kitchen Island" not in str(s)


def test_ha_smartthings_namespace_and_platform_required():
    unrelated=ha()
    no_platform=m.smartthings_review([pi()], [unrelated], [ent(platform="tplink")])
    assert no_platform["summary"]["smartthings_ha_devices"]==0
    wrong_namespace=ha()
    wrong_namespace["identifiers"]=[["tplink",UUID1]]
    result=m.smartthings_review([pi()], [wrong_namespace], [ent()])
    assert result["summary"]["invalid_or_duplicate_vendor_ids"]==1
    assert result["summary"]["review_only_unique_alias_model"]==0


def test_macless_cloud_record_never_claims_project_device_from_ip_or_name():
    different=ha(model="HS220(US)")
    a=m.smartthings_review([pi()], [different], [ent()])
    assert a["summary"]["unresolved_no_shared_identity_evidence"]==1
    assert a["review_queue"][0]["review_candidate_project_ids"]==[]


def test_unverified_local_kasa_alias_does_not_suggest():
    p=pi()
    p["metadata"]={}
    result=m.smartthings_review([p], [ha()], [ent()])
    assert result["summary"]["authenticated_project_iot_kasa_devices"]==0
    assert result["summary"]["review_only_unique_alias_model"]==0


def test_duplicate_vendor_id_blocks_every_claim():
    result=m.smartthings_review(
        [pi()], [ha("h1",UUID1),ha("h2",UUID1)],
        [ent("h1"),ent("h2")]
    )
    assert result["summary"]["invalid_or_duplicate_vendor_ids"]==2
    assert result["summary"]["review_only_unique_alias_model"]==0
    assert all(not r["review_candidate_project_ids"] for r in result["review_queue"])


def test_two_cloud_devices_claiming_same_kasa_are_ambiguous():
    result=m.smartthings_review(
        [pi()], [ha("h1",UUID1),ha("h2",UUID2)],
        [ent("h1"),ent("h2")]
    )
    assert result["summary"]["ambiguous_review_candidates"]==2
    assert result["summary"]["review_only_unique_alias_model"]==0


def test_two_project_iot_devices_with_same_alias_model_are_ambiguous():
    result=m.smartthings_review(
        [pi("p1"), pi("p2",mac="1c:61:b4:aa:00:02")],
        [ha()], [ent()]
    )
    assert result["summary"]["ambiguous_review_candidates"]==1
    assert result["review_queue"][0]["review_candidate_project_ids"]==["p1","p2"]


def test_other_manufacturers_are_unresolved_even_if_names_identical():
    result=m.smartthings_review(
        [pi()], [ha(manufacturer="Samsung Electronics")], [ent()]
    )
    assert result["summary"]["review_only_unique_alias_model"]==0


def test_invalid_uuid_is_not_an_automatic_link_or_candidate():
    result=m.smartthings_review([pi()], [ha(uuid="not-a-uuid")], [ent()])
    assert result["summary"]["invalid_or_duplicate_vendor_ids"]==1
    assert result["summary"]["confirmed_smartthings_to_project_iot_links"]==0


def test_cli_redacts_details_and_writes_private_opt_in(tmp_path):
    db_path=tmp_path/"project.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE devices(id TEXT,record_json TEXT)")
        db.execute("INSERT INTO devices VALUES(?,?)",("p1",json.dumps(pi())))
    storage=tmp_path/"ha"
    storage.mkdir()
    (storage/"core.device_registry").write_text(json.dumps({"data":{"devices":[ha()]}}))
    (storage/"core.entity_registry").write_text(json.dumps({"data":{"entities":[ent()]}}))
    output=tmp_path/"crosswalk-private.json"
    cmd=[sys.executable,str(SCRIPTS/"phase2_smartthings_review.py"),
         "--project-db",str(db_path),"--ha-storage",str(storage)]
    proc=subprocess.run(cmd,text=True,capture_output=True)
    assert proc.returncode==0,proc.stderr
    assert not output.exists()
    assert "p1" not in proc.stdout and UUID1 not in proc.stdout
    assert "Kitchen Island" not in proc.stdout
    private=subprocess.run(cmd+["--private-output",str(output)],
                           text=True,capture_output=True)
    assert private.returncode==0,private.stderr
    assert stat.S_IMODE(output.stat().st_mode)==0o600
    assert UUID1 in output.read_text()
    repeat=subprocess.run(cmd+["--private-output",str(output)],
                          text=True,capture_output=True)
    assert repeat.returncode!=0
    assert output.exists()
