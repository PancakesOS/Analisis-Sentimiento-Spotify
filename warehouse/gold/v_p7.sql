-- destino: gold.v_p7
-- depende_de: silver.fact_chart_week, gold.song_week_reaction, gold.v_chart_week, gold.v_song
-- tipo: vista
-- =====================================================================
-- P7. ¿Cómo reacciona el público a las canciones de mi sello comparado
--     con los otros sellos?
--   Por semana y sello normalizado: canciones en el top 200 y en el top
--   50, porcentaje de los streams de la semana y reacción promedio
--   ponderada por número de comentarios.
-- =====================================================================
CREATE VIEW gold.v_p7 AS
WITH week_total AS (
    SELECT week_key, sum(streams) AS streams FROM fact_chart_week GROUP BY week_key
)
SELECT f.week_key,
       w.week_end,
       w.recency,
       COALESCE(s.label_norm, '(sin sello)')                         AS label_norm,
       COALESCE(max(s.label_name), '(sin sello)')                    AS label_name,
       count(*)                                                     AS songs_top200,
       count(*) FILTER (WHERE f.rank <= 50)                         AS songs_top50,
       min(f.rank)                                                  AS best_rank,
       sum(f.streams)                                               AS streams,
       round(sum(f.streams)::numeric / t.streams, 4)                AS pct_streams,
       COALESCE(sum(r.n_comments), 0)                               AS n_comments,
       round(sum(r.avg_score * r.n_comments) / NULLIF(sum(r.n_comments), 0), 4) AS avg_reaction,
       round(sum(r.pct_pos * r.n_comments) / NULLIF(sum(r.n_comments), 0), 4)   AS pct_pos
FROM fact_chart_week f
JOIN v_chart_week w ON w.week_key = f.week_key
JOIN v_song s ON s.song_key = f.song_key
JOIN week_total t ON t.week_key = f.week_key
LEFT JOIN song_week_reaction r ON r.week_key = f.week_key AND r.song_key = f.song_key
GROUP BY f.week_key, w.week_end, w.recency, COALESCE(s.label_norm, '(sin sello)'), t.streams;
