"""bronze.youtube_stats: cada foto de estadísticas de los videos.

stats_snapshot deja en data/raw/stats/AAAA-MM-DD/HHMM.json las respuestas
de videos.list de una foto. El archivo trae {"captured_at": …,
"responses": [...]}; los de antes del 25 de noviembre de 2026 son solo la
lista de respuestas, y su hora sale del nombre (hora de México).

  * Punto de control: la ruta del archivo es la llave (UNIQUE): un archivo
    que ya está en bronze se omite.
  * Un archivo, una fila; todos los archivos nuevos en una transacción.
"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from warehouse.landing import STATS_RAW, pg_json
from warehouse.registry import Result

TARGET = "bronze.youtube_stats"
DEPENDS_ON: list[str] = []
MEXICO = ZoneInfo("America/Mexico_City")


def captured_at(path, payload) -> datetime:
    if isinstance(payload, dict) and payload.get("captured_at"):
        return datetime.fromisoformat(payload["captured_at"])
    day = datetime.strptime(f"{path.parent.name} {path.stem}", "%Y-%m-%d %H%M")
    return day.replace(tzinfo=MEXICO)


def run(ctx) -> Result:
    result = Result()
    known = {r[0] for r in ctx.conn.execute("SELECT landing_path FROM bronze.youtube_stats")}
    files = sorted(STATS_RAW.glob("*/*.json")) if STATS_RAW.is_dir() else []
    rows = []
    for path in files:
        landing_path = f"raw/stats/{path.parent.name}/{path.name}"
        if landing_path in known:
            continue
        text = pg_json(path.read_text(encoding="utf-8", errors="replace"))
        rows.append((landing_path, captured_at(path, json.loads(text)), text))
    if rows:
        with ctx.conn.transaction(), ctx.conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO bronze.youtube_stats (landing_path, captured_at, payload)
                VALUES (%s, %s, %s::jsonb)
                ON CONFLICT (landing_path) DO NOTHING
                """, rows)
            result.written = max(cur.rowcount, 0)
    result.read = len(rows)
    return result
