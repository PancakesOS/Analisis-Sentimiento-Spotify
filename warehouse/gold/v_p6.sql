-- destino: gold.v_p6
-- depende_de: silver.fact_chart_week, gold.song_week_reaction, gold.emotion_es, gold.v_chart_week, gold.v_song, gold.v_video_week
-- tipo: vista
-- =====================================================================
-- P6. De las canciones que entraron nuevas esta semana, ¿cuáles generan
--     más conversación y con qué emoción?
--   Debut = previous_rank NULL y weeks_on_chart = 1. Trae los comentarios
--   de su semana de debut, la emoción dominante y las vistas que ganó el
--   video esa semana (NULL si no había fotos de estadísticas).
-- =====================================================================
CREATE VIEW gold.v_p6 AS
SELECT w.week_key,
       w.week_end,
       w.recency,
       f.rank,
       f.song_key,
       s.track_name,
       s.main_artist,
       s.artists,
       f.streams,
       COALESCE(r.n_comments, 0)        AS n_comments,
       r.pct_pos,
       r.avg_score,
       r.dominant_emotion,
       emotion_es(r.dominant_emotion)   AS dominant_emotion_es,
       vw.views_gained,
       vw.days_with_stats,
       s.lyrics_sentiment,
       emotion_es(s.lyrics_emotion)     AS lyrics_emotion_es,
       s.youtube_video_id
FROM fact_chart_week f
JOIN v_chart_week w ON w.week_key = f.week_key
JOIN v_song s ON s.song_key = f.song_key
LEFT JOIN song_week_reaction r ON r.week_key = f.week_key AND r.song_key = f.song_key
LEFT JOIN v_video_week vw ON vw.week_key = f.week_key AND vw.song_key = f.song_key
WHERE f.previous_rank IS NULL
  AND f.weeks_on_chart = 1;
