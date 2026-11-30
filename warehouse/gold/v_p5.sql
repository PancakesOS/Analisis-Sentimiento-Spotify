-- destino: gold.v_p5
-- depende_de: gold.v_song_longevity
-- tipo: vista
-- =====================================================================
-- P5. ¿Cuántas semanas aguanta en el top una canción con letra positiva
--     contra una con letra negativa?
--   Mediana y promedio de semanas en el chart por sentimiento de la letra.
--   still_on_chart cuenta las que siguen en el chart (su cuenta puede
--   crecer, así que la mediana real es igual o mayor).
-- =====================================================================
CREATE VIEW gold.v_p5 AS
SELECT lyrics_sentiment,
       count(*)                                                     AS songs,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY weeks_on_chart)  AS median_weeks,
       round(avg(weeks_on_chart), 1)                                AS avg_weeks,
       count(*) FILTER (WHERE still_on_chart)                       AS still_on_chart
FROM v_song_longevity
WHERE lyrics_sentiment IS NOT NULL
GROUP BY lyrics_sentiment;
