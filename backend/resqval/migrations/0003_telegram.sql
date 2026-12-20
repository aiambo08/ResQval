-- Fase 2: Telegram. Vinculación del personal, avisos ciudadanos, escalado y outbox de entregas.

-- Personal: chat vinculado e invitación de un solo uso.
ALTER TABLE actors ADD COLUMN telegram_chat_id INTEGER;
ALTER TABLE actors ADD COLUMN invite_code TEXT;
ALTER TABLE actors ADD COLUMN invite_expires_at REAL;
CREATE UNIQUE INDEX actors_telegram_chat ON actors (telegram_chat_id)
    WHERE telegram_chat_id IS NOT NULL;
CREATE UNIQUE INDEX actors_invite_code ON actors (invite_code) WHERE invite_code IS NOT NULL;

-- Avisos: chat de quien avisa (para responderle) y ubicación compartida.
ALTER TABLE incidents ADD COLUMN reporter_chat_id INTEGER;
ALTER TABLE incidents ADD COLUMN latitude REAL;
ALTER TABLE incidents ADD COLUMN longitude REAL;
CREATE INDEX incidents_reporter_chat ON incidents (reporter_chat_id, created_at);

-- Asignaciones: canal por el que se avisó, recordatorio y si la ofreció el sistema.
ALTER TABLE assignments ADD COLUMN channel TEXT;
ALTER TABLE assignments ADD COLUMN reminded_at REAL;
ALTER TABLE assignments ADD COLUMN auto INTEGER NOT NULL DEFAULT 0;

-- Conversación con cada chat de Telegram que no es personal (ciudadanos).
CREATE TABLE telegram_chats (
    chat_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    last_incident_id INTEGER REFERENCES incidents (id),
    last_message_at REAL NOT NULL,
    pending_latitude REAL,
    pending_longitude REAL
);

-- Updates ya procesados: Telegram reintenta y el polling puede repetir tras un reinicio.
CREATE TABLE telegram_updates (
    update_id INTEGER PRIMARY KEY,
    at REAL NOT NULL
);

-- Outbox: cada mensaje se encola en la misma transacción que el cambio que lo provoca.
-- `topic` agrupa las copias de una misma tarjeta (p. ej. «assignment:12») para editarlas.
CREATE TABLE deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL,
    address TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('send', 'edit')),
    topic TEXT,
    message TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'sent', 'failed', 'superseded')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at REAL NOT NULL,
    external_id TEXT,
    last_error TEXT NOT NULL DEFAULT '',
    assignment_id INTEGER REFERENCES assignments (id),
    created_at REAL NOT NULL,
    sent_at REAL
);
CREATE INDEX deliveries_pending ON deliveries (status, address, id);
CREATE INDEX deliveries_topic ON deliveries (topic, id);
CREATE INDEX deliveries_assignment ON deliveries (assignment_id, id);
