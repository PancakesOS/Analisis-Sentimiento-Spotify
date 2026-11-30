-- destino: gold.emotion_es
-- depende_de: (ninguna)
-- tipo: funcion
-- Nombre en español de cada emoción del modelo (para mostrarla).
CREATE OR REPLACE FUNCTION gold.emotion_es(emotion text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE emotion
        WHEN 'joy'      THEN 'alegría'
        WHEN 'sadness'  THEN 'tristeza'
        WHEN 'anger'    THEN 'enojo'
        WHEN 'fear'     THEN 'miedo'
        WHEN 'surprise' THEN 'sorpresa'
        WHEN 'disgust'  THEN 'asco'
        WHEN 'others'   THEN 'sin emoción clara'
    END
$$;
