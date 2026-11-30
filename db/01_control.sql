-- =====================================================================
-- 01_control.sql · Esquemas de las capas y tablas de control del flujo
-- =====================================================================
-- No forman parte del modelo estrella: registran qué ya se hizo, para
-- que cada trabajo se pueda correr dos veces sin duplicar datos ni
-- gastar cuota de YouTube de más (RFC, secciones 7 c y 7 d).
--
--   * etl_loaded_file: cada CSV del chart que llegó a silver (o se rechazó).
--   * etl_quota_usage: unidades de cuota de YouTube gastadas por día.
--   * video_watermark: hasta qué comentario se leyó cada video.
--   * etl_run:         registro de corridas: cada paso, con su hora y sus
--                      filas leídas, escritas y rechazadas.
--   * etl_checkpoint:  punto de control de cada paso incremental.
--   * rejected_row:    filas rechazadas por mal formadas, con su motivo.
--
-- Se ejecuta solo cuando el volumen de PostgreSQL está vacío. Usa
-- IF NOT EXISTS para poder correrlo también a mano con psql. Ninguna FK
-- lleva ON DELETE CASCADE: los borrados se hacen de forma explícita.
-- =====================================================================

-- ---------------------------------------------------------------------
-- Capas del almacén (ver docs/data_warehouse.md), cada una en su esquema:
--   bronze   cada registro tal como llegó de la fuente (02_bronze.sql);
--   silver   el modelo dimensional limpio, a grano atómico (03_silver.sql);
--   gold     agregados, vistas de negocio y modelo (04_gold.sql y las
--            vistas de warehouse/gold/);
--   control  el estado de los trabajos, el registro de corridas y la
--            validación manual.
-- La base busca las tablas en silver, gold y control (search_path), así
-- que el código las nombra sin esquema; las de bronze siempre se nombran
-- con su esquema. Cada archivo de db/ fija su search_path para crear sus
-- tablas en la capa que les toca.
-- ---------------------------------------------------------------------
CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS control;
COMMENT ON SCHEMA bronze  IS 'Bronce: cada registro tal como llegó de la fuente, sin limpiar';
COMMENT ON SCHEMA silver  IS 'Plata: modelo dimensional limpio, deduplicado y conformado, a grano atómico';
COMMENT ON SCHEMA gold    IS 'Oro: agregados, vistas de negocio y resultados del modelo';
COMMENT ON SCHEMA control IS 'Estado de los trabajos (archivos cargados, cuota, marcas de agua, puntos de control), registro de corridas y validación manual';
DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET search_path TO silver, gold, control, public',
                   current_database());
END
$$;

SET search_path TO control, silver, gold, public;   -- las tablas de este archivo van a control



-- ---------------------------------------------------------------------
-- etl_loaded_file: un renglón por cada archivo distinto (por contenido)
-- que apareció en data/landing/charts/.
--   * La llave es el sha256: si el mismo archivo se vuelve a encontrar,
--     aunque tenga otro nombre, chart_loader lo omite.
--   * status:
--       loaded   -> es el archivo vigente de su semana;
--       replaced -> se cargó, pero después llegó otro archivo de la
--                   misma semana y lo reemplazó;
--       rejected -> no pasó la validación (el motivo va en detail) y no
--                   se cargó nada de él. Queda registrado para no
--                   volver a intentarlo cada 15 minutos.
--   * Solo puede haber un archivo 'loaded' por semana (índice parcial).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS etl_loaded_file (
    file_sha256    char(64)    NOT NULL,
    file_name      text        NOT NULL,
    chart_week_end date,                    -- jueves en que termina la semana del chart
    row_count      integer,                 -- filas cargadas en fact_chart_week
    raw_path       text,                    -- copia en la zona cruda, relativa a data/raw/
    status         text        NOT NULL,
    detail         text,
    loaded_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT etl_loaded_file_pkey         PRIMARY KEY (file_sha256),
    CONSTRAINT etl_loaded_file_status_check CHECK (status IN ('loaded', 'replaced', 'rejected')),
    CONSTRAINT etl_loaded_file_loaded_check CHECK (
        status = 'rejected'
        OR (chart_week_end IS NOT NULL AND row_count IS NOT NULL AND raw_path IS NOT NULL)
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS etl_loaded_file_one_loaded_per_week
    ON etl_loaded_file (chart_week_end)
    WHERE status = 'loaded';


-- ---------------------------------------------------------------------
-- etl_quota_usage: unidades de cuota de YouTube gastadas por día y por
-- método. Solo escribe aquí youtube_client.call(), que se niega a
-- llamar a la API si el día ya pasó de 9,000 unidades.
--   * quota_date es el día en hora del Pacífico (America/Los_Angeles),
--     porque la cuota de YouTube se reinicia a medianoche de esa zona.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS etl_quota_usage (
    quota_date date        NOT NULL,
    method     text        NOT NULL,        -- search.list, commentThreads.list, videos.list
    units      integer     NOT NULL DEFAULT 0,
    calls      integer     NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT etl_quota_usage_pkey            PRIMARY KEY (quota_date, method),
    CONSTRAINT etl_quota_usage_units_positive  CHECK (units >= 0),
    CONSTRAINT etl_quota_usage_calls_positive  CHECK (calls >= 0)
);


-- ---------------------------------------------------------------------
-- video_watermark: hasta dónde leyó comments_producer cada video.
--   * last_published_at: fecha del comentario más reciente que ya se
--     publicó en Kafka. El poller pide comentarios del más nuevo al más
--     viejo y se detiene al llegar a esta marca. Solo avanza después de
--     kafka.flush(): entrega al menos una vez.
--   * Carga histórica: la primera vez se leen también los comentarios
--     viejos, página por página, hasta el inicio de la historia del
--     chart. backfill_page_token guarda la página siguiente, para seguir
--     al otro día si se acaba la cuota; backfill_done marca el final.
--   * last_polled_at decide cuándo toca la siguiente lectura (cada hora
--     para el top 50 vigente, una vez al día para los demás videos).
--   * disabled_reason: el video tiene los comentarios desactivados o ya
--     no existe; se deja de leer.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS video_watermark (
    video_id            text        NOT NULL,
    last_published_at   timestamptz,
    backfill_page_token text,
    backfill_done       boolean     NOT NULL DEFAULT false,
    last_polled_at      timestamptz,
    disabled_reason     text,
    updated_at          timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT video_watermark_pkey PRIMARY KEY (video_id)
);


-- ---------------------------------------------------------------------
-- etl_run: registro de corridas. Un renglón por paso y corrida.
--   * run_id agrupa los pasos de una misma corrida del orquestador
--     (warehouse/run.py); los trabajos de ingesta (lyrics_fetcher,
--     video_finder, stats_snapshot, comments_producer) usan su propio
--     run_id.
--   * rows_read / rows_written / rows_rejected: filas leídas de la capa
--     anterior, escritas en la tabla destino y rechazadas por mal
--     formadas o por no cumplir una regla (el detalle por motivo va en
--     detail).
--   * status: ok, sin_cambios, error, omitido (no corrió porque una
--     prueba bloqueante falló antes) o fallo (prueba de datos que falló).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS etl_run (
    run_id        bigint       NOT NULL,
    step          text         NOT NULL,
    layer         text         NOT NULL,
    started_at    timestamptz  NOT NULL,
    finished_at   timestamptz,
    status        text         NOT NULL,
    rows_read     bigint       NOT NULL DEFAULT 0,
    rows_written  bigint       NOT NULL DEFAULT 0,
    rows_rejected bigint       NOT NULL DEFAULT 0,
    detail        jsonb,
    CONSTRAINT etl_run_pkey         PRIMARY KEY (run_id, step),
    CONSTRAINT etl_run_layer_check  CHECK (layer IN ('ingesta', 'bronze', 'silver', 'gold', 'pruebas', 'mantenimiento')),
    CONSTRAINT etl_run_status_check CHECK (status IN ('corriendo', 'ok', 'sin_cambios', 'error', 'omitido', 'fallo'))
);
CREATE SEQUENCE IF NOT EXISTS etl_run_id_seq;
CREATE INDEX IF NOT EXISTS etl_run_started_at_idx ON etl_run (started_at);


-- ---------------------------------------------------------------------
-- etl_checkpoint: punto de control de cada paso incremental. Cada
-- corrida lee solo lo que está después de su punto de control y lo
-- avanza en la misma transacción en que escribe, así que si falla, el
-- punto no se mueve y la siguiente corrida repite lo que faltó.
--   * value es jsonb porque cada paso guarda algo distinto: el último id
--     de bronze que procesó, o el byte hasta el que leyó cada archivo.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS etl_checkpoint (
    step       text         NOT NULL,
    value      jsonb        NOT NULL,
    updated_at timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT etl_checkpoint_pkey PRIMARY KEY (step)
);


-- ---------------------------------------------------------------------
-- rejected_row: filas que un paso no pudo cargar porque venían mal
-- formadas (JSON inválido, campos faltantes, texto vacío, CSV inválido).
-- Guarda la referencia al registro de bronze y el motivo, nunca el
-- contenido (el texto de un comentario no se copia a otro lado). Las
-- exclusiones por regla de negocio (duplicados, canciones en inglés) no
-- se guardan aquí: solo se cuentan en etl_run.detail.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rejected_row (
    step        text         NOT NULL,
    source_ref  text         NOT NULL,
    reason      text         NOT NULL,
    rejected_at timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT rejected_row_pkey PRIMARY KEY (step, source_ref)
);
