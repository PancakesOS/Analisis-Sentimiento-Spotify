-- =====================================================================
-- 04_gold.sql · Capa gold: reacción semanal y resultados del modelo
-- =====================================================================
-- delivery/model/train.py entrena una regresión logística que estima si
-- una canción del top 50 sube en el chart la semana siguiente (RFC,
-- sección 7 d) y deja aquí sus métricas y sus predicciones, para que el
-- dashboard las muestre sin abrir el archivo del modelo.
-- =====================================================================

SET search_path TO gold, silver, control, public;   -- las tablas de este archivo van a gold



-- ---------------------------------------------------------------------
-- song_week_reaction. Grano: una canción en una semana del chart
-- (agregado de fact_comment sin los descartados).
--   * pct_pos, pct_neu y pct_neg son proporciones de 0 a 1 que suman 1.
--   * avg_score es el promedio de score, de -1 a 1.
--   * dominant_emotion: la emoción más frecuente sin contar "others".
--   * La transformación está en warehouse/gold/song_week_reaction.sql:
--     recalcula desde cero (DELETE + INSERT) solo las parejas
--     canción–semana que cambiaron, así que correrla dos veces da lo
--     mismo. Es lo único que queda de los comentarios después de 30 días.
--   * last_ingested_at: el ingested_at más reciente de los comentarios
--     con que se calculó. Si llega un comentario más nuevo de la misma
--     pareja, la transformación sabe que debe recalcularla.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS song_week_reaction (
    week_key         integer      NOT NULL,
    song_key         integer      NOT NULL,
    n_comments       integer      NOT NULL,
    pct_pos          numeric(5,4) NOT NULL,
    pct_neu          numeric(5,4) NOT NULL,
    pct_neg          numeric(5,4) NOT NULL,
    avg_score        numeric(5,4) NOT NULL,
    dominant_emotion text,
    updated_at       timestamptz  NOT NULL DEFAULT now(),
    last_ingested_at timestamptz  NOT NULL,
    CONSTRAINT song_week_reaction_pkey       PRIMARY KEY (week_key, song_key),
    CONSTRAINT song_week_reaction_week_fkey  FOREIGN KEY (week_key) REFERENCES dim_date (date_key),
    CONSTRAINT song_week_reaction_song_fkey  FOREIGN KEY (song_key) REFERENCES dim_song (song_key),
    CONSTRAINT song_week_reaction_n_check    CHECK (n_comments > 0),
    CONSTRAINT song_week_reaction_pct_check  CHECK (
        pct_pos BETWEEN 0 AND 1 AND pct_neu BETWEEN 0 AND 1 AND pct_neg BETWEEN 0 AND 1
    ),
    CONSTRAINT song_week_reaction_score_check CHECK (avg_score BETWEEN -1 AND 1)
);


-- ---------------------------------------------------------------------
-- model_run: un entrenamiento.
--   * data_fingerprint: md5 de los datos de entrenamiento y prueba. Con
--     los mismos datos el modelo sale igual (random_state fijo), así que
--     train.py no vuelve a entrenar ni duplica la fila.
--   * Prueba: las 3 semanas más recientes con semana siguiente conocida;
--     entrenamiento: todas las anteriores (validación temporal: el modelo
--     nunca ve el futuro de lo que predice).
--   * baseline_*: la regla "sube si subió la semana pasada".
--   * coefficients: peso de cada variable estandarizada (signo = hacia
--     dónde empuja la probabilidad de subir).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_run (
    run_id              integer      GENERATED ALWAYS AS IDENTITY,
    data_fingerprint    char(32)     NOT NULL,
    trained_at          timestamptz  NOT NULL DEFAULT now(),
    library_version     text         NOT NULL,
    features            text[]       NOT NULL,
    train_from_week     integer      NOT NULL,
    train_to_week       integer      NOT NULL,
    test_from_week      integer      NOT NULL,
    test_to_week        integer      NOT NULL,
    n_train             integer      NOT NULL,
    n_test              integer      NOT NULL,
    train_positive_rate numeric(5,4) NOT NULL,
    test_positive_rate  numeric(5,4) NOT NULL,
    auc                 numeric(5,4),
    baseline_auc        numeric(5,4),
    accuracy            numeric(5,4) NOT NULL,
    baseline_accuracy   numeric(5,4) NOT NULL,
    precision_up        numeric(5,4) NOT NULL,
    recall_up           numeric(5,4) NOT NULL,
    f1_up               numeric(5,4) NOT NULL,
    coefficients        jsonb        NOT NULL,
    model_path          text         NOT NULL,
    CONSTRAINT model_run_pkey             PRIMARY KEY (run_id),
    CONSTRAINT model_run_fingerprint_key  UNIQUE (data_fingerprint),
    CONSTRAINT model_run_n_check          CHECK (n_train > 0 AND n_test > 0)
);


-- ---------------------------------------------------------------------
-- model_prediction: probabilidad de que cada canción del top 50 de la
-- semana más reciente suba la semana siguiente, con el modelo vigente.
-- train.py reemplaza las de la semana en cada corrida (DELETE + INSERT).
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS model_prediction (
    week_key     integer      NOT NULL,
    song_key     integer      NOT NULL,
    run_id       integer      NOT NULL,
    prob_up      numeric(5,4) NOT NULL,
    predicted_at timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT model_prediction_pkey      PRIMARY KEY (week_key, song_key),
    CONSTRAINT model_prediction_week_fkey FOREIGN KEY (week_key) REFERENCES dim_date (date_key),
    CONSTRAINT model_prediction_song_fkey FOREIGN KEY (song_key) REFERENCES dim_song (song_key),
    CONSTRAINT model_prediction_run_fkey  FOREIGN KEY (run_id)   REFERENCES model_run (run_id),
    CONSTRAINT model_prediction_prob_check CHECK (prob_up BETWEEN 0 AND 1)
);
