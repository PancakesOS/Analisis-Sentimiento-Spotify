-- prueba: reaccion_proporciones
-- capa: gold
-- tabla: gold.song_week_reaction
-- severidad: bloquea
-- busca: parejas canción–semana cuyas proporciones de positivos, neutros y negativos no suman 1 (tolerancia de 0.001 por el redondeo), o sin comentarios.
-- si_falla: la corrida queda con estado fallo y el log lo marca como error; los pasos de gold ya corrieron, así que hay que revisar song_week_reaction.sql antes de la siguiente corrida.
-- por_que: es la tabla que lee el dashboard. Si las proporciones no suman 1, las barras de P1 y los porcentajes del resumen están mal.
SELECT week_key, song_key, n_comments, pct_pos, pct_neu, pct_neg
FROM song_week_reaction
WHERE abs(pct_pos + pct_neu + pct_neg - 1) > 0.001 OR n_comments <= 0
ORDER BY week_key, song_key;
