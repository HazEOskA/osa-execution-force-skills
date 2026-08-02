import json
from pathlib import Path


def test_clean_room_potwierdza_pelny_cykl_i_brak_seedowania():
    report = json.loads(Path("reports/clean-room.json").read_text(encoding="utf-8"))
    assert report["status"] == "PASS"
    steps = {item["krok"]: item for item in report["kroki"]}
    required = {
        "build_wheel",
        "install_wheel",
        "validate_registry",
        "health",
        "lista_skillsow",
        "instalacja",
        "uzycie_weryfikacja",
        "aktualizacja",
        "usuniecie",
        "rollback_restore",
        "offline_cache",
        "brak_seedowania_scorecardu",
        "restart_backendu",
        "migracja_przed_startem",
    }
    assert required <= set(steps)
    assert all(steps[name]["wynik"] == "PASS" for name in required)
    assert steps["brak_seedowania_scorecardu"]["points"] == 0
