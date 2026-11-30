-- destino: gold.v_song_longevity
-- depende_de: silver.fact_chart_week, gold.v_song
-- tipo: vista
-- ---------------------------------------------------------------------
-- v_song_longevity: semanas en el chart de cada canción (el máximo de
-- weeks_on_chart, que Spotify cuenta desde su primera aparición, aunque
-- sea anterior a la historia cargada). still_on_chart marca las que
-- siguen en la semana más reciente: su cuenta todavía puede crecer.
-- ---------------------------------------------------------------------
CREATE VIEW gold.v_song_longevity AS
SELECT f.song_key,
       s.track_name,
       s.main_artist,
       s.lyrics_sentiment,
       s.lyrics_score,
       max(f.weeks_on_chart)                                          AS weeks_on_chart,
       min(f.rank)                                                    AS best_rank,
       max(f.week_key) = (SELECT max(week_key) FROM fact_chart_week)  AS still_on_chart
FROM fact_chart_week f
JOIN v_song s ON s.song_key = f.song_key
GROUP BY f.song_key, s.track_name, s.main_artist, s.lyrics_sentiment, s.lyrics_score;
