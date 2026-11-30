-- =====================================================================
-- 02_bronze.sql · Capa bronze: cada registro tal como llegó
-- =====================================================================
-- Las fuentes dejan archivos en la zona de aterrizaje (volumen raw y
-- data/landing/charts/). Los pasos de warehouse/bronze/ los copian aquí
-- sin limpiar ni convertir nada: el CSV del chart como texto, las
-- respuestas de las APIs como jsonb y cada línea de Kafka como texto.
-- Así la capa silver se construye solo desde la base, y se puede
-- reconstruir sin volver a llamar a ninguna API.
--
--   * Solo se agregan filas (append-only): nada aquí se actualiza.
--   * Cada tabla tiene una llave natural del origen (sha256 del archivo,
--     archivo + byte) y los pasos insertan con ON CONFLICT DO NOTHING:
--     cargar dos veces lo mismo no duplica.
--   * loaded_at es la hora en que entró a bronze.
--   * Retención: youtube_comment guarda texto de comentarios, así que
--     retention.py borra sus filas a los 29 días, igual que en silver.
-- =====================================================================

SET search_path TO bronze, control, public;   -- las tablas de este archivo van a bronze


-- ---------------------------------------------------------------------
-- chart_record: un registro (renglón) de cada CSV del chart.
--   * record_number 0 es el encabezado; los datos empiezan en 1.
--   * fields: los valores del renglón como texto, tal como los separa
--     el lector de CSV (sin convertir tipos). Es NULL si el archivo no se
--     pudo leer (por ejemplo, no está en UTF-8); el motivo va en note.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS chart_record (
    file_sha256   char(64)     NOT NULL,
    file_name     text         NOT NULL,
    record_number integer      NOT NULL,
    fields        text[],
    note          text,
    landing_path  text         NOT NULL,
    loaded_at     timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT chart_record_pkey PRIMARY KEY (file_sha256, record_number)
);


-- ---------------------------------------------------------------------
-- youtube_comment: una línea del crudo de comentarios (un mensaje de
-- Kafka), como texto, aunque no sea JSON válido.
--   * (landing_file, byte_end) identifica la línea en su archivo.
--   * id es el orden de llegada a bronze: silver guarda en
--     control.etl_checkpoint el último id que procesó.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS youtube_comment (
    id           bigint       GENERATED ALWAYS AS IDENTITY,
    landing_file text         NOT NULL,
    byte_end     bigint       NOT NULL,
    raw_line     text         NOT NULL,
    loaded_at    timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT youtube_comment_pkey PRIMARY KEY (id),
    CONSTRAINT youtube_comment_source_key UNIQUE (landing_file, byte_end)
);
CREATE INDEX IF NOT EXISTS youtube_comment_loaded_at_idx ON youtube_comment (loaded_at);


-- ---------------------------------------------------------------------
-- lyrics_response: la respuesta completa de LRCLIB para una canción
-- (todas las versiones que regresó y las consultas que se hicieron).
--   * Si se vuelve a buscar la letra y la respuesta cambia, entra otra
--     fila (otro sha256); silver usa la más reciente.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS lyrics_response (
    spotify_uri    text         NOT NULL,
    payload_sha256 char(64)     NOT NULL,
    payload        jsonb        NOT NULL,
    landing_path   text         NOT NULL,
    loaded_at      timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT lyrics_response_pkey PRIMARY KEY (spotify_uri, payload_sha256)
);


-- ---------------------------------------------------------------------
-- youtube_search: la respuesta de search.list con la que se eligió el
-- video oficial de una canción.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS youtube_search (
    spotify_uri    text         NOT NULL,
    payload_sha256 char(64)     NOT NULL,
    payload        jsonb        NOT NULL,
    landing_path   text         NOT NULL,
    loaded_at      timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT youtube_search_pkey PRIMARY KEY (spotify_uri, payload_sha256)
);


-- ---------------------------------------------------------------------
-- youtube_stats: las respuestas de videos.list de una foto de
-- estadísticas (una lista de respuestas, de hasta 50 videos cada una).
--   * captured_at: cuándo se tomó la foto.
--   * id es el orden de llegada: silver guarda el último que procesó.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS youtube_stats (
    id           bigint       GENERATED ALWAYS AS IDENTITY,
    landing_path text         NOT NULL,
    captured_at  timestamptz  NOT NULL,
    payload      jsonb        NOT NULL,
    loaded_at    timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT youtube_stats_pkey PRIMARY KEY (id),
    CONSTRAINT youtube_stats_path_key UNIQUE (landing_path)
);
