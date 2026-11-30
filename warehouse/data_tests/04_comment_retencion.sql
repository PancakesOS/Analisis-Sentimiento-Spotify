-- prueba: comment_retencion
-- capa: silver
-- tabla: silver.fact_comment, bronze.youtube_comment
-- severidad: bloquea
-- busca: texto de comentarios que lleva más de 30 días guardado, en silver o en bronze.
-- si_falla: no se actualiza gold en esta corrida, la corrida queda con estado fallo y el log dice que hay que correr transform.retention (que borra lo de 29 días o más).
-- por_que: las políticas de YouTube no permiten guardar el texto de un comentario más de 30 días. Es una regla legal, no de calidad: se detiene todo hasta que se cumpla.
SELECT 'silver.fact_comment' AS tabla, count(*) AS filas, min(ingested_at) AS mas_vieja
FROM fact_comment WHERE ingested_at < now() - interval '30 days'
HAVING count(*) > 0
UNION ALL
SELECT 'bronze.youtube_comment', count(*), min(loaded_at)
FROM bronze.youtube_comment WHERE loaded_at < now() - interval '30 days'
HAVING count(*) > 0;
