-- Fase 4: plano del recinto, posición de los avisos, pases del personal y aforo por minuto.

-- Recinto importado desde la sala (una sola fila). Sin ella manda el fichero de configuración.
CREATE TABLE venue (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    document TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    updated_at REAL NOT NULL
);

-- Punto exacto del aviso en el plano (metros) y su planta.
ALTER TABLE incidents ADD COLUMN pos_x REAL;
ALTER TABLE incidents ADD COLUMN pos_y REAL;
ALTER TABLE incidents ADD COLUMN pos_level INTEGER;

-- Pase o localizador que lleva cada persona del personal.
ALTER TABLE actors ADD COLUMN device_id TEXT;
CREATE UNIQUE INDEX actors_device ON actors (device_id) WHERE device_id IS NOT NULL;

-- Zona leída del código QR, a la espera de que el ciudadano cuente qué pasa.
ALTER TABLE telegram_chats ADD COLUMN pending_zone TEXT;
ALTER TABLE telegram_chats ADD COLUMN pending_zone_at REAL;

-- Resumen anónimo del público: personas por zona y minuto. Nunca posiciones individuales.
CREATE TABLE occupancy (
    at INTEGER NOT NULL,
    zone_id TEXT NOT NULL,
    people INTEGER NOT NULL,
    peak_density REAL NOT NULL,
    PRIMARY KEY (at, zone_id)
) WITHOUT ROWID;
