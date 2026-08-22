"""Installer refusals: every way a package can fail to be trustworthy.

The installer is the one component that takes bytes from outside the process
and writes them into a runtime directory. So its interesting behaviour is
refusal: a download that failed, a cache entry whose archive no longer hashes
to its recorded digest, an archive that is too large or has too many files, a
dependency cycle, a runtime the package does not support. Anything it accepts
by mistake becomes code on disk.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from app.adapters import GenericFilesystemAdapter
from app.installer import (
    MAKSYMALNA_LICZBA_PLIKOW,
    MAKSYMALNY_ROZMIAR_ARCHIWUM,
    MAKSYMALNY_ROZMIAR_ROZPAKOWANY,
    BladInstalatora,
    CachePakietow,
    Instalator,
    RepozytoriumHttp,
    _bezpiecznie_rozpakuj,
    _repo_z_env,
    _semver_tuple,
    _sprawdz_skill_id,
    main,
)

SKILL = "backend.platform-engineering"


# --- identifier and version parsing -----------------------------------------


@pytest.mark.parametrize("skill_id", ["Bad Id", "../escape", "", "UPPER"])
def test_a_malformed_skill_id_is_refused_before_any_io(skill_id):
    with pytest.raises(BladInstalatora, match="Niepoprawny identyfikator"):
        _sprawdz_skill_id(skill_id)


def test_a_version_that_is_not_semver_sorts_below_every_real_version():
    assert _semver_tuple("not-a-version") == (-1, -1, -1, "not-a-version")
    assert _semver_tuple("1.2.3") == (1, 2, 3, "")
    assert _semver_tuple("1.2.3-rc1") == (1, 2, 3, "rc1")
    assert _semver_tuple("not-a-version") < _semver_tuple("0.0.1")


# --- download ----------------------------------------------------------------


def _repository(handler) -> RepozytoriumHttp:
    repository = RepozytoriumHttp("https://skills.test", "key")
    repository._client = httpx.Client(base_url="https://skills.test", transport=httpx.MockTransport(handler))
    return repository


def test_a_failed_download_is_reported_as_an_installer_error():
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "unavailable"})

    with pytest.raises(BladInstalatora, match="Nie można pobrać pakietu"):
        _repository(_handler).download(SKILL)


@pytest.mark.parametrize("digest", [None, "not-a-sha", "A" * 64])
def test_a_download_without_a_usable_archive_digest_is_refused(digest):
    def _handler(request: httpx.Request) -> httpx.Response:
        headers = {"X-Package-SHA256": digest} if digest is not None else {}
        return httpx.Response(200, content=b"payload", headers=headers)

    with pytest.raises(BladInstalatora, match="poprawnego SHA-256"):
        _repository(_handler).download(SKILL)


# --- cache -------------------------------------------------------------------


@pytest.fixture
def cache(tmp_path: Path) -> CachePakietow:
    return CachePakietow(tmp_path / "cache")


def test_a_cache_directory_for_a_non_semver_version_is_refused(cache: CachePakietow):
    with pytest.raises(BladInstalatora, match="Niepoprawna wersja SemVer"):
        cache._katalog(SKILL, "not-a-version")


def test_a_cache_entry_whose_archive_no_longer_hashes_is_refused(cache: CachePakietow):
    archive = b"original package bytes"
    digest = hashlib.sha256(archive).hexdigest()
    manifest = {"id": SKILL, "wersja": "1.0.0", "checksum_pakietu": "0" * 64, "runtime": ["cli"]}
    cache.zapisz(manifest, archive, digest)
    directory = cache._katalog(SKILL, "1.0.0")
    (directory / "pakiet.zip").write_bytes(b"tampered package bytes")
    with pytest.raises(BladInstalatora, match="Cache pakietu jest niepoprawny"):
        cache.pobierz(SKILL, "1.0.0")


def test_a_cache_entry_with_unreadable_metadata_is_refused(cache: CachePakietow):
    archive = b"package"
    cache.zapisz(
        {"id": SKILL, "wersja": "1.0.0", "checksum_pakietu": "0" * 64, "runtime": ["cli"]},
        archive,
        hashlib.sha256(archive).hexdigest(),
    )
    directory = cache._katalog(SKILL, "1.0.0")
    (directory / "meta.json").write_text("{ not json", encoding="utf-8")
    with pytest.raises(BladInstalatora, match="Cache pakietu jest niepoprawny"):
        cache.pobierz(SKILL, "1.0.0")


def test_an_absent_skill_is_not_silently_installed_from_cache(cache: CachePakietow):
    with pytest.raises(BladInstalatora, match="Brak skilla w cache offline"):
        cache.pobierz(SKILL, None)


# --- archive extraction limits ----------------------------------------------


def _zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, payload in entries.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def test_an_archive_over_the_size_limit_is_refused(tmp_path: Path):
    with pytest.raises(BladInstalatora, match="maksymalny rozmiar archiwum"):
        _bezpiecznie_rozpakuj(b"x" * (MAKSYMALNY_ROZMIAR_ARCHIWUM + 1), tmp_path)


def test_an_archive_with_too_many_files_is_refused(tmp_path: Path):
    archive = _zip({f"file-{index}.txt": b"x" for index in range(MAKSYMALNA_LICZBA_PLIKOW + 1)})
    with pytest.raises(BladInstalatora, match="zbyt wiele plików"):
        _bezpiecznie_rozpakuj(archive, tmp_path)


def test_an_archive_that_expands_past_the_limit_is_refused(tmp_path: Path):
    # Deflated on purpose: a zip bomb is small on disk and only dangerous
    # once expanded, which is exactly the limit under test.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as handle:
        handle.writestr("big.bin", b"0" * (MAKSYMALNY_ROZMIAR_ROZPAKOWANY + 1))
    archive = buffer.getvalue()
    assert len(archive) < MAKSYMALNY_ROZMIAR_ARCHIWUM
    with pytest.raises(BladInstalatora, match="limit po rozpakowaniu"):
        _bezpiecznie_rozpakuj(archive, tmp_path)


def test_a_corrupt_archive_is_refused(tmp_path: Path):
    with pytest.raises(BladInstalatora, match="Nie można bezpiecznie rozpakować ZIP"):
        _bezpiecznie_rozpakuj(b"definitely not a zip file", tmp_path)


@pytest.mark.parametrize("name", ["../escape.txt", "/absolute.txt", "dir\\windows.txt", ""])
def test_an_unsafe_path_inside_the_archive_is_refused(tmp_path: Path, name: str):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo(name or "placeholder")
        if not name:
            info.filename = ""
        archive.writestr(info, b"payload")
    archive_bytes = buffer.getvalue()
    if "\\" in name:
        # ZipInfo normalizes the host separator to '/' on Windows. Replace the
        # equal-length filename bytes in both ZIP headers so this case really
        # presents a raw backslash to the extractor on every platform.
        archive_bytes = archive_bytes.replace(
            name.replace("\\", "/").encode(),
            name.encode(),
        )
    with pytest.raises(BladInstalatora, match="Niebezpieczna ścieżka w ZIP"):
        _bezpiecznie_rozpakuj(archive_bytes, tmp_path)


def test_directory_entries_are_skipped_rather_than_written_as_files(tmp_path: Path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("nested/"), b"")
        archive.writestr("nested/file.txt", b"payload")
    _bezpiecznie_rozpakuj(buffer.getvalue(), tmp_path)
    assert (tmp_path / "nested" / "file.txt").read_bytes() == b"payload"


# --- offline dependency planning --------------------------------------------


def _installer(tmp_path: Path, repository=None):
    adapter = GenericFilesystemAdapter(tmp_path / "runtime" / "skills")
    cache = CachePakietow(tmp_path / "cache")
    return Instalator(repository, adapter, cache), cache


def _cache_package(cache: CachePakietow, skill_id: str, **manifest_overrides) -> None:
    archive = _zip({f"{skill_id}/SKILL.md": b"# skill\n"})
    manifest = {
        "id": skill_id,
        "wersja": "1.0.0",
        "checksum_pakietu": "0" * 64,
        "runtime": ["cli"],
        "zaleznosci": [],
    }
    manifest.update(manifest_overrides)
    cache.zapisz(manifest, archive, hashlib.sha256(archive).hexdigest())


def test_a_dependency_cycle_in_the_offline_cache_is_refused(tmp_path: Path):
    installer, cache = _installer(tmp_path)
    _cache_package(cache, "alpha.one", zaleznosci=["beta.two"])
    _cache_package(cache, "beta.two", zaleznosci=["alpha.one"])
    with pytest.raises(BladInstalatora, match="cykliczną zależność"):
        installer.zainstaluj("alpha.one", offline=True, dry_run=True)


def test_a_package_that_does_not_support_this_runtime_is_refused(tmp_path: Path):
    installer, cache = _installer(tmp_path)
    _cache_package(cache, "alpha.one", runtime=["codex"])
    with pytest.raises(BladInstalatora, match="Runtime nie jest wspierany"):
        installer.zainstaluj("alpha.one", offline=True, dry_run=True)


def test_dependencies_are_planned_before_their_dependents(tmp_path: Path):
    installer, cache = _installer(tmp_path)
    _cache_package(cache, "alpha.one", zaleznosci=["beta.two"])
    _cache_package(cache, "beta.two")
    plan = installer.zainstaluj("alpha.one", offline=True, dry_run=True)
    assert [item["skill_id"] for item in plan["operacje"]] == ["beta.two", "alpha.one"]


def test_installing_online_without_a_backend_is_refused(tmp_path: Path):
    installer, _ = _installer(tmp_path)
    with pytest.raises(BladInstalatora, match="Brak połączenia z backendem"):
        installer.zainstaluj(SKILL)


# --- CLI environment wiring --------------------------------------------------


def test_the_repository_requires_an_api_key(monkeypatch):
    monkeypatch.delenv("OSA_SKILLS_API_KEY", raising=False)
    with pytest.raises(BladInstalatora, match="OSA_SKILLS_API_KEY"):
        _repo_z_env()
    assert _repo_z_env(wymagane=False) is None


def test_the_repository_defaults_to_the_local_backend(monkeypatch):
    monkeypatch.setenv("OSA_SKILLS_API_KEY", "key")
    monkeypatch.delenv("OSA_SKILLS_API_URL", raising=False)
    repository = _repo_z_env()
    assert repository is not None
    assert repository.zrodlo == "http://127.0.0.1:8643"


def test_the_cli_reports_a_refusal_as_a_json_failure(tmp_path: Path, capsys):
    exit_code = main(
        [
            "--runtime",
            "cli",
            "--katalog",
            str(tmp_path / "runtime"),
            "--cache",
            str(tmp_path / "cache"),
            "zainstaluj",
            "definitely.missing",
            "--offline",
        ]
    )
    assert exit_code == 1
    payload = json.loads(capsys.readouterr().err)
    assert payload["wynik"] == "FAIL"
    assert payload["blad"]
