-- destino: gold.v_p2
-- depende_de: gold.v_model_dataset
-- tipo: vista
-- =====================================================================
-- P2. Las canciones que la gente recibe bien en YouTube, ¿suben en el
--     chart la semana siguiente?
--   Quintiles de pct_pos (1 = reacción más negativa) entre las canciones
--   del top 50 con 20 comentarios o más y semana siguiente conocida, y qué
--   porcentaje de cada quintil subió. La evaluación del modelo está en
--   model_run.
-- =====================================================================
CREATE VIEW gold.v_p2 AS
WITH base AS (
    SELECT *, ntile(5) OVER (ORDER BY pct_pos, avg_score, week_key, song_key) AS quintile
    FROM v_model_dataset
    WHERE went_up IS NOT NULL AND n_comments >= 20
)
SELECT quintile,
       count(*)                          AS songs,
       count(DISTINCT week_key)          AS weeks,
       round(min(pct_pos), 4)            AS min_pct_pos,
       round(max(pct_pos), 4)            AS max_pct_pos,
       round(avg(pct_pos), 4)            AS avg_pct_pos,
       round(avg(went_up::integer), 4)   AS pct_went_up
FROM base
GROUP BY quintile;
