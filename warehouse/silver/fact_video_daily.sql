-- destino: silver.fact_video_daily
-- depende_de: bronze.youtube_stats, silver.dim_song
-- tipo: tabla
-- =====================================================================
-- Foto diaria de las estadísticas de cada video (snapshot periódico).
--
-- Lee las fotos nuevas de bronze.youtube_stats (las respuestas de
-- videos.list como jsonb) y deja una fila por video y día: la última
-- foto del día, en hora de México.
--
--   * Punto de control: el último id de bronze.youtube_stats procesado,
--     en control.etl_checkpoint. Se avanza en la misma transacción.
--   * Upsert por (date_key, song_key): una foto más nueva del mismo día
--     sobrescribe a la anterior; una más vieja no (por eso correrlo dos
--     veces no cambia nada).
--   * Un video que no regresó estadísticas (borrado o privado) no entra;
--     se cuenta como rechazado.
--   * El video se asigna a la canción que lo tiene en dim_song.
-- La última consulta regresa leídas, escritas y rechazadas para el
-- registro de corridas.
-- =====================================================================

CREATE TEMP TABLE _video_stats ON COMMIT DROP AS
WITH checkpoint AS (
    SELECT COALESCE((SELECT (value ->> 'last_id')::bigint FROM control.etl_checkpoint
                     WHERE step = 'silver.fact_video_daily'), 0) AS last_id
),
photos AS (
    SELECT b.id, b.captured_at,
           CASE WHEN jsonb_typeof(b.payload) = 'array' THEN b.payload
                ELSE b.payload -> 'responses' END AS responses
    FROM bronze.youtube_stats b, checkpoint c
    WHERE b.id > c.last_id
)
SELECT p.id, p.captured_at,
       to_char(p.captured_at AT TIME ZONE 'America/Mexico_City', 'YYYYMMDD')::integer AS date_key,
       item ->> 'id' AS video_id,
       item -> 'statistics' AS statistics
FROM photos p,
     jsonb_array_elements(p.responses) AS response,
     jsonb_array_elements(response -> 'items') AS item;


WITH latest AS (
    SELECT DISTINCT ON (v.date_key, v.video_id)
           v.date_key, v.video_id, v.captured_at,
           (v.statistics ->> 'viewCount')::bigint    AS view_count,
           (v.statistics ->> 'likeCount')::bigint    AS like_count,
           (v.statistics ->> 'commentCount')::bigint AS comment_count
    FROM _video_stats v
    WHERE v.statistics ? 'viewCount'
    ORDER BY v.date_key, v.video_id, v.captured_at DESC
)
INSERT INTO fact_video_daily (date_key, song_key, video_id, view_count, like_count,
                              comment_count, captured_at)
SELECT l.date_key, s.song_key, l.video_id, l.view_count, l.like_count, l.comment_count,
       l.captured_at
FROM latest l
JOIN dim_song s ON s.youtube_video_id = l.video_id
ON CONFLICT (date_key, song_key) DO UPDATE
SET video_id = EXCLUDED.video_id, view_count = EXCLUDED.view_count,
    like_count = EXCLUDED.like_count, comment_count = EXCLUDED.comment_count,
    captured_at = EXCLUDED.captured_at
WHERE fact_video_daily.captured_at < EXCLUDED.captured_at;


INSERT INTO control.etl_checkpoint (step, value, updated_at)
SELECT 'silver.fact_video_daily', jsonb_build_object('last_id', max(id)), now()
FROM _video_stats
HAVING max(id) IS NOT NULL
ON CONFLICT (step) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
WHERE control.etl_checkpoint.value IS DISTINCT FROM EXCLUDED.value;


SELECT (SELECT count(*) FROM _video_stats)                                AS leidas,
       (SELECT count(*) FROM fact_video_daily f
        JOIN (SELECT DISTINCT date_key, video_id, captured_at FROM _video_stats) v
          ON v.date_key = f.date_key AND v.video_id = f.video_id
         AND v.captured_at = f.captured_at)                                  AS escritas,
       (SELECT count(*) FROM _video_stats WHERE NOT statistics ? 'viewCount') AS rechazadas;
