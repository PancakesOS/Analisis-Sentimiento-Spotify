-- prueba: video_vistas_bajan
-- capa: silver
-- tabla: silver.fact_video_daily
-- severidad: avisa
-- busca: videos cuyas vistas acumuladas bajan de un día al siguiente.
-- si_falla: solo se anota en el log y en control.etl_run; gold sí se actualiza.
-- por_que: un contador acumulado no debería bajar, pero YouTube a veces quita vistas que considera falsas. La foto no está mal tomada: es lo que dijo la API. Se avisa porque las vistas ganadas de esa semana (P6) salen más bajas, incluso negativas.
SELECT song_key, video_id, date_key, view_count, vistas_dia_anterior
FROM (
    SELECT song_key, video_id, date_key, view_count,
           lag(view_count) OVER (PARTITION BY song_key, video_id ORDER BY date_key) AS vistas_dia_anterior
    FROM fact_video_daily
) x
WHERE view_count < vistas_dia_anterior
ORDER BY song_key, date_key;
