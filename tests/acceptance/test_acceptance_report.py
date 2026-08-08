from __future__ import annotations

import json
from pathlib import Path


def _report() -> dict:
    return json.loads(Path("reports/acceptance-v2.json").read_text(encoding="utf-8"))


def test_acceptance_v2_ma_odrebny_mechaniczny_dowod_dla_kazdego_checku():
    report = _report()
    assert report["schema_version"] == "2.0"
    assert report["status"] == "PASS"
    assert report["total"] == report["pass"]
    assert report["fail"] == 0
    assert report["total"] >= 100
    assert report["test_run"]["suite_exit_code"] == 0
    assert Path(report["test_run"]["junit_artifact"]).is_file()
    assert Path(report["test_run"]["log_artifact"]).is_file()

    checks = report["checks"]
    assert len(checks) == report["total"]
    assert len({item["check_id"] for item in checks}) == len(checks)
    assert len({item["exact_execution"]["junit_testcase"] for item in checks}) == len(checks)
    assert len({item["artifact"] for item in checks}) == len(checks)
    assert all(item["status"] == "PASS" for item in checks)
    assert all(item["verification_level"] == "MECHANICALLY_VERIFIED" for item in checks)
    assert all(len(item["commit_sha"]) == 40 for item in checks)
    assert all(item["exact_assertion"] for item in checks)
    assert all(item["exact_execution"]["run_id"] == report["test_run"]["run_id"] for item in checks)
    assert all(Path(item["artifact"]).is_file() for item in checks)


def test_acceptance_v2_markdown_nie_deklaruje_stalego_80_of_80():
    source = Path("reports/ACCEPTANCE_V2.md").read_text(encoding="utf-8")
    report = _report()
    assert f"{report['pass']}/{report['total']} PASS" in source
    assert "0 FAIL" in source
    assert "80/80" not in source
    assert source.count("| PASS |") == report["pass"]


def test_historyczna_macierz_jest_jawnie_uniewazniona():
    legacy = json.loads(Path("reports/acceptance-80-of-80.json").read_text(encoding="utf-8"))
    assert legacy["status"] == "INVALIDATED"
    assert legacy["valid_as_behavioral_acceptance"] is False
    assert legacy["valid_as_independent_evidence"] is False
    source = Path("reports/ACCEPTANCE_80_OF_80.md").read_text(encoding="utf-8")
    assert "INVALIDATED" in source
    assert "nie jest ważnym acceptance evidence" in source
