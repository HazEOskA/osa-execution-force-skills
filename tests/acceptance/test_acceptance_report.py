from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


def test_macierz_ma_dokladnie_80_niezaleznych_kontroli_pass():
    report = json.loads(Path("reports/acceptance-80-of-80.json").read_text(encoding="utf-8"))
    assert report["total"] == report["pass"] == 80
    assert report["fail"] == 0
    assert report["status"] == "PASS"
    checks = report["checks"]
    assert len(checks) == len({item["id"] for item in checks}) == 80
    assert all(item["status"] == "PASS" for item in checks)
    assert all(
        item[field]
        for item in checks
        for field in (
            "id",
            "nazwa",
            "wymaganie",
            "procedura",
            "oczekiwany_wynik",
            "wynik_faktyczny",
            "artifact",
        )
    )
    assert all(Path(item["artifact"]).is_file() for item in checks)

    counts = Counter(item["id"].split("-", 1)[0] for item in checks)
    assert counts == {"A": 12, "B": 8, "C": 12, "D": 10, "E": 8, "F": 10, "G": 8, "H": 7, "I": 5}


def test_raport_markdown_pokazuje_80_pass_i_zero_fail():
    source = Path("reports/ACCEPTANCE_80_OF_80.md").read_text(encoding="utf-8")
    assert "80/80 PASS" in source
    assert "0 FAIL" in source
    assert source.count("| PASS |") == 80
