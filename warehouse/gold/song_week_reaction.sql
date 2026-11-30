-- destino: gold.song_week_reaction
-- depende_de: silver.fact_comment, silver.dim_date
-- tipo: tabla
-- =====================================================================
-- Reacción del público por canción y semana del chart.
--
-- Recalcula desde cero (DELETE + INSERT) solo las parejas canción–semana
-- que cambiaron:
--   * tienen comentarios ingeridos después de su last_ingested_at, o
--     todavía no tienen fila (comentarios nuevos);
--   * su número de comentarios válidos ya no coincide con n_comments
--     (cambió el descarte: se corrigió un video o una letra quedó en
--     inglés), o ya no les queda ningún comentario válido. Esto solo se
--     revisa en las parejas de los últimos 28 días: después, retention
--     ya borró el texto de sus comentarios y la fila agregada es lo único
--     que queda; recalcularla la perdería.
--
-- Punto de control: la columna last_ingested_at de la misma tabla, así
-- que no hace falta un archivo de estado. Si se corre dos veces, la
-- segunda no encuentra nada que recalcular.
--
-- Medidas: n_comments, pct_pos/neu/neg (proporciones que suman 1),
-- avg_score (promedio de p_pos − p_neg, de −1 a 1) y dominant_emotion
-- (la emoción más frecuente sin contar "others"; si todo es "others",
-- queda "others").
-- =====================================================================

CREATE TEMP TABLE _stale_pairs ON COMMIT DROP AS
WITH valid_pairs AS (
    SELECT to_char(d.chart_week_end, 'YYYYMMDD')::integer AS week_key, f.song_key,
           count(*) AS n, max(f.ingested_at) AS last_ingested_at
    FROM fact_comment f
    JOIN dim_date d ON d.date_key = f.date_key
    WHERE NOT f.discarded
    GROUP BY 1, 2
)
SELECT c.week_key, c.song_key
FROM valid_pairs c
LEFT JOIN song_week_reaction r ON r.week_key = c.week_key AND r.song_key = c.song_key
WHERE r.week_key IS NULL
   OR c.last_ingested_at > r.last_ingested_at
   OR (c.n <> r.n_comments AND r.last_ingested_at > now() - interval '28 days')
UNION
SELECT r.week_key, r.song_key
FROM song_week_reaction r
WHERE r.last_ingested_at > now() - interval '28 days'
  AND NOT EXISTS (SELECT 1 FROM valid_pairs c WHERE c.week_key = r.week_key AND c.song_key = r.song_key);


DELETE FROM song_week_reaction r
USING _stale_pairs p
WHERE r.week_key = p.week_key AND r.song_key = p.song_key;


INSERT INTO song_week_reaction (week_key, song_key, n_comments, pct_pos, pct_neu, pct_neg,
                                avg_score, dominant_emotion, updated_at, last_ingested_at)
SELECT p.week_key, f.song_key,
       count(*),
       round(avg((f.sentiment = 'POS')::int), 4),
       round(avg((f.sentiment = 'NEU')::int), 4),
       round(avg((f.sentiment = 'NEG')::int), 4),
       round(avg(f.score), 4),
       COALESCE(mode() WITHIN GROUP (ORDER BY f.emotion)
                    FILTER (WHERE f.emotion IS NOT NULL AND f.emotion <> 'others'),
                'others'),
       now(),
       max(f.ingested_at)
FROM _stale_pairs p
JOIN dim_date d ON d.chart_week_end = to_date(p.week_key::text, 'YYYYMMDD')
JOIN fact_comment f ON f.date_key = d.date_key AND f.song_key = p.song_key
WHERE NOT f.discarded
GROUP BY p.week_key, f.song_key;


SELECT (SELECT count(*) FROM _stale_pairs) AS leidas,
       (SELECT count(*) FROM song_week_reaction r
        JOIN _stale_pairs p ON p.week_key = r.week_key AND p.song_key = r.song_key) AS escritas,
       0 AS rechazadas;
