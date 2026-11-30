-- destino: gold.v_business_check
-- depende_de: gold.v_model_dataset, gold.v_p1
-- tipo: vista
-- =====================================================================
-- Criterio de negocio (RFC, sección 10): de las canciones que el resumen
-- del dashboard propone promover cada semana (las 6 primeras de v_p1,
-- con el mismo orden), ¿cuántas subieron la semana siguiente, contra la
-- tasa de todo el top 50? Solo semanas con la semana siguiente cargada.
-- =====================================================================
CREATE VIEW gold.v_business_check AS
WITH picks AS (
    SELECT week_key, song_key,
           row_number() OVER (PARTITION BY week_key
                              ORDER BY pct_pos DESC, avg_score DESC, rank) AS pick
    FROM v_p1
)
SELECT d.week_key,
       d.week_end,
       count(*) FILTER (WHERE p.pick <= 6)                   AS candidates,
       count(*) FILTER (WHERE p.pick <= 6 AND d.went_up)     AS candidates_up,
       count(*)                                              AS top50,
       count(*) FILTER (WHERE d.went_up)                     AS top50_up
FROM v_model_dataset d
LEFT JOIN picks p ON p.week_key = d.week_key AND p.song_key = d.song_key
WHERE d.went_up IS NOT NULL
GROUP BY d.week_key, d.week_end
HAVING count(*) FILTER (WHERE p.pick <= 6) > 0;
