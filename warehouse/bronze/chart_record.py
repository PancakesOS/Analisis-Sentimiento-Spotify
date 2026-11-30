"""bronze.chart_record: cada renglón de cada CSV del chart, como texto.

Lee data/landing/charts/*.csv (los descargo a mano con el botón oficial
de Spotify Charts) y copia a bronze los archivos que no ha visto antes.

  * Punto de control: el sha256 del archivo. Un archivo cuyo sha256 ya
    está en bronze se omite, aunque tenga otro nombre.
  * No valida nada: el renglón queda como lo separa el lector de CSV. La
    validación es de silver (silver/chart_file.py). Si el archivo no se
    puede leer (no está en UTF-8), entra un solo renglón sin campos, con
    el motivo en note, para que silver lo registre como rechazado.
  * Además copia el archivo a data/raw/charts/ con parte del sha256 en el
    nombre: la copia no cambia aunque se borre o reemplace el original.
  * Un archivo, una transacción.
"""

import csv
import hashlib
import io
import os

from warehouse.landing import CHARTS_LANDING, CHARTS_RAW, pg_text
from warehouse.registry import Result

TARGET = "bronze.chart_record"
DEPENDS_ON: list[str] = []


def raw_copy_name(file_name: str, sha256: str) -> str:
    """Nombre de la copia en data/raw/charts/ (regional-mx-weekly-AAAA-MM-DD_<sha12>.csv)."""
    stem = file_name[:-4] if file_name.lower().endswith(".csv") else file_name
    stem = stem.split(" (")[0].split("(")[0].strip()
    return f"{stem}_{sha256[:12]}.csv"


def write_raw_copy(content: bytes, name: str) -> None:
    CHARTS_RAW.mkdir(parents=True, exist_ok=True)
    target = CHARTS_RAW / name
    if target.exists():
        return
    tmp = target.with_suffix(".tmp")
    with tmp.open("wb") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)


def records(content: bytes) -> tuple[list[list[str]] | None, str | None]:
    """(renglones del CSV, motivo si no se pudo leer)."""
    try:
        text = content.decode("utf-8-sig")   # el CSV de Spotify trae BOM
    except UnicodeDecodeError:
        return None, "el archivo no está en UTF-8"
    return [row for row in csv.reader(io.StringIO(text, newline=""))], None


def run(ctx) -> Result:
    result = Result()
    files = sorted(CHARTS_LANDING.glob("*.csv")) if CHARTS_LANDING.is_dir() else []
    known = {r[0] for r in ctx.conn.execute(
        "SELECT DISTINCT file_sha256 FROM bronze.chart_record")}
    for path in files:
        content = path.read_bytes()
        sha256 = hashlib.sha256(content).hexdigest()
        if sha256 in known:
            continue
        known.add(sha256)
        rows, note = records(content)
        write_raw_copy(content, raw_copy_name(path.name, sha256))
        landing_path = f"landing/charts/{path.name}"
        values = ([(sha256, path.name, 0, None, note, landing_path)] if rows is None else
                  [(sha256, path.name, i, [pg_text(v) for v in row], None, landing_path)
                   for i, row in enumerate(rows)])
        with ctx.conn.transaction(), ctx.conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO bronze.chart_record (file_sha256, file_name, record_number, fields,
                                                 note, landing_path)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (file_sha256, record_number) DO NOTHING
                """, values)
        result.read += len(values)
        result.written += len(values)
        result.detail.setdefault("archivos", []).append(path.name)
    return result
