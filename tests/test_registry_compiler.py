from __future__ import annotations

import hashlib
import re
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
import yaml

from app.registry_compiler import (
    RegistryError,
    _pliki_pakietu,
    compile_registry,
    oblicz_checksum_pakietu,
    zbuduj_pakiet,
)


def zapisz_registry(root: Path, skills: list[dict] | None = None, tools: list[dict] | None = None) -> Path:
    registry = root / "registry"
    registry.mkdir()
    skills = skills or [
        {
            "id": "test.skill",
            "permission": "GREEN",
            "tools": ["test.run"],
            "forbidden": [],
            "rollback": [],
        }
    ]
    tools = tools or [{"id": "test.run", "permission": "GREEN", "description": "Test"}]
    (registry / "skills.registry.yaml").write_text(
        yaml.safe_dump({"version": 1, "skills": skills}, sort_keys=False), encoding="utf-8"
    )
    (registry / "tools.registry.yaml").write_text(
        yaml.safe_dump({"version": 1, "default": "deny", "tools": tools}, sort_keys=False),
        encoding="utf-8",
    )
    return registry


def manifest(skill_id: str = "test.skill", **changes) -> dict:
    value = {
        "schema_version": "1.0",
        "id": skill_id,
        "nazwa": "Skill testowy",
        "opis": "Wykonuje pełną walidację kontraktu pakietu testowego.",
        "wersja": "1.0.0",
        "kategoria": "testy",
        "wlasciciel": "OsaTechGPT",
        "status": "aktywny",
        "jezyk": "pl-PL",
        "runtime": ["codex", "claude-code", "cursor", "osa-runtime", "cli"],
        "narzedzia": ["test.run"],
        "uprawnienie": "GREEN",
        "systemy_operacyjne": ["windows", "linux", "macos"],
        "zmienne_srodowiskowe": [],
        "wejscia": [
            {
                "nazwa": "repozytorium",
                "typ": "sciezka",
                "wymagane": True,
                "opis": "Ścieżka repozytorium testowego.",
            }
        ],
        "wyjscia": [
            {
                "nazwa": "raport",
                "typ": "markdown",
                "wymagane": True,
                "opis": "Raport z wykonanej walidacji.",
            }
        ],
        "warunki_wstepne": ["Zakres został potwierdzony."],
        "kryteria_zakonczenia": ["Test kontraktowy przechodzi."],
        "dowody": ["testy", "commit_sha"],
        "zabronione": [],
        "rollback": ["przywroc_poprzedni_commit"],
        "zaleznosci": [],
        "testy_kontraktowe": ["manifest_poprawny"],
        "przyklady": ["Uruchom walidację w repozytorium testowym."],
        "checksum_pakietu": "0" * 64,
        "data_aktualizacji": "2026-08-02",
    }
    value.update(changes)
    return value


def zapisz_pakiet(root: Path, value: dict | None = None) -> Path:
    value = value or manifest()
    package = root / "skills" / value["id"]
    package.mkdir(parents=True, exist_ok=True)
    (package / "SKILL.md").write_text(
        f"---\nname: {value['id']}\ndescription: Skill testowy.\n---\n\n# Skill testowy\n",
        encoding="utf-8",
    )
    text = yaml.safe_dump(value, allow_unicode=True, sort_keys=False)
    text = re.sub(
        r"(?m)^checksum_pakietu:.*$",
        f'checksum_pakietu: "{"0" * 64}"',
        text,
    )
    (package / "manifest.yaml").write_text(text, encoding="utf-8")
    checksum = oblicz_checksum_pakietu(package)
    (package / "manifest.yaml").write_text(
        text.replace(f'checksum_pakietu: "{"0" * 64}"', f'checksum_pakietu: "{checksum}"'),
        encoding="utf-8",
    )
    return package


def kompiluj(root: Path):
    return compile_registry(zapisz_registry(root), root / "skills", require_packages=True)


def test_poprawny_registry_i_checksum_sa_deterministyczne(tmp_path):
    zapisz_pakiet(tmp_path)
    first = kompiluj(tmp_path)
    second = compile_registry(tmp_path / "registry", tmp_path / "skills", require_packages=True)
    assert first.checksum == second.checksum
    assert first.raport()["liczba_skillsow"] == 1
    assert first.raport()["aktywne_skillsy"] == 1


def test_pliki_pakietu_sortuje_case_sensitive_posix_niezaleznie_od_platformy(tmp_path: Path) -> None:
    """Pins the exact ordering bug that broke every package checksum on Windows.

    SKILL.md and manifest.yaml only differ in case-sensitive vs. case-fold
    comparison (ASCII 'S' < 'm', but case-folded 'm' < 's'), which is exactly
    why pathlib.WindowsPath (case-insensitive) and pathlib.PosixPath
    (case-sensitive) disagreed on package file order and therefore on the
    resulting SHA-256. This test hard-pins the canonical POSIX order so a
    regression back to a bare `sorted(Path, ...)` fails on any platform,
    not just on Windows.
    """
    package = tmp_path / "skills" / "ordering.probe"
    package.mkdir(parents=True)
    (package / "SKILL.md").write_text("probe skill body\n", encoding="utf-8", newline="\n")
    (package / "manifest.yaml").write_text(
        f'schema_version: "1.0"\nid: ordering.probe\nchecksum_pakietu: "{"0" * 64}"\n',
        encoding="utf-8",
        newline="\n",
    )

    order = [path.name for path in _pliki_pakietu(package)]

    assert order == ["SKILL.md", "manifest.yaml"]


def test_oblicz_checksum_pakietu_matches_known_good_value(tmp_path: Path) -> None:
    """Known-answer test, independent of self-stamping.

    zapisz_pakiet() computes-then-verifies its own checksum on whatever
    machine runs the test, so it can never catch an ordering/platform
    regression by itself. This pins oblicz_checksum_pakietu() against a
    fixed, minimal package -- any future change to file ordering or byte
    canonicalization that alters the algorithm's output fails here on
    every platform.

    The pinned constant is not a magic number: the test rebuilds the
    canonical byte stream literally, from spelled-out bytes, and asserts
    the constant equals that reconstruction *before* comparing it against
    the implementation. A constant that was guessed rather than computed
    therefore fails on the reconstruction assertion, not just on the
    implementation one.

    Note the reconstruction drops manifest.yaml's trailing newline: the
    `\\s*$` tail of the checksum-stamping regex in _kanoniczna_tresc()
    consumes it, so the canonical form of a manifest ends at the closing
    quote of checksum_pakietu. That is the algorithm's actual behaviour
    and this test documents it.
    """
    package = tmp_path / "skills" / "ordering.probe"
    package.mkdir(parents=True)
    (package / "SKILL.md").write_text("probe skill body\n", encoding="utf-8", newline="\n")
    (package / "manifest.yaml").write_text(
        f'schema_version: "1.0"\nid: ordering.probe\nchecksum_pakietu: "{"0" * 64}"\n',
        encoding="utf-8",
        newline="\n",
    )

    # Canonical stream, spelled out independently of app.registry_compiler:
    # POSIX case-sensitive order ('S' < 'm'), then NUL-delimited
    # <relative-path> NUL <canonical-content> NUL per file.
    canonical = (
        b"SKILL.md\x00probe skill body\n\x00"
        b"manifest.yaml\x00"
        b'schema_version: "1.0"\nid: ordering.probe\nchecksum_pakietu: "' + b"0" * 64 + b'"'
        b"\x00"
    )
    expected = hashlib.sha256(canonical).hexdigest()

    assert expected == "10cba4512888e73c550eb311cdff3b72c7a24a1c17595c147b87f68597a451ee"
    assert oblicz_checksum_pakietu(package) == expected


def test_duplikat_skilla_jest_odrzucany(tmp_path):
    record = {"id": "x.skill", "permission": "GREEN", "tools": []}
    registry = zapisz_registry(tmp_path, skills=[record, record])
    with pytest.raises(RegistryError, match="Zduplikowane ID"):
        compile_registry(registry, require_packages=False)


def test_duplikat_narzedzia_jest_odrzucany(tmp_path):
    tool = {"id": "test.run", "permission": "GREEN"}
    registry = zapisz_registry(tmp_path, tools=[tool, tool])
    with pytest.raises(RegistryError, match="Zduplikowane ID"):
        compile_registry(registry, require_packages=False)


def test_nieznane_narzedzie_jest_odrzucane(tmp_path):
    skills = [{"id": "test.skill", "permission": "GREEN", "tools": ["brak.tool"]}]
    registry = zapisz_registry(tmp_path, skills=skills)
    with pytest.raises(RegistryError, match="Nieznane ID narzędzi"):
        compile_registry(registry, require_packages=False)


def test_brak_manifestu_jest_odrzucany(tmp_path):
    registry = zapisz_registry(tmp_path)
    (tmp_path / "skills").mkdir()
    with pytest.raises(RegistryError, match="Brak manifestów"):
        compile_registry(registry, tmp_path / "skills", require_packages=True)


def test_nieznana_zaleznosc_jest_odrzucana(tmp_path):
    zapisz_pakiet(tmp_path, manifest(zaleznosci=["brak.skill"]))
    with pytest.raises(RegistryError, match="Nieznane zależności"):
        kompiluj(tmp_path)


def test_cykl_zaleznosci_jest_odrzucany(tmp_path):
    skills = [
        {"id": "a.skill", "permission": "GREEN", "tools": ["test.run"]},
        {"id": "b.skill", "permission": "GREEN", "tools": ["test.run"]},
    ]
    zapisz_registry(tmp_path, skills=skills)
    zapisz_pakiet(tmp_path, manifest("a.skill", zaleznosci=["b.skill"]))
    zapisz_pakiet(tmp_path, manifest("b.skill", zaleznosci=["a.skill"]))
    with pytest.raises(RegistryError, match="Cykliczna zależność"):
        compile_registry(tmp_path / "registry", tmp_path / "skills", require_packages=True)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("wersja", "wersja-jeden", "SemVer"),
        ("jezyk", "en-US", "pl-PL"),
        ("runtime", ["nieznany-runtime"], "runtime"),
    ],
)
def test_niepoprawne_pola_manifestu_sa_odrzucane(tmp_path, field, value, message):
    zapisz_pakiet(tmp_path, manifest(**{field: value}))
    with pytest.raises(RegistryError, match=message):
        kompiluj(tmp_path)


def test_konflikt_zabronione_rollback_jest_odrzucany(tmp_path):
    zapisz_pakiet(
        tmp_path,
        manifest(zabronione=["usun_produkcje"], rollback=["usun_produkcje"]),
    )
    with pytest.raises(RegistryError, match="kolidują"):
        kompiluj(tmp_path)


def test_bledny_checksum_jest_odrzucany(tmp_path):
    package = zapisz_pakiet(tmp_path)
    current = (package / "manifest.yaml").read_text(encoding="utf-8")
    (package / "manifest.yaml").write_text(
        re.sub(r'checksum_pakietu: "[0-9a-f]{64}"', f'checksum_pakietu: "{"f" * 64}"', current),
        encoding="utf-8",
    )
    with pytest.raises(RegistryError, match="Błędny checksum"):
        kompiluj(tmp_path)


def test_plik_spoza_dozwolonego_katalogu_jest_odrzucany(tmp_path):
    package = zapisz_pakiet(tmp_path)
    (package / "sekret.txt").write_text("niedozwolony", encoding="utf-8")
    with pytest.raises(RegistryError, match="Niedozwolony plik"):
        kompiluj(tmp_path)


def test_pakowanie_jest_deterministyczne(tmp_path):
    zapisz_pakiet(tmp_path)
    first, first_sha = zbuduj_pakiet("test.skill", tmp_path / "skills")
    second, second_sha = zbuduj_pakiet("test.skill", tmp_path / "skills")
    assert first == second
    assert first_sha == second_sha
    with zipfile.ZipFile(BytesIO(first)) as archive:
        assert archive.namelist() == ["SKILL.md", "manifest.yaml"]
