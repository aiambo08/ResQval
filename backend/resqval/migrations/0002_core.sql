-- Fase 1: núcleo operativo. Tablas normalizadas; las invariantes críticas viven en la base.

CREATE TABLE revision (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    value INTEGER NOT NULL
);
INSERT INTO revision (id, value) VALUES (1, 0);

CREATE TABLE zones (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'general',
    aliases TEXT NOT NULL DEFAULT '[]',
    position INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE sessions (
    token_hash TEXT PRIMARY KEY,
    operator_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE actors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    roles TEXT NOT NULL,
    zone_id TEXT REFERENCES zones (id),
    phone TEXT,
    available INTEGER NOT NULL DEFAULT 1,
    version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    zone_id TEXT REFERENCES zones (id),
    location_detail TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL,
    severity INTEGER NOT NULL CHECK (severity BETWEEN 1 AND 4),
    life_threat INTEGER NOT NULL DEFAULT 0,
    needs TEXT NOT NULL DEFAULT '{}',
    triage TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK (status IN ('open', 'closed')),
    close_reason TEXT,
    duplicate_of INTEGER REFERENCES incidents (id),
    reporter TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'sala',
    version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    closed_at REAL
);
CREATE INDEX incidents_status ON incidents (status, closed_at);

CREATE TABLE assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER NOT NULL REFERENCES incidents (id),
    actor_id INTEGER NOT NULL REFERENCES actors (id),
    role TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'offered', 'accepted', 'en_route', 'on_scene',
        'completed', 'declined', 'expired', 'cancelled')),
    eta_minutes INTEGER,
    offered_at REAL NOT NULL,
    expires_at REAL,
    accepted_at REAL,
    en_route_at REAL,
    on_scene_at REAL,
    ended_at REAL,
    end_reason TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1
);
-- Invariante: una persona nunca tiene dos asignaciones activas a la vez.
CREATE UNIQUE INDEX assignments_one_active_per_actor ON assignments (actor_id)
    WHERE status IN ('offered', 'accepted', 'en_route', 'on_scene');
CREATE INDEX assignments_incident ON assignments (incident_id);

CREATE TABLE approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER REFERENCES incidents (id),
    kind TEXT NOT NULL,
    zone_id TEXT REFERENCES zones (id),
    reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
    proposed_by TEXT NOT NULL,
    decided_by TEXT,
    decision_note TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    decided_at REAL,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX approvals_status ON approvals (status);

CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    operator TEXT NOT NULL,
    kind TEXT NOT NULL,
    incident_id INTEGER REFERENCES incidents (id),
    summary TEXT NOT NULL
);
CREATE INDEX events_incident ON events (incident_id, id);

CREATE TABLE commands (
    id TEXT PRIMARY KEY,
    operator TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    result TEXT NOT NULL,
    at REAL NOT NULL
);
