-- destino: gold.v_video_week
-- depende_de: silver.dim_date, silver.fact_video_daily
-- tipo: vista
-- ---------------------------------------------------------------------
-- v_video_week: vistas que ganó el video de cada canción en cada semana.
-- fact_video_daily guarda totales acumulados; la ganancia entre dos fotos
-- se le cuenta a la semana de la foto más nueva, así que la suma de una
-- semana va de la última foto anterior a la semana a la última de la
-- semana. La primera foto de un video no tiene contra qué compararse.
-- ---------------------------------------------------------------------
CREATE VIEW gold.v_video_week AS
WITH diffs AS (
    SELECT v.song_key,
           to_char(d.chart_week_end, 'YYYYMMDD')::integer AS week_key,
           v.view_count - lag(v.view_count) OVER (PARTITION BY v.song_key, v.video_id
                                                  ORDER BY v.date_key) AS gained
    FROM fact_video_daily v
    JOIN dim_date d ON d.date_key = v.date_key
)
SELECT week_key, song_key,
       sum(gained)   AS views_gained,
       count(gained) AS days_with_stats
FROM diffs
GROUP BY week_key, song_key;
