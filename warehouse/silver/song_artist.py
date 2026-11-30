"""silver.song_artist: tabla puente canción–artista, con el orden de cada artista.

Para las canciones nuevas y las que dim_song sobrescribió en este archivo,
reemplaza sus artistas por los del CSV (artist_order 1 = principal). Así
cuenta cada colaboración: Victor Mendivil aparece en 15 canciones de una
semana, 3 de ellas como invitado.
"""

from transform.normalize import normalize_artist
from warehouse.registry import Result

TARGET = "silver.song_artist"
DEPENDS_ON = ["silver.dim_song", "silver.dim_artist"]
UNIT = "chart_file"


def apply(cur, unit, result: Result) -> None:
    song_key, artist_key = unit.shared["song_key"], unit.shared["artist_key"]
    refreshed = unit.shared["new_songs"] + unit.shared["newer"]
    rows = []
    if refreshed:
        keys = [song_key[r.uri] for r in refreshed]
        cur.execute("DELETE FROM song_artist WHERE song_key = ANY(%s)", (keys,))
        rows = [(song_key[r.uri], artist_key[normalize_artist(name)], order)
                for r in refreshed for order, name in enumerate(r.artists, start=1)]
        cur.executemany(
            "INSERT INTO song_artist (song_key, artist_key, artist_order) VALUES (%s, %s, %s)",
            rows)
    result.read += len(unit.rows)
    result.written += len(rows)
