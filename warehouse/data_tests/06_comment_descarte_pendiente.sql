-- prueba: comment_descarte_pendiente
-- capa: silver
-- tabla: silver.fact_comment
-- severidad: bloquea
-- busca: comentarios que siguen contando (discarded = false) aunque su video ya no es el de su canción o su canción tiene la letra en inglés.
-- si_falla: no se actualiza gold en esta corrida y la corrida queda con estado fallo.
-- por_que: la reacción de una canción incluiría comentarios de otro video (por ejemplo, de un canal de letras) o de un video global en otro idioma. silver/fact_comment.py los marca al final de cada corrida; si alguno se escapa, la reacción saldría mezclada.
SELECT f.comment_id, f.song_key, f.video_id, s.youtube_video_id, s.lyrics_language
FROM fact_comment f
JOIN dim_song s ON s.song_key = f.song_key
WHERE NOT f.discarded
  AND (s.youtube_video_id IS DISTINCT FROM f.video_id OR s.lyrics_language IS NOT DISTINCT FROM 'en')
ORDER BY f.comment_id;
