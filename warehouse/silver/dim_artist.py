"""silver.dim_artist: los artistas del chart, uno por nombre normalizado.

Lee las filas del CSV pendiente (bronze.chart_record, ya validadas por
chart_file.prepare) y:

  * agrega los artistas nuevos: la llave es el nombre normalizado, así
    que "Neton Vega" y "NETON VEGA" son el mismo artista;
  * si el archivo es de la semana más reciente cargada, sobrescribe cómo
    se escribe el nombre (SCD tipo 1); un archivo viejo cargado tarde no
    lo regresa a una versión anterior.

Deja en unit.shared["artist_key"] el artist_key de cada nombre
normalizado del archivo, para los pasos siguientes.
"""

from transform.normalize import normalize_artist
from warehouse.registry import Result

TARGET = "silver.dim_artist"
DEPENDS_ON = ["bronze.chart_record"]
UNIT = "chart_file"


def apply(cur, unit, result: Result) -> None:
    cur.execute("SELECT COALESCE(max(week_key), 0) FROM fact_chart_week")
    is_newest_week = unit.week_key >= cur.fetchone()[0]

    artists: dict[str, str] = {}
    for row in unit.rows:
        for name in row.artists:
            artists.setdefault(normalize_artist(name), name)
    cur.execute("SELECT artist_name_norm FROM dim_artist WHERE artist_name_norm = ANY(%s)",
                (list(artists),))
    existing = {r[0] for r in cur.fetchall()}
    new = [(name, norm) for norm, name in artists.items() if norm not in existing]
    if new:
        cur.executemany("INSERT INTO dim_artist (artist_name, artist_name_norm) VALUES (%s, %s)",
                        new)
    renamed = 0
    if is_newest_week:
        for norm, name in artists.items():
            if norm in existing:
                cur.execute("UPDATE dim_artist SET artist_name = %s, updated_at = now() "
                            "WHERE artist_name_norm = %s AND artist_name <> %s",
                            (name, norm, name))
                renamed += cur.rowcount
    cur.execute("SELECT artist_name_norm, artist_key FROM dim_artist "
                "WHERE artist_name_norm = ANY(%s)", (list(artists),))
    unit.shared["artist_key"] = dict(cur.fetchall())

    result.read += len(unit.rows)
    result.written += len(new) + renamed
    result.detail["artistas_nuevos"] = result.detail.get("artistas_nuevos", 0) + len(new)
