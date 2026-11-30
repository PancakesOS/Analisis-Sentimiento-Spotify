#!/bin/sh
# Arranque del contenedor batch.
#
# 1. cron no hereda las variables de entorno del contenedor: se copian a
#    /etc/environment para que los trabajos las vean.
# 2. Corre una vez el orquestador del almacén antes que nada: carga los CSV
#    del chart a bronze y silver y crea las vistas de gold, de las que
#    dependen los demás trabajos y el dashboard.
# 3. En segundo plano corre una vez la ingesta (videos, estadísticas y
#    letras) y otra vez el orquestador, para no esperar a su horario (en un
#    clon nuevo, el dashboard tiene datos en minutos y no hasta la siguiente
#    hora). Cada trabajo tiene su candado: si cron lo lanza mientras tanto,
#    esa corrida se omite. Si algo falla, cron lo vuelve a intentar.
# 4. Deja cron en primer plano como proceso principal del contenedor.

printenv | grep -E '^(POSTGRES_|YOUTUBE_|KAFKA_|TZ=|HF_|TRANSFORMERS_)' > /etc/environment

cd /app
PY=/app/.venv/bin/python

$PY -m warehouse.run > /dev/null 2>> /app/logs/cron_errors.log \
    || echo "warehouse.run terminó con errores o pruebas fallidas; ver logs/warehouse.log"

(
    for job in ingestion.video_finder ingestion.stats_snapshot ingestion.lyrics_fetcher warehouse.run; do
        $PY -m "$job" > /dev/null 2>> /app/logs/cron_errors.log \
            || echo "$job terminó con errores; ver logs/" >> /app/logs/cron_errors.log
    done
) &

exec cron -f
