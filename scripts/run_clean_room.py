from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parents[1]
REPORTS = ROOT / "reports"


def wolny_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def uruchom(command: list[str], *, cwd: Path, env: dict[str, str]) -> dict[str, str | int]:
    completed = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise RuntimeError(
            f"Komenda zakończyła się kodem {completed.returncode}: {' '.join(command)}\n"
            f"{completed.stdout}{completed.stderr}"
        )
    return {
        "command": " ".join(command).replace(str(cwd.parent), "<clean-room>"),
        "exit_code": completed.returncode,
        "stdout": completed.stdout.strip().replace(str(cwd.parent), "<clean-room>"),
    }


def api(url: str, path: str, key: str | None = None) -> dict:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    request = urllib.request.Request(url + path, headers=headers)
    with urllib.request.urlopen(request, timeout=3) as response:
        return json.loads(response.read())


def czekaj_na_health(url: str) -> dict:
    last_error = None
    for _ in range(60):
        try:
            return api(url, "/health")
        except (OSError, urllib.error.URLError) as exc:
            last_error = exc
            time.sleep(0.25)
    raise RuntimeError(f"Backend clean-room nie osiągnął health: {last_error}")


def start_backend(python: Path, runtime: Path, env: dict[str, str], log_path: Path):
    log = log_path.open("ab")
    process = subprocess.Popen(
        [str(python), "-m", "app.start"],
        cwd=runtime,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    return process, log


def stop_backend(process: subprocess.Popen, log) -> None:
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    log.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Uruchamia odtwarzalną walidację clean-room.")
    parser.add_argument("--json-output", type=Path, default=REPORTS / "clean-room.json")
    parser.add_argument("--markdown-output", type=Path, default=REPORTS / "CLEAN_ROOM.md")
    args = parser.parse_args(argv)
    REPORTS.mkdir(exist_ok=True)
    steps: list[dict[str, object]] = []
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    commit_sha = head.stdout.strip()
    if head.returncode != 0 or len(commit_sha) != 40:
        raise RuntimeError("Clean-room wymaga jednoznacznego commit SHA")
    tree_status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    working_tree_clean = tree_status.returncode == 0 and not tree_status.stdout.strip()
    with tempfile.TemporaryDirectory(prefix="osa-clean-room-") as temp_name:
        temp = Path(temp_name)
        # sys.base_prefix, not sys.executable: on a system with multiple
        # Python versions sharing one prefix (e.g. Debian's /usr with both
        # python3.11 and python3.12 under /usr/bin), base_prefix/bin/python
        # resolves to whichever version happens to be the "python3" default,
        # not necessarily the interpreter actually running this venv. Use
        # the currently running interpreter directly instead.
        build_python = Path(sys.executable)
        build_source = temp / "source"
        shutil.copytree(
            ROOT,
            build_source,
            ignore=shutil.ignore_patterns(
                ".git",
                ".venv",
                ".coverage",
                "build",
                "reports",
                "*.egg-info",
                "__pycache__",
                ".pytest_cache",
                ".mypy_cache",
                ".ruff_cache",
            ),
        )
        dist = temp / "dist"
        dist.mkdir()
        build = subprocess.run(
            [
                str(build_python),
                "-m",
                "pip",
                "wheel",
                "--no-cache-dir",
                "--no-deps",
                "--no-index",
                "--no-build-isolation",
                "--wheel-dir",
                str(dist),
                ".",
            ],
            cwd=build_source,
            capture_output=True,
            text=True,
            check=False,
        )
        if build.returncode != 0:
            raise RuntimeError(build.stdout + build.stderr)
        wheel = next(dist.glob("osa_execution_force-*.whl"))
        steps.append({"krok": "build_wheel", "wynik": "PASS", "artifact": wheel.name})

        venv = temp / "venv"
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        current_site = Path(sysconfig.get_paths()["purelib"])
        clean_site_result = subprocess.run(
            [str(python), "-c", "import sysconfig;print(sysconfig.get_paths()['purelib'])"],
            capture_output=True,
            text=True,
            check=True,
        )
        clean_site = Path(clean_site_result.stdout.strip())
        for source in current_site.iterdir():
            if source.name.startswith(("__editable__", "osa_execution_force-")) or source.name == "app":
                continue
            target = clean_site / source.name
            if source.is_dir():
                shutil.copytree(source, target, dirs_exist_ok=True)
            elif not target.exists():
                shutil.copy2(source, target)
        runtime = temp / "runtime"
        runtime.mkdir()
        for name in ("registry", "skills", "policies", "migrations"):
            shutil.copytree(ROOT / name, runtime / name)
        shutil.copy2(ROOT / "alembic.ini", runtime / "alembic.ini")

        proxy_names = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"}
        base_env = {key: value for key, value in os.environ.items() if key.upper() not in proxy_names}
        base_env["NO_PROXY"] = "127.0.0.1,localhost"
        base_env["no_proxy"] = "127.0.0.1,localhost"
        steps.append(
            {
                "krok": "install_wheel",
                "wynik": "PASS",
                **uruchom(
                    [
                        str(python),
                        "-m",
                        "pip",
                        "install",
                        "--no-cache-dir",
                        "--no-deps",
                        "--no-index",
                        str(wheel),
                    ],
                    cwd=runtime,
                    env=base_env,
                ),
            }
        )
        steps.append(
            {
                "krok": "validate_registry",
                "wynik": "PASS",
                **uruchom([str(python), "-m", "app.cli", "validate-registry"], cwd=runtime, env=base_env),
            }
        )

        port = wolny_port()
        api_key = "clean-room-actions-key-0123456789abcdef"
        url = f"http://127.0.0.1:{port}"
        env = base_env | {
            "OSA_ENVIRONMENT": "development",
            "OSA_DATABASE_URL": f"sqlite:///{temp / 'clean-room.db'}",
            "OSA_ACTIONS_API_KEY": api_key,
            "OSA_APPROVAL_SIGNING_SECRET": "clean-room-approval-secret-0123456789abcdef",
            "OSA_PORT": str(port),
            "OSA_SKILLS_API_URL": url,
            "OSA_SKILLS_API_KEY": api_key,
        }
        log_path = temp / "backend.log"
        process, log = start_backend(python, runtime, env, log_path)
        try:
            try:
                health = czekaj_na_health(url)
            except RuntimeError as exc:
                log.flush()
                backend_error = log_path.read_text(encoding="utf-8", errors="replace")
                raise RuntimeError(f"{exc}\nLog backendu:\n{backend_error}") from exc
            steps.append({"krok": "health", "wynik": "PASS", "status": health["status"]})
            skills = api(url, "/api/v1/skills", api_key)
            if len(skills) != 27:
                raise RuntimeError("Clean-room API nie zwróciło 27 skillsów")
            steps.append({"krok": "lista_skillsow", "wynik": "PASS", "liczba": len(skills)})

            target = temp / "installed-skills"
            cache = temp / "cache"
            cli = [
                str(python),
                "-m",
                "app.installer",
                "--runtime",
                "cli",
                "--katalog",
                str(target),
                "--cache",
                str(cache),
            ]
            skill_id = "backend.platform-engineering"
            for step_name, arguments in (
                ("instalacja", ["zainstaluj", skill_id]),
                ("uzycie_weryfikacja", ["sprawdz", skill_id]),
                ("aktualizacja", ["aktualizuj", skill_id]),
            ):
                steps.append(
                    {
                        "krok": step_name,
                        "wynik": "PASS",
                        **uruchom(cli + arguments, cwd=runtime, env=env),
                    }
                )

            removed = uruchom(cli + ["usun", skill_id], cwd=runtime, env=env)
            removed_stdout = removed["stdout"]
            if not isinstance(removed_stdout, str):
                raise RuntimeError("CLI usunięcia nie zwróciło tekstowego JSON")
            removed_payload = json.loads(removed_stdout)
            backup = Path(removed_payload["backup"].replace("<clean-room>", str(temp)))
            steps.append({"krok": "usuniecie", "wynik": "PASS", **removed})

            restore_code = (
                "import json,sys;from pathlib import Path;"
                "from app.adapters import GenericFilesystemAdapter;"
                "a=GenericFilesystemAdapter(Path(sys.argv[1]));"
                "print(json.dumps(a.przywroc(sys.argv[2],Path(sys.argv[3])).jako_dict(),ensure_ascii=False))"
            )
            steps.append(
                {
                    "krok": "rollback_restore",
                    "wynik": "PASS",
                    **uruchom(
                        [str(python), "-c", restore_code, str(target), skill_id, str(backup)],
                        cwd=runtime,
                        env=env,
                    ),
                }
            )
            remove_restored_code = (
                "import sys;from pathlib import Path;"
                "from app.adapters import GenericFilesystemAdapter;"
                "GenericFilesystemAdapter(Path(sys.argv[1])).odinstaluj(sys.argv[2])"
            )
            uruchom(
                [str(python), "-c", remove_restored_code, str(target), skill_id],
                cwd=runtime,
                env=env,
            )
            steps.append(
                {
                    "krok": "offline_cache",
                    "wynik": "PASS",
                    **uruchom(cli + ["zainstaluj", skill_id, "--offline"], cwd=runtime, env=env),
                }
            )

            score = api(url, "/api/v1/scorecard", api_key)
            if score["points"] != 0:
                raise RuntimeError("Czysta baza nie może seedować scorecardu")
            steps.append({"krok": "brak_seedowania_scorecardu", "wynik": "PASS", "points": 0})
        finally:
            stop_backend(process, log)

        process, log = start_backend(python, runtime, env, log_path)
        try:
            health = czekaj_na_health(url)
            steps.append({"krok": "restart_backendu", "wynik": "PASS", "status": health["status"]})
        finally:
            stop_backend(process, log)

        backend_log = log_path.read_text(encoding="utf-8", errors="replace")
        if "Running upgrade 20260802_0001 -> 20260808_0002" not in backend_log:
            raise RuntimeError("Log clean-room nie potwierdził migracji Alembic")
        if "Running upgrade 20260808_0002 -> 20260808_0003" not in backend_log:
            raise RuntimeError("Log clean-room nie potwierdził migracji durable resume v2")
        steps.append({"krok": "migracja_przed_startem", "wynik": "PASS"})

    payload = {
        "status": "PASS",
        "commit_sha": commit_sha,
        "working_tree_clean_before_execution": working_tree_clean,
        "liczba_krokow": len(steps),
        "kroki": steps,
    }
    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# Walidacja clean-room",
        "",
        f"Commit: `{commit_sha}`",
        f"Czyste drzewo przed wykonaniem: `{working_tree_clean}`",
        "",
        f"Wynik: **{payload['status']}**",
        "",
        "| Krok | Wynik |",
        "|---|---:|",
        *[f"| {step['krok']} | {step['wynik']} |" for step in steps],
    ]
    args.markdown_output.parent.mkdir(parents=True, exist_ok=True)
    args.markdown_output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "kroki": len(steps)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
