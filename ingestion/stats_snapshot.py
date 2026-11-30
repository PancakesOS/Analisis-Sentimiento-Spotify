"""stats_snapshot: foto de vistas, likes y comentarios de cada video seguido.

Es el único dato que no se puede recuperar después: la API solo da el
total de hoy, no el de un día que ya pasó. Por eso no corre solo a las
23:50 como decía el RFC: cron lo revisa cada 10 minutos y toma la foto si
la última del día tiene más de 55 minutos (a lo más una por hora). Si la
Mac pasa dormida casi todo el día, basta con que esté despierta unos 10
minutos para que ese día tenga su foto. Cuesta 1 unidad por cada 50
videos, unas 2 a 4 unidades por foto.

  1. Toma los youtube_video_id de dim_song.
  2. Hace videos.list en lotes de 50.
  3. Deja las respuestas en la zona de aterrizaje,
     raw/stats/AAAA-MM-DD/HHMM.json, con la hora de la foto:
     {"captured_at": "…", "responses": [...]}.

Es solo ingesta: el orquestador copia el archivo a bronze.youtube_stats y
silver/fact_video_daily.sql lo convierte en una fila por video y día.
"""

import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg

from common.jobs import RAW_DIR, pg_params, setup_logging, single_run
from ingestion.youtube_client import (DAILY_QUOTA, ApiKeyError, QuotaExceeded, YouTubeClient,
                                      YouTubeError)
from warehouse.registry import record_job

JOB = "stats_snapshot"
STATS_RAW = RAW_DIR / "stats"
MEXICO = ZoneInfo("America/Mexico_City")
BATCH = 50
MIN_GAP_MINUTES = 55   # corre cada 10 minutos, pero toma la foto a lo más una vez por hora


def last_photo_today(now: datetime) -> datetime | None:
    """Hora de la última foto de hoy, según los archivos de la zona de aterrizaje."""
    folder = STATS_RAW / now.date().isoformat()
    names = sorted(p.stem for p in folder.glob("*.json")) if folder.is_dir() else []
    if not names:
        return None
    return datetime.strptime(f"{folder.name} {names[-1]}", "%Y-%m-%d %H%M").replace(tzinfo=MEXICO)


def run(log, pg: dict) -> int:
    started, started_utc = time.monotonic(), datetime.now(timezone.utc)
    now = datetime.now(MEXICO)
    stats = Counter()
    yt = None
    videos: list[str] = []
    try:
        last = last_photo_today(now)
        if last is not None and now - last < timedelta(minutes=MIN_GAP_MINUTES):
            stats["omitida"] = 1
            return 0
        with psycopg.connect(**pg, connect_timeout=10, autocommit=True) as conn:
            videos = [r[0] for r in conn.execute(
                "SELECT DISTINCT youtube_video_id FROM dim_song "
                "WHERE youtube_video_id IS NOT NULL ORDER BY 1")]
        log.info("inicio; fecha=%s videos=%d", now.date(), len(videos))
        if not videos:
            return 0
        yt = YouTubeClient(pg)
        responses = []
        for i in range(0, len(videos), BATCH):
            batch = videos[i:i + BATCH]
            try:
                response = yt.call("videos.list", part="statistics", id=",".join(batch),
                                   maxResults=BATCH)
            except (QuotaExceeded, ApiKeyError) as e:
                stats["errores"] += 1
                log.error("%s; la foto queda incompleta y se completa en la siguiente hora", e)
                break
            except YouTubeError as e:
                stats["errores"] += 1
                log.error("videos.list falló para el lote %d: %s", i // BATCH + 1, e)
                continue
            responses.append(response)
            found = {item["id"] for item in response.get("items", [])
                     if item.get("statistics", {}).get("viewCount") is not None}
            stats["videos"] += len(found)
            stats["no_disponibles"] += len(set(batch) - found)
        if responses:
            folder = STATS_RAW / now.date().isoformat()
            folder.mkdir(parents=True, exist_ok=True)
            target = folder / f"{now:%H%M}.json"
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps({"captured_at": now.isoformat(), "responses": responses}),
                           encoding="utf-8")
            os.replace(tmp, target)
    except psycopg.OperationalError as e:
        stats["errores"] += 1
        log.error("No se pudo conectar a PostgreSQL; se reintenta en la siguiente hora: %s", e)
    except Exception:
        stats["errores"] += 1
        log.exception("Error inesperado; se reintenta en la siguiente hora")
    finally:
        units = yt.units_spent if yt else 0
        day = yt.used_today() if yt else None
        if yt:
            yt.close()
        if not stats["omitida"]:
            log.info("fin; duracion=%.1fs videos_con_datos=%d no_disponibles=%d unidades=%d "
                     "cuota_dia=%s/%d errores=%d", time.monotonic() - started, stats["videos"],
                     stats["no_disponibles"], units, day if day is not None else "-",
                     DAILY_QUOTA, stats["errores"])
            record_job(pg, "ingesta.stats_snapshot", "ingesta", started_utc,
                       "error" if stats["errores"] else "ok", read=len(videos),
                       written=stats["videos"], rejected=stats["no_disponibles"],
                       detail={"unidades": units})
    return stats["errores"]


def main() -> None:
    log = setup_logging(JOB)
    try:
        pg = pg_params()
        os.environ["YOUTUBE_API_KEY"]
    except KeyError as e:
        log.error("Falta la variable de entorno %s: revisa .env y docker-compose.yml", e)
        sys.exit(1)
    with single_run(JOB) as acquired:
        if not acquired:
            log.warning("Otra corrida de %s sigue en curso; esta se omite", JOB)
            return
        errors = run(log, pg)
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
