-- prueba: song_artista_principal
-- capa: silver
-- tabla: silver.dim_song, silver.song_artist
-- severidad: avisa
-- busca: canciones sin artista de orden 1 en la tabla puente, o cuyo artista de orden 1 no es su main_artist_key.
-- si_falla: solo se anota en el log y en control.etl_run; gold sí se actualiza.
-- por_que: afecta a quién se le atribuye la canción en P4 y P7, pero no a los números del chart ni de la reacción. Se corrige volviendo a cargar el archivo de esa semana.
SELECT s.song_key, s.track_name, s.main_artist_key, sa.artist_key AS artista_orden_1
FROM dim_song s
LEFT JOIN song_artist sa ON sa.song_key = s.song_key AND sa.artist_order = 1
WHERE sa.artist_key IS DISTINCT FROM s.main_artist_key
ORDER BY s.song_key;
