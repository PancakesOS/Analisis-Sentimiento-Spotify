-- destino: gold.v_p4
-- depende_de: silver.dim_artist, silver.song_artist, silver.fact_chart_week, gold.song_week_reaction, gold.v_chart_week, gold.v_song
-- tipo: vista
-- =====================================================================
-- P4. ¿Qué artistas tienen letras negativas pero un público feliz?
--   Periodo: las últimas 12 semanas cargadas. Cuenta las canciones de
--   cada artista como principal o como invitado (tabla puente). La
--   reacción es el avg_score ponderado por número de comentarios.
--   negative_lyrics_happy_audience marca la respuesta: 2 canciones o más,
--   letra promedio < 0 y reacción promedio > 0.2.
-- =====================================================================
CREATE VIEW gold.v_p4 AS
WITH recent_weeks AS (
    SELECT week_key FROM v_chart_week WHERE recency <= 12
), recent_songs AS (
    SELECT DISTINCT f.song_key
    FROM fact_chart_week f JOIN recent_weeks USING (week_key)
), reaction AS (
    SELECT r.song_key,
           sum(r.avg_score * r.n_comments) / sum(r.n_comments) AS reaction,
           sum(r.n_comments)                                  AS n_comments
    FROM song_week_reaction r JOIN recent_weeks USING (week_key)
    GROUP BY r.song_key
), per_artist AS (
    SELECT a.artist_key,
           a.artist_name,
           count(*)                                              AS songs,
           count(s.lyrics_score)                                 AS songs_with_lyrics,
           avg(s.lyrics_score)                                   AS avg_lyrics_score,
           count(re.song_key)                                    AS songs_with_reaction,
           sum(re.reaction * re.n_comments) / NULLIF(sum(re.n_comments), 0) AS avg_reaction,
           COALESCE(sum(re.n_comments), 0)                       AS n_comments
    FROM recent_songs rs
    JOIN song_artist sa ON sa.song_key = rs.song_key
    JOIN dim_artist a ON a.artist_key = sa.artist_key
    JOIN v_song s ON s.song_key = rs.song_key
    LEFT JOIN reaction re ON re.song_key = rs.song_key
    GROUP BY a.artist_key, a.artist_name
)
SELECT artist_key,
       artist_name,
       songs,
       songs_with_lyrics,
       round(avg_lyrics_score, 4) AS avg_lyrics_score,
       songs_with_reaction,
       round(avg_reaction, 4)     AS avg_reaction,
       n_comments,
       COALESCE(songs >= 2 AND avg_lyrics_score < 0 AND avg_reaction > 0.2, false)
                                  AS negative_lyrics_happy_audience
FROM per_artist;
