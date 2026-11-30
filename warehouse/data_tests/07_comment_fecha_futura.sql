-- prueba: comment_fecha_futura
-- capa: silver
-- tabla: silver.fact_comment
-- severidad: avisa
-- busca: comentarios publicados más de una hora después de haberse guardado (una fecha en el futuro).
-- si_falla: solo se anota en el log y en control.etl_run; gold sí se actualiza.
-- por_que: puede ser un reloj desfasado o un dato raro de la API. Son pocos y solo afectan a su propia semana, así que detener todo sería peor que dejarlos y revisarlos.
SELECT comment_id, published_at, ingested_at
FROM fact_comment
WHERE published_at > ingested_at + interval '1 hour'
ORDER BY published_at DESC;
