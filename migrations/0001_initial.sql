-- OSA Execution Force v1.0.0 — canonical forward-only SQLite migration.
PRAGMA foreign_keys = ON;

CREATE TABLE missions (
  id VARCHAR(36) PRIMARY KEY,
  title VARCHAR(200) NOT NULL,
  goal TEXT NOT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'PLANNED',
  skill_ids JSON NOT NULL,
  difficulty INTEGER NOT NULL DEFAULT 2 CHECK (difficulty BETWEEN 1 AND 5),
  timebox_minutes INTEGER NOT NULL DEFAULT 90 CHECK (timebox_minutes BETWEEN 15 AND 1440),
  done_criteria JSON NOT NULL,
  evidence_required JSON NOT NULL,
  outcome TEXT NULL,
  next_step TEXT NULL,
  created_at TIMESTAMP NOT NULL,
  updated_at TIMESTAMP NOT NULL
);
CREATE INDEX ix_missions_status ON missions(status);

CREATE TABLE evidence (
  id VARCHAR(36) PRIMARY KEY,
  mission_id VARCHAR(36) NOT NULL REFERENCES missions(id) ON DELETE RESTRICT,
  skill_ids JSON NOT NULL,
  evidence_type VARCHAR(48) NOT NULL,
  source VARCHAR(64) NOT NULL,
  result VARCHAR(24) NOT NULL,
  demonstrated_level INTEGER NOT NULL CHECK (demonstrated_level BETWEEN 1 AND 5),
  verification_status VARCHAR(24) NOT NULL,
  artifact_url TEXT NULL,
  commit_sha VARCHAR(64) NULL,
  command TEXT NULL,
  cwd TEXT NULL,
  exit_code INTEGER NULL,
  stdout TEXT NULL,
  stderr TEXT NULL,
  trace_id VARCHAR(64) NOT NULL,
  execution_id VARCHAR(64) NOT NULL,
  actor_id VARCHAR(128) NOT NULL,
  fingerprint VARCHAR(64) NOT NULL UNIQUE,
  created_at TIMESTAMP NOT NULL,
  verified_at TIMESTAMP NULL
);
CREATE INDEX ix_evidence_mission_id ON evidence(mission_id);
CREATE INDEX ix_evidence_result ON evidence(result);
CREATE INDEX ix_evidence_verification_status ON evidence(verification_status);
CREATE INDEX ix_evidence_trace_id ON evidence(trace_id);
CREATE INDEX ix_evidence_execution_id ON evidence(execution_id);
CREATE UNIQUE INDEX ux_evidence_fingerprint ON evidence(fingerprint);

CREATE TABLE approvals (
  id VARCHAR(36) PRIMARY KEY,
  action VARCHAR(100) NOT NULL,
  environment VARCHAR(40) NOT NULL,
  commit_sha VARCHAR(64) NOT NULL,
  operation_hash VARCHAR(64) NOT NULL,
  actor_id VARCHAR(128) NOT NULL,
  expires_at TIMESTAMP NOT NULL,
  consumed_at TIMESTAMP NULL
);
CREATE INDEX ix_approvals_binding ON approvals(action, environment, commit_sha, operation_hash, actor_id);
CREATE INDEX ix_approvals_consumed_at ON approvals(consumed_at);

CREATE TABLE rollbacks (
  id VARCHAR(36) PRIMARY KEY,
  mission_id VARCHAR(36) NOT NULL REFERENCES missions(id) ON DELETE RESTRICT,
  rollback_type VARCHAR(48) NOT NULL,
  target TEXT NOT NULL,
  environment VARCHAR(40) NOT NULL,
  commit_sha VARCHAR(64) NOT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'PLANNED',
  idempotency_key VARCHAR(128) NOT NULL UNIQUE,
  completed_at TIMESTAMP NULL
);
CREATE INDEX ix_rollbacks_mission_id ON rollbacks(mission_id);
CREATE UNIQUE INDEX ux_rollbacks_idempotency_key ON rollbacks(idempotency_key);

-- Ochrona append-only rejestru dowodów na poziomie bazy danych.
CREATE TRIGGER evidence_no_update
BEFORE UPDATE ON evidence
BEGIN
  SELECT RAISE(ABORT, 'Rejestr dowodów jest append-only: operacja UPDATE zabroniona');
END;

CREATE TRIGGER evidence_no_delete
BEFORE DELETE ON evidence
BEGIN
  SELECT RAISE(ABORT, 'Rejestr dowodów jest append-only: operacja DELETE zabroniona');
END;
