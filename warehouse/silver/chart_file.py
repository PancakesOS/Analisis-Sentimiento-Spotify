"""Unidad de trabajo del chart: un CSV de bronze.chart_record que todavía no está en silver.

No es un paso: es lo que comparten los cinco pasos del chart, cada uno con
su tabla destino:

    silver/dim_artist.py → silver/dim_song.py → silver/song_uri.py
        → silver/song_artist.py → silver/fact_chart_week.py

El orquestador (warehouse/run.py) los corre en ese orden (el de sus
dependencias) para cada archivo pendiente, dentro de UNA transacción por
archivo: o queda todo el archivo en silver o no queda nada, y la siguiente
corrida lo vuelve a intentar. Al final, finish() registra el archivo en
control.etl_loaded_file.

  * Punto de control: control.etl_loaded_file. Un archivo de bronze está
    pendiente si su sha256 todavía no está ahí (ni cargado, ni
    reemplazado, ni rechazado).
  * Orden: de la semana más vieja a la más nueva, porque la identidad de
    una canción depende de la semana anterior (previous_rank). En la misma
    semana, el archivo que llegó al final queda como el vigente.
  * Validación (prepare): nombre con fecha en jueves, encabezado exacto,
    tipos y rangos de cada fila, rank y uri sin repetir, y hasta 5 lugares
    faltantes (Spotify borra de los charts históricos las canciones que
    retira: el CSV del 2026-02-05 no trae el lugar 34). Si algo falla, el
    archivo completo se rechaza con su motivo (reject) y no se carga nada
    de él: un chart a medias daría lugares y streams incompletos.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from transform.normalize import split_artists
from warehouse.bronze.chart_record import raw_copy_name
from warehouse.registry import reject as reject_row

UNIT = "chart_file"
EXPECTED_HEADER = ["rank", "uri", "artist_names", "track_name", "source",
                   "peak_rank", "previous_rank", "weeks_on_chart", "streams"]
CHART_ROWS = 200
MAX_MISSING_RANKS = 5
THURSDAY = 3  # date.weekday(): lunes = 0
FILE_NAME_RE = re.compile(r"^regional-mx-weekly-(\d{4}-\d{2}-\d{2})(?: ?\(\d+\))?\.csv$")
URI_RE = re.compile(r"^spotify:track:[0-9A-Za-z]{22}$")
MAX_REPORTED_ERRORS = 5


class InvalidFile(Exception):
    """El archivo no es un chart semanal de México con el formato esperado."""


@dataclass(frozen=True)
class ChartRow:
    rank: int
    uri: str
    artists: tuple[str, ...]
    track_name: str
    source: str | None
    peak_rank: int
    previous_rank: int | None
    weeks_on_chart: int
    streams: int


@dataclass
class ChartFile:
    """Un CSV pendiente y lo que cada paso le deja al siguiente (en shared)."""
    sha256: str
    file_name: str
    records: list
    note: str | None
    week_end: date | None = None
    rows: list[ChartRow] = field(default_factory=list)
    shared: dict = field(default_factory=dict)

    @property
    def week_key(self) -> int:
        return week_key(self.week_end)

    @property
    def raw_path(self) -> str:
        return f"charts/{raw_copy_name(self.file_name, self.sha256)}"


def week_key(week_end: date) -> int:
    """date_key (AAAAMMDD) del jueves que identifica la semana."""
    return int(week_end.strftime("%Y%m%d"))


def parse_week(file_name: str) -> date:
    """Fecha de fin de semana (jueves) a partir del nombre del archivo."""
    match = FILE_NAME_RE.match(file_name)
    if not match:
        raise InvalidFile("el nombre no es regional-mx-weekly-AAAA-MM-DD.csv")
    try:
        week_end = date.fromisoformat(match.group(1))
    except ValueError:
        raise InvalidFile(f"la fecha {match.group(1)} del nombre no existe")
    if week_end.weekday() != THURSDAY:
        raise InvalidFile(f"la fecha {week_end} del nombre no es jueves; "
                          "el chart semanal termina en jueves")
    return week_end


def _int(value: str, name: str, low: int, high: int | None = None) -> int:
    try:
        number = int(value)
    except ValueError:
        raise ValueError(f"{name} no es un entero ({value!r})")
    if number < low or (high is not None and number > high):
        rango = f"{low} a {high}" if high is not None else f"al menos {low}"
        raise ValueError(f"{name} = {number} fuera de rango ({rango})")
    return number


def parse_row(raw: dict) -> ChartRow:
    """Valida una fila del CSV y la convierte a tipos de Python."""
    uri = raw["uri"].strip()
    if not URI_RE.match(uri):
        raise ValueError(f"uri inválida ({uri!r})")
    artists = tuple(split_artists(raw["artist_names"]))
    if not artists:
        raise ValueError("artist_names vacío")
    track_name = raw["track_name"].strip()
    if not track_name:
        raise ValueError("track_name vacío")
    previous = raw["previous_rank"].strip()
    previous_rank = None if previous == "-1" else _int(previous, "previous_rank", 1, CHART_ROWS)
    return ChartRow(
        rank=_int(raw["rank"], "rank", 1, CHART_ROWS),
        uri=uri,
        artists=artists,
        track_name=track_name,
        source=raw["source"].strip() or None,
        peak_rank=_int(raw["peak_rank"], "peak_rank", 1, CHART_ROWS),
        previous_rank=previous_rank,
        weeks_on_chart=_int(raw["weeks_on_chart"], "weeks_on_chart", 1),
        streams=_int(raw["streams"], "streams", 0),
    )


def missing_ranks(rows: list[ChartRow], chart_size: int = CHART_ROWS) -> list[int]:
    """Lugares del 1 al chart_size que no vienen en el archivo."""
    return sorted(set(range(1, chart_size + 1)) - {r.rank for r in rows})


def parse_records(records: list[list[str]], expected_rows: int = CHART_ROWS,
                  max_missing: int = MAX_MISSING_RANKS) -> list[ChartRow]:
    """Valida los renglones de un CSV (el primero es el encabezado).

    Lanza InvalidFile con los primeros errores encontrados.
    """
    if not records or records[0] != EXPECTED_HEADER:
        raise InvalidFile(f"encabezado inesperado: {records[0] if records else None}")
    rows, errors = [], []
    for line_number, values in enumerate(records[1:], start=2):
        if not values:
            continue
        if len(values) != len(EXPECTED_HEADER):
            errors.append(f"línea {line_number}: {len(values)} columnas en lugar de "
                          f"{len(EXPECTED_HEADER)}")
            continue
        try:
            rows.append(parse_row(dict(zip(EXPECTED_HEADER, values))))
        except ValueError as e:
            errors.append(f"línea {line_number}: {e}")

    if not errors:
        if not expected_rows - max_missing <= len(rows) <= expected_rows:
            errors.append(f"tiene {len(rows)} filas; se esperan {expected_rows} "
                          f"(se toleran hasta {max_missing} faltantes)")
        repeated_ranks = sorted(k for k, n in Counter(r.rank for r in rows).items() if n > 1)
        if repeated_ranks:
            errors.append(f"rank repetido: {repeated_ranks[:MAX_REPORTED_ERRORS]}")
        repeated_uris = sorted(k for k, n in Counter(r.uri for r in rows).items() if n > 1)
        if repeated_uris:
            errors.append(f"uri repetida: {repeated_uris[:MAX_REPORTED_ERRORS]}")
    if errors:
        extra = (f" (y {len(errors) - MAX_REPORTED_ERRORS} más)"
                 if len(errors) > MAX_REPORTED_ERRORS else "")
        raise InvalidFile("; ".join(errors[:MAX_REPORTED_ERRORS]) + extra)
    return sorted(rows, key=lambda r: r.rank)


def parse_chart(content: bytes) -> list[ChartRow]:
    """Valida un CSV completo (atajo para las pruebas: bronze + parse_records)."""
    from warehouse.bronze.chart_record import records
    rows, note = records(content)
    if rows is None:
        raise InvalidFile(note)
    return parse_records(rows)


# ---------------------------------------------------------------------
# Lo que usa el orquestador.
# ---------------------------------------------------------------------

PENDING_SQL = """
    SELECT b.file_sha256, min(b.file_name), min(b.loaded_at), max(b.note)
    FROM bronze.chart_record b
    WHERE NOT EXISTS (SELECT 1 FROM control.etl_loaded_file f WHERE f.file_sha256 = b.file_sha256)
    GROUP BY b.file_sha256
"""


def pending(conn) -> list[ChartFile]:
    units = []
    for sha256, name, loaded_at, note in conn.execute(PENDING_SQL).fetchall():
        records = [r[0] for r in conn.execute(
            "SELECT fields FROM bronze.chart_record WHERE file_sha256 = %s "
            "AND fields IS NOT NULL ORDER BY record_number", (sha256,))]
        unit = ChartFile(sha256, name, records, note)
        try:
            unit.week_end = parse_week(name)
        except InvalidFile:
            pass
        unit.shared["loaded_at"] = loaded_at
        units.append(unit)
    units.sort(key=lambda u: (u.week_end or date.min, u.shared["loaded_at"], u.file_name))
    return units


def prepare(unit: ChartFile) -> None:
    """Valida el archivo; lanza InvalidFile si no se puede cargar."""
    if unit.note:
        raise InvalidFile(unit.note)
    unit.week_end = parse_week(unit.file_name)
    unit.rows = parse_records(unit.records)


def reject(conn, unit: ChartFile, reason: str) -> int:
    """Registra el archivo como rechazado. Regresa cuántas filas se rechazaron."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO control.etl_loaded_file (file_sha256, file_name, chart_week_end, status,
                                                 detail)
            VALUES (%s, %s, %s, 'rejected', %s)
            ON CONFLICT (file_sha256) DO NOTHING
            """, (unit.sha256, unit.file_name, unit.week_end, reason[:2000]))
        reject_row(cur, "silver.fact_chart_week", f"bronze.chart_record:{unit.sha256}",
                   reason[:500])
    return max(len(unit.records) - 1, 1)


def finish(cur, unit: ChartFile) -> None:
    """Registra el archivo como cargado, con los lugares que no traía el CSV."""
    missing = missing_ranks(unit.rows)
    notes = []
    if unit.shared.get("replaced"):
        notes.append(f"reemplaza a {unit.shared['replaced']}")
    if missing:
        notes.append(f"el CSV no trae los lugares {missing}")
    cur.execute(
        """
        INSERT INTO control.etl_loaded_file (file_sha256, file_name, chart_week_end, row_count,
                                             raw_path, status, detail)
        VALUES (%s, %s, %s, %s, %s, 'loaded', %s)
        """, (unit.sha256, unit.file_name, unit.week_end, len(unit.rows), unit.raw_path,
              "; ".join(notes) or None))
