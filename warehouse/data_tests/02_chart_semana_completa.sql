-- prueba: chart_semana_completa
-- capa: silver
-- tabla: silver.fact_chart_week
-- severidad: bloquea
-- busca: semanas con menos de 195 o más de 200 canciones.
-- si_falla: no se actualiza gold en esta corrida y la corrida queda con estado fallo.
-- por_que: el chart semanal trae 200 canciones; Spotify puede haber retirado hasta 5 de un chart histórico (pasó con el del 2026-02-05). Una semana con menos sería una carga a medias: los porcentajes de streams y el índice de ánimo saldrían mal.
SELECT week_key, count(*) AS canciones
FROM fact_chart_week
GROUP BY week_key
HAVING count(*) NOT BETWEEN 195 AND 200
ORDER BY week_key;
