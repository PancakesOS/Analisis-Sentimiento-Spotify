"""Copia a bronze los archivos JSON de una carpeta de la zona de aterrizaje.

Lo usan bronze/lyrics_response.py (data/raw/lyrics/) y
bronze/youtube_search.py (data/raw/search/): un archivo por canción,
<id de la URI>.json, que se reescribe si se vuelve a consultar la API.

  * Punto de control: la fecha de modificación de cada archivo
    (control.etl_checkpoint). Solo se abren los archivos nuevos o que
    cambiaron desde la corrida anterior.
  * Llave: (spotify_uri, sha256 del contenido). Si un archivo se reescribe
    con el mismo contenido, no entra otra fila.
  * Un bloque de BLOCK archivos, una transacción, con su punto de control.
"""

import hashlib

from warehouse.landing import pg_json, uri_from_file
from warehouse.registry import Result, get_checkpoint, set_checkpoint

BLOCK = 100


def load_folder(ctx, folder, table: str, step: str) -> Result:
    result = Result()
    seen: dict = dict(get_checkpoint(ctx.conn, step, {}))
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    changed = [p for p in files if seen.get(p.name) != p.stat().st_mtime_ns]
    for i in range(0, len(changed), BLOCK):
        block = changed[i:i + BLOCK]
        rows = []
        for path in block:
            content = path.read_bytes()
            rows.append((uri_from_file(path), hashlib.sha256(content).hexdigest(),
                         pg_json(content.decode("utf-8", errors="replace")),
                         f"raw/{folder.name}/{path.name}"))
        with ctx.conn.transaction(), ctx.conn.cursor() as cur:
            cur.executemany(
                f"""
                INSERT INTO {table} (spotify_uri, payload_sha256, payload, landing_path)
                VALUES (%s, %s, %s::jsonb, %s)
                ON CONFLICT (spotify_uri, payload_sha256) DO NOTHING
                """, rows)
            written = max(cur.rowcount, 0)
            for path in block:
                seen[path.name] = path.stat().st_mtime_ns
            set_checkpoint(cur, step, seen)
        result.read += len(block)
        result.written += written
    return result
