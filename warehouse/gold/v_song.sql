-- destino: gold.v_song
-- depende_de: silver.dim_artist, silver.dim_song, silver.song_artist, gold.v_label
-- tipo: vista
-- ---------------------------------------------------------------------
-- v_song: la canción con lo que necesitan todas las preguntas.
--   * artists: todos sus artistas en orden, separados por coma.
--   * lyrics_score solo para letras en español: el modelo de sentimiento
--     es para español y en inglés da resultados poco confiables. Las
--     letras en inglés quedan fuera de las preguntas de letras, igual que
--     las canciones sin letra.
-- ---------------------------------------------------------------------
CREATE VIEW gold.v_song AS
SELECT s.song_key,
       s.spotify_uri,
       s.track_name,
       a.artist_name AS main_artist,
       s.main_artist_key,
       (SELECT string_agg(a2.artist_name, ', ' ORDER BY sa.artist_order)
        FROM song_artist sa JOIN dim_artist a2 ON a2.artist_key = sa.artist_key
        WHERE sa.song_key = s.song_key)                                   AS artists,
       s.label,
       s.label_norm,
       COALESCE(l.label_name, s.label)                                    AS label_name,
       s.youtube_video_id,
       s.video_match,
       s.lyrics_status,
       s.lyrics_language,
       CASE WHEN s.lyrics_language = 'es' THEN s.lyrics_sentiment END     AS lyrics_sentiment,
       CASE WHEN s.lyrics_language = 'es' THEN s.lyrics_p_pos END         AS lyrics_p_pos,
       CASE WHEN s.lyrics_language = 'es' THEN s.lyrics_p_neu END         AS lyrics_p_neu,
       CASE WHEN s.lyrics_language = 'es' THEN s.lyrics_p_neg END         AS lyrics_p_neg,
       CASE WHEN s.lyrics_language = 'es'
            THEN s.lyrics_p_pos - s.lyrics_p_neg END                      AS lyrics_score,
       CASE WHEN s.lyrics_language = 'es' THEN s.lyrics_emotion END       AS lyrics_emotion,
       s.first_seen_week
FROM dim_song s
JOIN dim_artist a ON a.artist_key = s.main_artist_key
LEFT JOIN v_label l ON l.label_norm = s.label_norm;
