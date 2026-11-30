"""silver.dim_song: una fila por canción, con su título, artista principal y sello.

Para cada fila del CSV pendiente decide a qué canción pertenece su URI:

  1. Si la URI ya está en song_uri, es esa canción.
  2. Si es una URI nueva de una canción que ya existía (Spotify a veces le
     cambia la URI y mantiene su continuidad en el chart): su
     previous_rank lleva a la misma canción en la semana anterior, o es un
     reingreso que sigue la cuenta de weeks_on_chart; en los dos casos con
     el mismo título normalizado y el mismo artista principal (ver
     transform/song_identity.py).
  3. Si no, es una canción nueva y se inserta aquí.

Las canciones que ya existían se sobrescriben (SCD tipo 1) solo si esta
semana es igual o posterior a la última en que aparecieron; si el archivo
es más viejo, solo puede adelantar first_seen_week.

Deja en unit.shared el song_key de cada URI, las URI que se unieron a una
canción existente (relinked), las canciones nuevas y las sobrescritas.
"""

from datetime import timedelta

from transform.normalize import normalize_artist, normalize_label, normalize_title
from transform.song_identity import find_previous_song, find_reentry_song
from warehouse.registry import Result
from warehouse.silver.chart_file import week_key

TARGET = "silver.dim_song"
DEPENDS_ON = ["bronze.chart_record", "silver.dim_artist"]
UNIT = "chart_file"


def apply(cur, unit, result: Result) -> None:
    wk, rows, artist_key = unit.week_key, unit.rows, unit.shared["artist_key"]

    def main_artist(row) -> int:
        return artist_key[normalize_artist(row.artists[0])]

    def values(row) -> tuple:
        return (row.track_name, normalize_title(row.track_name), main_artist(row),
                row.source, normalize_label(row.source))

    cur.execute("SELECT spotify_uri, song_key FROM song_uri WHERE spotify_uri = ANY(%s)",
                ([r.uri for r in rows],))
    song_key: dict[str, int] = dict(cur.fetchall())

    # URI nuevas de canciones que ya existían.
    prev_wk = week_key(unit.week_end - timedelta(days=7))
    used = set(song_key.values())
    relinked = []
    for r in rows:
        if r.uri in song_key:
            continue
        title_norm = normalize_title(r.track_name)
        if r.previous_rank is not None:
            key = find_previous_song(cur, prev_wk, r.previous_rank, title_norm, main_artist(r))
            reason = "previous_rank"
        else:
            key = find_reentry_song(cur, wk, r.weeks_on_chart, title_norm, main_artist(r))
            reason = "reentry"
        if key is not None and key not in used:
            song_key[r.uri] = key
            used.add(key)
            relinked.append((r.uri, reason))

    # Canciones nuevas.
    new_songs = [r for r in rows if r.uri not in song_key]
    if new_songs:
        cur.executemany(
            """
            INSERT INTO dim_song (spotify_uri, track_name, track_name_norm, main_artist_key,
                                  label, label_norm, first_seen_week)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, [(r.uri, *values(r), wk) for r in new_songs])
        cur.execute("SELECT spotify_uri, song_key FROM dim_song WHERE spotify_uri = ANY(%s)",
                    ([r.uri for r in new_songs],))
        song_key.update(cur.fetchall())

    # Canciones que ya existían. La última semana en que aparecían, sin contar
    # esta (si el archivo reemplaza a otro de la misma semana).
    new_uris = {r.uri for r in new_songs}
    existing = [r for r in rows if r.uri not in new_uris]
    cur.execute(
        "SELECT song_key, max(week_key) FROM fact_chart_week "
        "WHERE song_key = ANY(%s) AND week_key <> %s GROUP BY 1",
        ([song_key[r.uri] for r in existing], wk))
    last_week = dict(cur.fetchall())
    newer = [r for r in existing if wk >= last_week.get(song_key[r.uri], 0)]
    updated = 0
    for r in newer:
        cur.execute(
            """
            UPDATE dim_song
            SET track_name = %s, track_name_norm = %s, main_artist_key = %s,
                label = %s, label_norm = %s,
                first_seen_week = LEAST(first_seen_week, %s), updated_at = now()
            WHERE song_key = %s
              AND (track_name, track_name_norm, main_artist_key, label, label_norm, first_seen_week)
                  IS DISTINCT FROM (%s, %s, %s, %s, %s, LEAST(first_seen_week, %s))
            """, (*values(r), wk, song_key[r.uri], *values(r), wk))
        updated += cur.rowcount
    older = [song_key[r.uri] for r in existing if wk < last_week.get(song_key[r.uri], 0)]
    if older:
        cur.execute("UPDATE dim_song SET first_seen_week = %s, updated_at = now() "
                    "WHERE song_key = ANY(%s) AND first_seen_week > %s", (wk, older, wk))
        updated += cur.rowcount

    unit.shared.update(song_key=song_key, relinked=relinked, new_songs=new_songs, newer=newer)
    result.read += len(rows)
    result.written += len(new_songs) + updated
    for k, v in (("canciones_nuevas", len(new_songs)), ("uri_cambiadas", len(relinked))):
        result.detail[k] = result.detail.get(k, 0) + v
