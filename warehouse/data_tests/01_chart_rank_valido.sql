-- prueba: chart_rank_valido
-- capa: silver
-- tabla: silver.fact_chart_week
-- severidad: bloquea
-- busca: filas con rank fuera de 1 a 200, o dos canciones con el mismo rank en una semana.
-- si_falla: no se actualiza gold en esta corrida (las vistas y la reacción quedan como en la última corrida buena) y la corrida queda con estado fallo en control.etl_run.
-- por_que: el rank es la base de P1, P2, P6 y del modelo. Un rank repetido o fuera de rango solo puede venir de una carga corrupta, y es mejor mostrar la semana anterior que una semana mala.
SELECT week_key, rank, count(*) AS canciones
FROM fact_chart_week
GROUP BY week_key, rank
HAVING count(*) > 1 OR rank NOT BETWEEN 1 AND 200
ORDER BY week_key, rank;
