"""silver.song_uri: a qué canción pertenece cada URI de Spotify.

Registra las URI que dim_song decidió en este archivo:

  * original: la primera URI de una canción nueva;
  * previous_rank o reentry: una URI nueva de una canción que ya existía
    (por qué se unió queda en link_reason).

Si dos URI del mismo archivo terminan en la misma canción, algo está mal
en song_uri: se detiene la carga del archivo (ROLLBACK) para revisarlo a
mano, en lugar de cargar dos filas de la misma canción en una semana.
"""

from warehouse.registry import Result

TARGET = "silver.song_uri"
DEPENDS_ON = ["silver.dim_song"]
UNIT = "chart_file"


def apply(cur, unit, result: Result) -> None:
    song_key = unit.shared["song_key"]
    relinked, new_songs = unit.shared["relinked"], unit.shared["new_songs"]
    rows = ([(uri, song_key[uri], reason) for uri, reason in relinked]
            + [(r.uri, song_key[r.uri], "original") for r in new_songs])
    if rows:
        cur.executemany(
            "INSERT INTO song_uri (spotify_uri, song_key, link_reason) VALUES (%s, %s, %s)", rows)
    if len({song_key[r.uri] for r in unit.rows}) != len(unit.rows):
        raise ValueError("dos URI del archivo pertenecen a la misma canción en song_uri; "
                         "hay que revisar esa tabla a mano")
    result.read += len(unit.rows)
    result.written += len(rows)
