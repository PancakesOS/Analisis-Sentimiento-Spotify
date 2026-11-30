-- prueba: comment_probabilidades
-- capa: silver
-- tabla: silver.fact_comment
-- severidad: bloquea
-- busca: comentarios cuyas probabilidades p_pos + p_neu + p_neg no suman 1 (con tolerancia de 0.01 por el redondeo) o cuyo sentiment no es la clase con mayor probabilidad.
-- si_falla: no se actualiza gold en esta corrida y la corrida queda con estado fallo.
-- por_que: indica que el modelo de sentimiento o la carga se rompieron. Publicar la reacción con esas filas daría porcentajes de positivos y negativos falsos, que es justo lo que Laura usa para decidir.
SELECT comment_id, p_pos, p_neu, p_neg, sentiment
FROM fact_comment
WHERE abs(p_pos + p_neu + p_neg - 1) > 0.01
   OR (sentiment = 'POS' AND p_pos < GREATEST(p_neu, p_neg))
   OR (sentiment = 'NEU' AND p_neu < GREATEST(p_pos, p_neg))
   OR (sentiment = 'NEG' AND p_neg < GREATEST(p_pos, p_neu))
ORDER BY comment_id;
