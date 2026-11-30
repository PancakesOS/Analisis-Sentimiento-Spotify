-- destino: gold.v_label
-- depende_de: silver.dim_song
-- tipo: vista
-- ---------------------------------------------------------------------
-- v_label: un nombre para mostrar por sello normalizado. El CSV escribe
-- el mismo sello de varias formas ("Josa Records" y "Josa Records (Neton
-- Vega)"); se muestra la forma más común.
-- ---------------------------------------------------------------------
CREATE VIEW gold.v_label AS
SELECT label_norm, mode() WITHIN GROUP (ORDER BY label) AS label_name
FROM dim_song
WHERE label_norm IS NOT NULL
GROUP BY label_norm;
