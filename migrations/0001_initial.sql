-- Canonical forward-only initial migration.
CREATE TABLE missions (
  id VARCHAR(36) PRIMARY KEY,
  title VARCHAR(200) NOT NULL,
  goal TEXT NOT NULL,
  status VARCHAR(32) NOT NULL,
  skill_ids JSON NOT NULL,
  difficulty INTEGER NOT NULL,
  timebox_minutes INTEGER NOT NULL,
  done_criteria JSON NOT NULL,
  evidence_required JSON NOT NULL,
  outcome TEXT NULL,
  next_step TEXT NULL,
  created_at TIMESTAMP NOT NULL,
  updated_at TIMESTAMP NOT NULL
);
-- Approval, evidence and rollback tables are defined canonically by SQLAlchemy models in app/main.py.
-- Production migration tooling must render those exact models for the selected database dialect.
