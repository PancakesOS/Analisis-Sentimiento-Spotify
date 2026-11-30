-- destino: gold.v_p1
-- depende_de: silver.fact_chart_week, gold.song_week_reaction, gold.emotion_es, gold.v_chart_week, gold.v_song
-- tipo: vista
-- =====================================================================
-- P1. ¿Qué canciones del top 50 de esta semana tienen la reacción más
--     positiva del público?
--   Solo canciones con 20 comentarios o más en la semana, para no premiar
--   a una canción con 3 comentarios. Se ordena por pct_pos.
-- =====================================================================
CREATE VIEW gold.v_p1 AS
SELECT w.week_key,
       w.week_end,
       w.recency,
       f.rank,
       f.song_key,
       s.track_name,
       s.main_artist,
       s.artists,
       r.n_comments,
       r.pct_pos,
       r.pct_neu,
       r.pct_neg,
       r.avg_score,
       r.dominant_emotion,
       emotion_es(r.dominant_emotion) AS dominant_emotion_es,
       s.youtube_video_id
FROM fact_chart_week f
JOIN v_chart_week w ON w.week_key = f.week_key
JOIN v_song s ON s.song_key = f.song_key
JOIN song_week_reaction r ON r.week_key = f.week_key AND r.song_key = f.song_key
WHERE f.rank <= 50
  AND r.n_comments >= 20;
