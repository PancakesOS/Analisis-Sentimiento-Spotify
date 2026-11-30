-- destino: gold.v_chart_week
-- depende_de: silver.dim_date, silver.fact_chart_week
-- tipo: vista
-- ---------------------------------------------------------------------
-- v_chart_week: las semanas del chart cargadas.
-- ---------------------------------------------------------------------
CREATE VIEW gold.v_chart_week AS
SELECT w.week_key,
       d.date                                       AS week_end,
       d.date - 6                                   AS week_start,
       row_number() OVER (ORDER BY w.week_key DESC) AS recency
FROM (SELECT DISTINCT week_key FROM fact_chart_week) AS w
JOIN dim_date d ON d.date_key = w.week_key;
