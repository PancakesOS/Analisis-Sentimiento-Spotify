-- destino: gold.v_p3
-- depende_de: silver.fact_chart_week, gold.v_chart_week, gold.v_song
-- tipo: vista
-- =====================================================================
-- P3. ¿El top de México está más triste o más alegre que hace un mes?
--   Índice de ánimo de cada semana: Σ(streams × lyrics_score) / Σ(streams)
--   sobre las canciones del top 50 con letra analizada. change_4w es el
--   cambio contra 4 semanas antes. streams_coverage dice qué parte de los
--   streams del top 50 tiene letra analizada. Las participaciones por
--   emoción de la letra ayudan a explicar el cambio.
-- =====================================================================
CREATE VIEW gold.v_p3 AS
WITH weekly AS (
    SELECT w.week_key,
           w.week_end,
           w.recency,
           sum(f.streams * s.lyrics_score) FILTER (WHERE s.lyrics_score IS NOT NULL)
               / NULLIF(sum(f.streams) FILTER (WHERE s.lyrics_score IS NOT NULL), 0) AS mood_index,
           sum(f.streams) FILTER (WHERE s.lyrics_score IS NOT NULL)::numeric
               / sum(f.streams)                                                     AS streams_coverage,
           count(*) FILTER (WHERE s.lyrics_score IS NOT NULL)                       AS songs_with_lyrics,
           count(*)                                                                 AS songs,
           sum(f.streams) FILTER (WHERE s.lyrics_sentiment = 'POS')::numeric
               / sum(f.streams)                                                     AS pct_streams_pos,
           sum(f.streams) FILTER (WHERE s.lyrics_sentiment = 'NEG')::numeric
               / sum(f.streams)                                                     AS pct_streams_neg,
           sum(f.streams) FILTER (WHERE s.lyrics_emotion = 'joy')::numeric
               / sum(f.streams)                                                     AS pct_streams_joy,
           sum(f.streams) FILTER (WHERE s.lyrics_emotion = 'sadness')::numeric
               / sum(f.streams)                                                     AS pct_streams_sadness
    FROM fact_chart_week f
    JOIN v_chart_week w ON w.week_key = f.week_key
    JOIN v_song s ON s.song_key = f.song_key
    WHERE f.rank <= 50
    GROUP BY w.week_key, w.week_end, w.recency
)
SELECT c.week_key,
       c.week_end,
       c.recency,
       round(c.mood_index, 4)                   AS mood_index,
       round(c.mood_index - p.mood_index, 4)    AS change_4w,
       round(c.streams_coverage, 4)             AS streams_coverage,
       c.songs_with_lyrics,
       c.songs,
       round(COALESCE(c.pct_streams_pos, 0), 4)     AS pct_streams_pos,
       round(COALESCE(c.pct_streams_neg, 0), 4)     AS pct_streams_neg,
       round(COALESCE(c.pct_streams_joy, 0), 4)     AS pct_streams_joy,
       round(COALESCE(c.pct_streams_sadness, 0), 4) AS pct_streams_sadness
FROM weekly c
LEFT JOIN weekly p ON p.week_end = c.week_end - 28;
