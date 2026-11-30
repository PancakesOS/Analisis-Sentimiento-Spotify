"""silver.fact_chart_week: una canción en una semana del chart.

  1. Si la semana ya estaba cargada con otro archivo (Spotify corrigió el
     chart y lo descargué otra vez), la semana se reemplaza completa: se
     borran sus filas y el archivo anterior queda como replaced.
  2. Inserta las filas del archivo (rank, peak_rank, previous_rank,
     weeks_on_chart, streams).
  3. Si las semanas llegaron en desorden, una canción pudo quedar partida
     en dos song_key; reconcile las une aquí mismo, en la misma
     transacción (ver transform/song_identity.py).

Todo pasa en la transacción del archivo que abre el orquestador.
"""

from transform.song_identity import reconcile
from warehouse.registry import Result

TARGET = "silver.fact_chart_week"
DEPENDS_ON = ["silver.dim_song", "silver.song_uri", "silver.song_artist"]
UNIT = "chart_file"


def apply(cur, unit, result: Result, log=None) -> None:
    wk, song_key = unit.week_key, unit.shared["song_key"]
    cur.execute("SELECT file_name FROM etl_loaded_file "
                "WHERE chart_week_end = %s AND status = 'loaded' FOR UPDATE", (unit.week_end,))
    previous = cur.fetchone()
    if previous:
        cur.execute("UPDATE etl_loaded_file SET status = 'replaced', detail = %s "
                    "WHERE chart_week_end = %s AND status = 'loaded'",
                    (f"reemplazado por {unit.file_name}", unit.week_end))
        cur.execute("DELETE FROM fact_chart_week WHERE week_key = %s", (wk,))
        unit.shared["replaced"] = previous[0]
    cur.executemany(
        """
        INSERT INTO fact_chart_week (week_key, song_key, rank, peak_rank, previous_rank,
                                     weeks_on_chart, streams)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, [(wk, song_key[r.uri], r.rank, r.peak_rank, r.previous_rank, r.weeks_on_chart,
               r.streams) for r in unit.rows])
    merged = reconcile(cur, log)
    result.read += len(unit.rows)
    result.written += len(unit.rows)
    result.detail["semanas"] = result.detail.get("semanas", []) + [unit.week_end.isoformat()]
    if merged:
        result.detail["canciones_unidas"] = result.detail.get("canciones_unidas", 0) + merged
