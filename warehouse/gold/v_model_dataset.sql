-- destino: gold.v_model_dataset
-- depende_de: silver.fact_chart_week, gold.song_week_reaction, gold.v_chart_week, gold.v_song
-- tipo: vista
-- ---------------------------------------------------------------------
-- v_model_dataset: una fila por canción del top 50 y semana. Es la base
-- de la pregunta P2 y del modelo predictivo.
--   * went_up: la semana siguiente quedó en un lugar mejor (número menor).
--     Si salió del chart, cuenta como que no subió. NULL si la semana
--     siguiente todavía no está cargada.
--   * went_up_last_week: llegó a esta semana subiendo (el baseline).
-- ---------------------------------------------------------------------
CREATE VIEW gold.v_model_dataset AS
SELECT c.week_key,
       w.week_end,
       c.song_key,
       s.track_name,
       s.main_artist,
       c.rank,
       c.previous_rank,
       c.weeks_on_chart,
       c.streams,
       n.rank                                                     AS next_rank,
       CASE WHEN nw.week_key IS NOT NULL
            THEN COALESCE(n.rank < c.rank, false) END             AS went_up,
       (c.previous_rank IS NOT NULL AND c.previous_rank > c.rank) AS went_up_last_week,
       COALESCE(r.n_comments, 0)                                  AS n_comments,
       r.pct_pos,
       r.pct_neg,
       r.avg_score,
       COALESCE(rp.n_comments, 0)                                 AS n_comments_prev_week,
       s.lyrics_score
FROM fact_chart_week c
JOIN v_chart_week w ON w.week_key = c.week_key
JOIN v_song s ON s.song_key = c.song_key
LEFT JOIN v_chart_week nw ON nw.week_end = w.week_end + 7
LEFT JOIN fact_chart_week n ON n.week_key = nw.week_key AND n.song_key = c.song_key
LEFT JOIN song_week_reaction r ON r.week_key = c.week_key AND r.song_key = c.song_key
LEFT JOIN song_week_reaction rp
       ON rp.song_key = c.song_key
      AND rp.week_key = to_char(w.week_end - 7, 'YYYYMMDD')::integer
WHERE c.rank <= 50;
