from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Generator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import yaml
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, create_engine, event, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from app.distribution import (
    BladDystrybucji,
    PlanInstalacjiIn,
    Runtime,
    WeryfikacjaInstalacjiIn,
    lista_skillsow,
    plan_instalacji,
    publiczny_manifest,
    sprawdz_aktualizacje,
    szczegoly_skilla,
    zweryfikuj_instalacje,
)
from app.registry_compiler import RegistryError, compile_registry
from app.registry_compiler import zbuduj_pakiet as zbuduj_pakiet_skilla
from app.security import SecurityMiddleware

__all__ = ["RegistryError", "compile_registry"]

Permission = Literal["GREEN", "YELLOW", "RED", "BLACK"]
MissionStatus = Literal["PLANNED", "ACTIVE", "COMPLETED", "BLOCKED", "FAILED"]
PERMISSION_RANK = {"GREEN": 0, "YELLOW": 1, "RED": 2, "BLACK": 3}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="OSA_", extra="ignore")
    environment: str = "development"
    database_url: str = "sqlite:///./osa_execution_force.db"
    actions_api_key: str = "development-only-actions-key-change-me"
    approval_signing_secret: str = "development-only-approval-secret-change-me"
    registry_dir: Path = Path("registry")
    cors_origins: list[str] = ["http://127.0.0.1:8643", "http://localhost:8643"]
    rate_limit_per_minute: int = Field(default=120, ge=1, le=100_000)
    max_request_bytes: int = Field(default=2_097_152, ge=1_024, le=104_857_600)

    @model_validator(mode="after")
    def bezpieczna_produkcja(self) -> Settings:
        if self.environment.lower() != "production":
            return self
        if not self.database_url.startswith(("postgresql://", "postgresql+psycopg://")):
            raise ValueError("Produkcja wymaga bazy PostgreSQL")
        placeholders = ("development-only", "replace-with")
        for name, secret in {
            "OSA_ACTIONS_API_KEY": self.actions_api_key,
            "OSA_APPROVAL_SIGNING_SECRET": self.approval_signing_secret,
        }.items():
            if len(secret) < 32 or secret.startswith(placeholders):
                raise ValueError(f"{name} musi być silnym sekretem przekazanym przez środowisko")
        if not self.cors_origins:
            raise ValueError("Produkcja wymaga jawnej listy OSA_CORS_ORIGINS")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid4())


settings = get_settings()
engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if settings.database_url.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class Mission(Base):
    __tablename__ = "missions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(200))
    goal: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="PLANNED", index=True)
    skill_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    difficulty: Mapped[int] = mapped_column(Integer, default=2)
    timebox_minutes: Mapped[int] = mapped_column(Integer, default=90)
    done_criteria: Mapped[list[str]] = mapped_column(JSON, default=list)
    evidence_required: Mapped[list[str]] = mapped_column(JSON, default=list)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_step: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Evidence(Base):
    __tablename__ = "evidence"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    mission_id: Mapped[str] = mapped_column(ForeignKey("missions.id", ondelete="RESTRICT"), index=True)
    skill_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    evidence_type: Mapped[str] = mapped_column(String(48))
    source: Mapped[str] = mapped_column(String(64))
    result: Mapped[str] = mapped_column(String(24), index=True)
    demonstrated_level: Mapped[int] = mapped_column(Integer)
    verification_status: Mapped[str] = mapped_column(String(24), index=True)
    artifact_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    command: Mapped[str | None] = mapped_column(Text, nullable=True)
    cwd: Mapped[str | None] = mapped_column(Text, nullable=True)
    exit_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stdout: Mapped[str | None] = mapped_column(Text, nullable=True)
    stderr: Mapped[str | None] = mapped_column(Text, nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), index=True)
    execution_id: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[str] = mapped_column(String(128))
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    action: Mapped[str] = mapped_column(String(100))
    environment: Mapped[str] = mapped_column(String(40))
    commit_sha: Mapped[str] = mapped_column(String(64))
    operation_hash: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Rollback(Base):
    __tablename__ = "rollbacks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    mission_id: Mapped[str] = mapped_column(ForeignKey("missions.id", ondelete="RESTRICT"), index=True)
    rollback_type: Mapped[str] = mapped_column(String(48))
    target: Mapped[str] = mapped_column(Text)
    environment: Mapped[str] = mapped_column(String(40))
    commit_sha: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="PLANNED")
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


@event.listens_for(Evidence, "before_update")
def _deny_evidence_update(*_: object) -> None:
    raise RuntimeError("Rejestr dowodów jest append-only: operacja UPDATE zabroniona")


@event.listens_for(Evidence, "before_delete")
def _deny_evidence_delete(*_: object) -> None:
    raise RuntimeError("Rejestr dowodów jest append-only: operacja DELETE zabroniona")


class MissionIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    goal: str = Field(min_length=3)
    status: MissionStatus = "PLANNED"
    skill_ids: list[str] = Field(min_length=1)
    difficulty: int = Field(default=2, ge=1, le=5)
    timebox_minutes: int = Field(default=90, ge=15, le=1440)
    done_criteria: list[str] = Field(default_factory=list)
    evidence_required: list[str] = Field(default_factory=list)


class MissionPatch(BaseModel):
    status: MissionStatus | None = None
    outcome: str | None = None
    next_step: str | None = None


class EvidenceIn(BaseModel):
    mission_id: str
    skill_ids: list[str] = Field(min_length=1)
    evidence_type: str = Field(min_length=2, max_length=48)
    source: str = Field(min_length=2, max_length=64)
    result: Literal["PASS", "PARTIAL", "BLOCKED", "FAILED"]
    demonstrated_level: int = Field(ge=1, le=5)
    verification_status: Literal["VERIFIED", "UNVERIFIED", "REJECTED"]
    artifact_url: HttpUrl | None = None
    commit_sha: str | None = Field(default=None, min_length=7, max_length=64)
    command: str | None = None
    cwd: str | None = None
    exit_code: int | None = None
    stdout: str | None = None
    stderr: str | None = None
    trace_id: str = Field(min_length=8, max_length=64)
    execution_id: str = Field(min_length=8, max_length=64)
    actor_id: str = Field(min_length=1, max_length=128)


class PermissionIn(BaseModel):
    skill: Permission
    tool: Permission
    environment: Permission
    action: Permission
    data_sensitivity: Permission


class ApprovalIn(BaseModel):
    action: str
    environment: str
    commit_sha: str = Field(min_length=7, max_length=64)
    operation_hash: str = Field(min_length=64, max_length=64)
    actor_id: str
    ttl_seconds: int = Field(default=300, ge=30, le=3600)


class ApprovalUse(BaseModel):
    token: str
    action: str
    environment: str
    commit_sha: str
    operation_hash: str
    actor_id: str


class RollbackPlan(BaseModel):
    mission_id: str
    rollback_type: Literal["APPLICATION", "CONFIGURATION", "DATABASE_FORWARD_FIX", "TRAFFIC_SWITCH"]
    target: str
    environment: str
    commit_sha: str = Field(min_length=7, max_length=64)
    idempotency_key: str = Field(min_length=8, max_length=128)


class RollbackRun(BaseModel):
    rollback_id: str
    approval_token: str
    operation_hash: str = Field(min_length=64, max_length=64)
    actor_id: str


def resolve_permission(value: PermissionIn) -> dict[str, Any]:
    effective = max(
        [value.skill, value.tool, value.environment, value.action, value.data_sensitivity],
        key=PERMISSION_RANK.__getitem__,
    )
    return {
        "effective_permission": effective,
        "allowed": effective == "GREEN",
        "reason": "BLACK oznacza twardą odmowę"
        if effective == "BLACK"
        else "GREEN jest autonomiczne; YELLOW i RED wymagają bramki",
    }


def require_api_key(authorization: str | None = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Brak Bearer API key")
    if not hmac.compare_digest(authorization[7:].strip(), get_settings().actions_api_key):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Niepoprawny API key")
    return "osa"


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def issue_approval(db: Session, value: ApprovalIn) -> str:
    approval_id = new_id()
    expires = utcnow() + timedelta(seconds=value.ttl_seconds)
    payload = value.model_dump(exclude={"ttl_seconds"}) | {
        "approval_id": approval_id,
        "exp": int(expires.timestamp()),
    }
    encoded = _b64(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    signature = _b64(
        hmac.new(get_settings().approval_signing_secret.encode(), encoded.encode(), hashlib.sha256).digest()
    )
    db.add(Approval(id=approval_id, expires_at=expires, **value.model_dump(exclude={"ttl_seconds"})))
    db.commit()
    return f"{encoded}.{signature}"


def consume_approval(db: Session, value: ApprovalUse) -> Approval:
    try:
        encoded, signature = value.token.split(".", 1)
        expected = _b64(
            hmac.new(
                get_settings().approval_signing_secret.encode(), encoded.encode(), hashlib.sha256
            ).digest()
        )
        if not hmac.compare_digest(signature, expected):
            raise ValueError("Niepoprawny podpis approval")
        payload = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("Niepoprawny format tokenu approval") from exc
    for key in ("action", "environment", "commit_sha", "operation_hash", "actor_id"):
        if payload.get(key) != getattr(value, key):
            raise ValueError("Niezgodne związanie approval")
    if payload.get("exp", 0) < int(utcnow().timestamp()):
        raise ValueError("Approval wygasł")
    record = db.get(Approval, payload.get("approval_id"))
    if not record:
        raise ValueError("Nie znaleziono approval")
    if record.consumed_at:
        raise ValueError("Odrzucono ponowne użycie approval")
    record.consumed_at = utcnow()
    db.commit()
    db.refresh(record)
    return record


def mission_dict(item: Mission) -> dict[str, Any]:
    return {column.name: getattr(item, column.name) for column in Mission.__table__.columns}


def evidence_dict(item: Evidence) -> dict[str, Any]:
    return {column.name: getattr(item, column.name) for column in Evidence.__table__.columns}


SCORE_DOMAINS = {
    "systems_architecture": ["systems.architecture", "distributed-systems.design"],
    "backend_engineering": ["backend.platform-engineering"],
    "frontend_engineering": ["frontend.system-engineering"],
    "database_data_architecture": ["database.data-architecture", "migration.zero-downtime"],
    "git_discipline": ["git.source-of-truth"],
    "testing_quality": ["testing.strategy", "audit.anti-shortcut"],
    "cicd_deployment": ["ci.quality-gates", "release.preview", "release.production"],
    "linux_infrastructure": ["sre.reliability-engineering", "tools.capability-broker"],
    "sre_recovery": ["sre.reliability-engineering", "observability.execution-tracing", "incident.command"],
    "application_security": ["security.application-defense"],
    "ai_prompting": ["prompt.contract-engineering", "model.reasoning-router"],
    "agent_orchestration": ["agents.orchestration", "agents.sandbox-execution", "tools.capability-broker"],
    "product_engineering": ["product.execution-design", "god-layer.mission-command"],
    "automation_business": ["tools.capability-broker", "cost.token-governance"],
    "technical_communication": ["documentation.operational-truth", "professional.handover"],
    "debugging_root_cause": ["legacy.codebase-cartography", "audit.anti-shortcut", "incident.command"],
}

SCORE_DOMAIN_LABELS = {
    "systems_architecture": "Architektura systemów",
    "backend_engineering": "Inżynieria backendu",
    "frontend_engineering": "Inżynieria frontendu",
    "database_data_architecture": "Bazy danych i architektura danych",
    "git_discipline": "Dyscyplina Git",
    "testing_quality": "Testowanie i jakość",
    "cicd_deployment": "CI/CD i deployment",
    "linux_infrastructure": "Linux i infrastruktura",
    "sre_recovery": "SRE i recovery",
    "application_security": "Bezpieczeństwo aplikacji",
    "ai_prompting": "AI i projektowanie promptów",
    "agent_orchestration": "Orkiestracja agentów",
    "product_engineering": "Inżynieria produktu",
    "automation_business": "Automatyzacja i biznes",
    "technical_communication": "Komunikacja techniczna",
    "debugging_root_cause": "Debugowanie i analiza przyczyn źródłowych",
}


def scorecard(db: Session) -> dict[str, Any]:
    evidence = list(db.scalars(select(Evidence)).all())
    domains = []
    for domain_id, skill_ids in SCORE_DOMAINS.items():
        matching = [item for item in evidence if set(item.skill_ids) & set(skill_ids)]
        verified = [
            item for item in matching if item.verification_status == "VERIFIED" and item.result == "PASS"
        ]
        score = max((item.demonstrated_level for item in verified), default=0)
        domains.append(
            {
                "id": domain_id,
                "nazwa": SCORE_DOMAIN_LABELS[domain_id],
                "score": score,
                "max_score": 5,
                "status": "VERIFIED" if score else "UNVERIFIED_IN_CURRENT_DATASET",
                "status_label": "Zweryfikowany" if score else "Brak zweryfikowanych danych",
                "verified_evidence_count": len(verified),
                "total_evidence_count": len(matching),
            }
        )
    return {
        "generated_at": utcnow(),
        "points": sum(item["score"] for item in domains),
        "max_points": 80,
        "scoring_rule": "Punkty zwiększają wyłącznie dowody VERIFIED + PASS.",
        "domains": domains,
    }


@asynccontextmanager
async def lifespan(_: FastAPI):
    compile_registry()
    Base.metadata.create_all(engine)
    yield


app = FastAPI(
    title="OSA Execution Force — API operatora",
    description="Kanoniczne API dystrybucji skillsów, misji, dowodów i bezpiecznych operacji.",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
)
app.add_middleware(
    SecurityMiddleware,
    limit_na_minute=settings.rate_limit_per_minute,
    maksymalny_request=settings.max_request_bytes,
    produkcja=settings.environment.lower() == "production",
)
WEB_DIRECTORY = Path(__file__).parent / "web"
app.mount("/assets", StaticFiles(directory=WEB_DIRECTORY), name="zasoby-panelu")
protected = [Depends(require_api_key)]


def polskie_openapi() -> dict[str, Any]:
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )
    translations = {
        "Successful Response": "Odpowiedź poprawna",
        "Validation Error": "Błąd walidacji",
    }
    for path in schema.get("paths", {}).values():
        for operation in path.values():
            if not isinstance(operation, dict):
                continue
            for response in operation.get("responses", {}).values():
                description = response.get("description")
                if description in translations:
                    response["description"] = translations[description]
    app.openapi_schema = schema
    return schema


app.openapi = polskie_openapi  # type: ignore[method-assign]


@app.get("/panel", include_in_schema=False)
def panel_operatora() -> FileResponse:
    return FileResponse(WEB_DIRECTORY / "index.html")


@app.get("/health", operation_id="getHealth", summary="Sprawdź stan usługi")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "osa-execution-force", "version": "1.0.0", "timestamp": utcnow()}


@app.get(
    "/api/v1/dashboard",
    dependencies=protected,
    operation_id="getDashboard",
    summary="Pobierz przegląd systemu",
)
def dashboard(db: Session = Depends(get_db)) -> dict[str, Any]:
    return {
        "runtime": "OSA Execution Force 1.0.0",
        "policy_state": "DOMYŚLNIE ODRZUĆ / NAJPIERW DOWODY",
        "missions": db.scalar(select(func.count()).select_from(Mission)) or 0,
        "evidence": db.scalar(select(func.count()).select_from(Evidence)) or 0,
        "rollbacks": db.scalar(select(func.count()).select_from(Rollback)) or 0,
    }


@app.get(
    "/api/v1/auth/status",
    operation_id="getAuthStatus",
    summary="Sprawdź stan uwierzytelnienia",
)
def auth_status(actor: str = Depends(require_api_key)) -> dict[str, Any]:
    return {"uwierzytelniony": True, "aktor": actor, "metoda": "Bearer API key"}


@app.get(
    "/api/v1/registry/report",
    dependencies=protected,
    operation_id="getRegistryReport",
    summary="Pobierz raport registry",
)
def registry_report() -> dict[str, Any]:
    registry = compile_registry()
    return registry.raport()


def _registry_or_500():
    try:
        return compile_registry()
    except RegistryError as exc:
        raise HTTPException(status_code=500, detail=f"Registry jest niepoprawne: {exc}") from exc


def _blad_dystrybucji(exc: BladDystrybucji) -> HTTPException:
    code = 404 if str(exc).startswith("Nie znaleziono skilla") else 400
    return HTTPException(status_code=code, detail=str(exc))


@app.get(
    "/api/v1/skills",
    dependencies=protected,
    operation_id="listSkills",
    summary="Pobierz listę skillsów",
)
def list_skills() -> list[dict[str, Any]]:
    return lista_skillsow(_registry_or_500())


@app.get(
    "/api/v1/skills/{skill_id}",
    dependencies=protected,
    operation_id="getSkill",
    summary="Pobierz szczegóły skilla",
)
def get_skill(skill_id: str) -> dict[str, Any]:
    try:
        return szczegoly_skilla(_registry_or_500(), skill_id)
    except BladDystrybucji as exc:
        raise _blad_dystrybucji(exc) from exc


@app.get(
    "/api/v1/skills/{skill_id}/manifest",
    dependencies=protected,
    operation_id="getSkillManifest",
    summary="Pobierz manifest skilla",
)
def get_skill_manifest(skill_id: str) -> dict[str, Any]:
    try:
        return publiczny_manifest(_registry_or_500(), skill_id)
    except BladDystrybucji as exc:
        raise _blad_dystrybucji(exc) from exc


@app.get(
    "/api/v1/skills/{skill_id}/versions",
    dependencies=protected,
    operation_id="getSkillVersions",
    summary="Pobierz wersje skilla",
)
def get_skill_versions(skill_id: str) -> dict[str, Any]:
    try:
        manifest = publiczny_manifest(_registry_or_500(), skill_id)
    except BladDystrybucji as exc:
        raise _blad_dystrybucji(exc) from exc
    return {
        "skill_id": skill_id,
        "wersje": [
            {
                "wersja": manifest["wersja"],
                "status": manifest["status"],
                "checksum_pakietu": manifest["checksum_pakietu"],
                "data_aktualizacji": manifest["data_aktualizacji"],
            }
        ],
    }


@app.get(
    "/api/v1/skills/{skill_id}/download",
    dependencies=protected,
    operation_id="downloadSkill",
    summary="Pobierz zweryfikowany pakiet skilla",
)
def download_skill(skill_id: str) -> Response:
    registry = _registry_or_500()
    try:
        szczegoly_skilla(registry, skill_id)
        package, archive_sha = zbuduj_pakiet_skilla(skill_id)
    except BladDystrybucji as exc:
        raise _blad_dystrybucji(exc) from exc
    except (OSError, RegistryError) as exc:
        raise HTTPException(status_code=500, detail=f"Nie można zbudować pakietu: {exc}") from exc
    return Response(
        content=package,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{skill_id}.zip"',
            "X-Package-SHA256": archive_sha,
            "ETag": f'"{archive_sha}"',
        },
    )


@app.get(
    "/api/v1/skills/{skill_id}/checksum",
    dependencies=protected,
    operation_id="getSkillChecksum",
    summary="Pobierz checksumy skilla",
)
def get_skill_checksum(skill_id: str) -> dict[str, Any]:
    registry = _registry_or_500()
    try:
        manifest = publiczny_manifest(registry, skill_id)
        _, archive_sha = zbuduj_pakiet_skilla(skill_id)
    except BladDystrybucji as exc:
        raise _blad_dystrybucji(exc) from exc
    except (OSError, RegistryError) as exc:
        raise HTTPException(status_code=500, detail=f"Nie można obliczyć checksumu: {exc}") from exc
    return {
        "skill_id": skill_id,
        "wersja": manifest["wersja"],
        "checksum_pakietu": manifest["checksum_pakietu"],
        "sha256_archiwum": archive_sha,
    }


@app.get(
    "/api/v1/tools",
    dependencies=protected,
    operation_id="listTools",
    summary="Pobierz listę narzędzi",
)
def list_tools() -> list[dict[str, Any]]:
    registry = _registry_or_500()
    return [registry.tools[tool_id] for tool_id in sorted(registry.tools)]


@app.post(
    "/api/v1/install/plan",
    dependencies=protected,
    operation_id="planSkillInstallation",
    summary="Zaplanuj instalację skilla",
)
def install_plan(value: PlanInstalacjiIn) -> dict[str, Any]:
    try:
        return plan_instalacji(_registry_or_500(), value)
    except BladDystrybucji as exc:
        raise _blad_dystrybucji(exc) from exc


@app.post(
    "/api/v1/install/verify",
    dependencies=protected,
    operation_id="verifySkillInstallation",
    summary="Zweryfikuj instalację skilla",
)
def install_verify(value: WeryfikacjaInstalacjiIn) -> dict[str, Any]:
    try:
        return zweryfikuj_instalacje(_registry_or_500(), value)
    except BladDystrybucji as exc:
        raise _blad_dystrybucji(exc) from exc


@app.get(
    "/api/v1/updates",
    dependencies=protected,
    operation_id="checkSkillUpdates",
    summary="Sprawdź aktualizacje skillsów",
)
def updates(
    skill_id: str | None = Query(default=None),
    zainstalowana_wersja: str | None = Query(default=None),
    runtime: Runtime | None = Query(default=None),
) -> dict[str, Any]:
    try:
        return sprawdz_aktualizacje(_registry_or_500(), skill_id, zainstalowana_wersja, runtime)
    except BladDystrybucji as exc:
        raise _blad_dystrybucji(exc) from exc


@app.post(
    "/api/v1/permissions/resolve",
    dependencies=protected,
    operation_id="resolvePermission",
    summary="Rozstrzygnij efektywne uprawnienie",
)
def permission(value: PermissionIn) -> dict[str, Any]:
    return resolve_permission(value)


@app.get(
    "/api/v1/missions",
    dependencies=protected,
    operation_id="listMissions",
    summary="Pobierz listę misji",
)
def list_missions(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [
        mission_dict(item) for item in db.scalars(select(Mission).order_by(Mission.created_at.desc())).all()
    ]


@app.post(
    "/api/v1/missions",
    dependencies=protected,
    status_code=201,
    operation_id="createMission",
    summary="Utwórz misję",
)
def create_mission(value: MissionIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    unknown = sorted(set(value.skill_ids) - set(compile_registry().skills))
    if unknown:
        raise HTTPException(status_code=400, detail={"unknown_skill_ids": unknown})
    item = Mission(**value.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return mission_dict(item)


@app.patch(
    "/api/v1/missions/{mission_id}",
    dependencies=protected,
    operation_id="updateMission",
    summary="Zaktualizuj misję",
)
def update_mission(mission_id: str, value: MissionPatch, db: Session = Depends(get_db)) -> dict[str, Any]:
    item = db.get(Mission, mission_id)
    if not item:
        raise HTTPException(status_code=404, detail="Nie znaleziono misji")
    for key, current in value.model_dump(exclude_unset=True).items():
        setattr(item, key, current)
    db.commit()
    db.refresh(item)
    return mission_dict(item)


@app.get(
    "/api/v1/evidence",
    dependencies=protected,
    operation_id="listEvidence",
    summary="Pobierz listę dowodów",
)
def list_evidence(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    return [
        evidence_dict(item)
        for item in db.scalars(select(Evidence).order_by(Evidence.created_at.desc())).all()
    ]


@app.post(
    "/api/v1/evidence",
    dependencies=protected,
    status_code=201,
    operation_id="appendEvidence",
    summary="Dopisz niezmienny dowód",
)
def append_evidence(value: EvidenceIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    if not db.get(Mission, value.mission_id):
        raise HTTPException(status_code=404, detail="Nie znaleziono misji")
    if value.verification_status == "VERIFIED" and value.result == "PASS":
        if not any([value.artifact_url, value.commit_sha, value.command, value.stdout]):
            raise HTTPException(status_code=400, detail="VERIFIED PASS wymaga odtwarzalnego dowodu")
        if value.command and (value.cwd is None or value.exit_code is None):
            raise HTTPException(
                status_code=400,
                detail="Dowód komendy wymaga pól cwd oraz exit_code",
            )
    payload = value.model_dump(mode="json", exclude_none=True)
    fingerprint = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    duplicate = db.scalar(select(Evidence).where(Evidence.fingerprint == fingerprint))
    if duplicate:
        return evidence_dict(duplicate) | {"duplicate": True}
    item = Evidence(
        **value.model_dump(mode="json", exclude={"artifact_url"}),
        artifact_url=str(value.artifact_url) if value.artifact_url else None,
        fingerprint=fingerprint,
        verified_at=utcnow() if value.verification_status == "VERIFIED" else None,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return evidence_dict(item) | {"duplicate": False}


@app.get(
    "/api/v1/scorecard",
    dependencies=protected,
    operation_id="getScorecard",
    summary="Pobierz scorecard 80/80",
)
def get_scorecard(db: Session = Depends(get_db)) -> dict[str, Any]:
    return scorecard(db)


@app.get(
    "/api/v1/upgrade-gap",
    dependencies=protected,
    operation_id="getUpgradeGap",
    summary="Pobierz najbliższą lukę rozwojową",
)
def upgrade_gap(db: Session = Depends(get_db)) -> dict[str, Any]:
    card = scorecard(db)
    priority = {
        name: index
        for index, name in enumerate(
            [
                "debugging_root_cause",
                "testing_quality",
                "git_discipline",
                "backend_engineering",
                "cicd_deployment",
                "sre_recovery",
                "application_security",
            ]
        )
    }
    domain = min(card["domains"], key=lambda item: (item["score"], priority.get(item["id"], 999)))
    return {
        "domain_id": domain["id"],
        "verified_score": domain["score"],
        "reason": "Najniższy zweryfikowany wynik; brak dowodu nie oznacza braku umiejętności.",
        "mission": {
            "timebox_minutes": 90,
            "difficulty": max(2, min(5, domain["score"] + 1)),
            "required_outputs": [
                "ograniczona zmiana",
                "testy",
                "commit SHA",
                "dowód runtime’u",
                "rollback",
            ],
        },
    }


@app.post(
    "/api/v1/approvals",
    dependencies=protected,
    operation_id="issueApproval",
    summary="Wystaw jednorazowy approval",
)
def create_approval(value: ApprovalIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"token": issue_approval(db, value), "single_use": True}


@app.get(
    "/api/v1/approvals",
    dependencies=protected,
    operation_id="listApprovals",
    summary="Pobierz listę approvali",
)
def list_approvals(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    records = db.scalars(select(Approval).order_by(Approval.expires_at.desc())).all()
    return [
        {
            "id": item.id,
            "action": item.action,
            "environment": item.environment,
            "commit_sha": item.commit_sha,
            "actor_id": item.actor_id,
            "expires_at": item.expires_at,
            "consumed_at": item.consumed_at,
            "status": "ZUŻYTY" if item.consumed_at else "AKTYWNY",
        }
        for item in records
    ]


@app.post(
    "/api/v1/approvals/consume",
    dependencies=protected,
    operation_id="consumeApproval",
    summary="Zużyj approval",
)
def use_approval(value: ApprovalUse, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        record = consume_approval(db, value)
        return {"approval_id": record.id, "consumed_at": record.consumed_at}
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.post(
    "/api/v1/rollbacks/plan",
    dependencies=protected,
    status_code=201,
    operation_id="planRollback",
    summary="Zaplanuj rollback",
)
def plan_rollback(value: RollbackPlan, db: Session = Depends(get_db)) -> dict[str, Any]:
    if not db.get(Mission, value.mission_id):
        raise HTTPException(status_code=404, detail="Nie znaleziono misji")
    duplicate = db.scalar(select(Rollback).where(Rollback.idempotency_key == value.idempotency_key))
    if duplicate:
        return {"id": duplicate.id, "status": duplicate.status, "duplicate": True}
    item = Rollback(**value.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return {"id": item.id, "status": item.status, "duplicate": False}


@app.post(
    "/api/v1/rollbacks/execute",
    dependencies=protected,
    operation_id="executeRollback",
    summary="Wykonaj zatwierdzony rollback",
)
def execute_rollback(value: RollbackRun, db: Session = Depends(get_db)) -> dict[str, Any]:
    item = db.get(Rollback, value.rollback_id)
    if not item:
        raise HTTPException(status_code=404, detail="Nie znaleziono rollbacku")
    if item.status == "COMPLETED":
        return {"id": item.id, "status": item.status, "duplicate": True}
    try:
        consume_approval(
            db,
            ApprovalUse(
                token=value.approval_token,
                action="rollback.execute",
                environment=item.environment,
                commit_sha=item.commit_sha,
                operation_hash=value.operation_hash,
                actor_id=value.actor_id,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    item.status = "COMPLETED"
    item.completed_at = utcnow()
    db.commit()
    db.refresh(item)
    return {"id": item.id, "status": item.status, "duplicate": False}


@app.get(
    "/api/v1/rollbacks",
    dependencies=protected,
    operation_id="listRollbacks",
    summary="Pobierz listę rollbacków",
)
def list_rollbacks(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    records = db.scalars(select(Rollback).order_by(Rollback.completed_at.desc())).all()
    return [
        {
            "id": item.id,
            "mission_id": item.mission_id,
            "rollback_type": item.rollback_type,
            "environment": item.environment,
            "commit_sha": item.commit_sha,
            "status": item.status,
            "completed_at": item.completed_at,
        }
        for item in records
    ]


@app.get(
    "/api/v1/security/status",
    dependencies=protected,
    operation_id="getSecurityStatus",
    summary="Pobierz stan kontroli bezpieczeństwa",
)
def security_status() -> dict[str, Any]:
    settings = get_settings()
    policy = _yaml_policy(Path("policies/autonomy.yaml"))
    return {
        "srodowisko": settings.environment,
        "kontrole": {
            "Uwierzytelnienie Bearer": True,
            "Porównanie w stałym czasie": True,
            "Podpis HMAC approval": True,
            "Jednorazowy approval": True,
            "Dowody append-only": True,
            "Deterministyczne pakiety": True,
            "Dowolne komendy shell wyłączone": True,
        },
        "polityka": {
            "wersja": policy.get("version"),
            "domyslne_uprawnienie": policy.get("default"),
            "kolejnosc": policy.get("order", []),
            "zasady": {
                "GREEN": "Wykonanie autonomiczne",
                "YELLOW": "Wykonanie zapisane i chronione bramką",
                "RED": "Wymagany jawny approval operatora",
                "BLACK": "Twarda odmowa",
            },
        },
    }


def _yaml_policy(path: Path) -> dict[str, Any]:
    try:
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise HTTPException(status_code=500, detail=f"Nie można odczytać polityki: {exc}") from exc
    if not isinstance(value, dict):
        raise HTTPException(status_code=500, detail="Polityka bezpieczeństwa ma niepoprawny format")
    return value


@app.get(
    "/api/v1/weekly-report",
    dependencies=protected,
    operation_id="getWeeklyReport",
    summary="Pobierz raport tygodniowy",
)
def weekly_report(db: Session = Depends(get_db)) -> dict[str, Any]:
    period_end = utcnow()
    period_start = period_end - timedelta(days=7)
    missions = (
        db.scalar(select(func.count()).select_from(Mission).where(Mission.created_at >= period_start)) or 0
    )
    evidence = (
        db.scalar(select(func.count()).select_from(Evidence).where(Evidence.created_at >= period_start)) or 0
    )
    verified_pass = (
        db.scalar(
            select(func.count())
            .select_from(Evidence)
            .where(
                Evidence.created_at >= period_start,
                Evidence.verification_status == "VERIFIED",
                Evidence.result == "PASS",
            )
        )
        or 0
    )
    return {
        "okres_od": period_start,
        "okres_do": period_end,
        "misje": missions,
        "dowody": evidence,
        "zweryfikowane_pass": verified_pass,
        "scorecard": scorecard(db),
    }
