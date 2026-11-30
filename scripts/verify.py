"""Verificación: la base cuadra con los archivos de entrada y la zona cruda.

Se ejecuta en el contenedor batch, que ve la carpeta de entrada, el crudo
y PostgreSQL:

    docker compose exec batch /app/.venv/bin/python -m scripts.verify

Revisa todo el flujo (RFC, sección 7 f): el chart, YouTube, las letras,
los comentarios, el agregado semanal y las vistas de las preguntas.

  1. Cada CSV de la carpeta de entrada está registrado en etl_loaded_file.
  2. Cada semana cargada tiene en fact_chart_week tantas filas como dice
     su archivo, con rank del 1 al 200 sin repetir (puede faltar alguno
     que Spotify retiró; silver lo anota en etl_loaded_file.detail);
     no hay semanas en fact_chart_week sin un archivo vigente.
  3. La copia de cada archivo vigente existe en la zona cruda y su sha256
     coincide.
  4. Cada canción aparece en al menos una semana y su first_seen_week es
     la primera semana en que aparece.
  5. Cada canción tiene artistas en song_artist, con orden 1, 2, 3… sin
     huecos, y el de orden 1 es su main_artist_key.
     No hay artistas sin canciones.
  6. Cada URI de alta de dim_song está en song_uri apuntando a su canción,
     y no queda ninguna canción partida por un cambio de URI.
  7. YouTube: ningún día pasa del tope de 9,000 unidades de cuota; ningún
     mensaje del crudo de comentarios trae campos del autor; ningún
     archivo del crudo tiene más de 30 días. Muestra la cobertura de
     videos del top 50 vigente.
  8. Letras: cada canción con letra tiene su respuesta de LRCLIB en bronze; la
     cobertura llega a la meta del RFC (85 %) cuando ya no hay pendientes.
  9. Comentarios (zona de aterrizaje → bronze → silver): cada línea del
     crudo, hasta el punto de control de bronze, está en
     bronze.youtube_comment; cada comentario válido de bronze, hasta el
     punto de control de silver y de un video que pertenece a una canción,
     está en fact_comment; las líneas mal formadas están en
     control.rejected_row; fact_comment no tiene filas de más de 30 días.
 10. Agregado semanal: ninguna pareja canción–semana está pendiente de
     recalcular y, mientras sus comentarios sigan en la base, su
     n_comments coincide con fact_comment.
 11. Las vistas v_p1 a v_p7 y v_business_check existen y se pueden
     consultar.
 12. Capas del almacén: cada tabla y vista está en su esquema (bronze,
     silver, gold o control; ver docs/data_warehouse.md) y no queda nada
     en public.
 13. La última corrida del orquestador no tiene pasos con error ni pruebas
     de datos que bloquean fallidas (control.etl_run).

Termina con OK o con la lista de diferencias (y código de salida 1).
"""

import hashlib
import json
import sys
import time
from datetime import date, timedelta

import psycopg

from common.jobs import LANDING_DIR, RAW_DIR, pg_params, setup_logging
from transform.song_identity import PAIRS_SQL
from warehouse.landing import new_lines
from warehouse.registry import get_checkpoint
from warehouse.silver.fact_comment import InvalidLine, load_video_songs, parse_comment

# Parejas canción–semana con comentarios nuevos que gold todavía no refleja.
STALE_SQL = """
    SELECT to_char(d.chart_week_end, 'YYYYMMDD')::integer AS week_key, f.song_key
    FROM fact_comment f
    JOIN dim_date d ON d.date_key = f.date_key
    LEFT JOIN song_week_reaction r
           ON r.week_key = to_char(d.chart_week_end, 'YYYYMMDD')::integer
          AND r.song_key = f.song_key
    WHERE NOT f.discarded
    GROUP BY 1, 2, r.last_ingested_at
    HAVING r.last_ingested_at IS NULL OR max(f.ingested_at) > r.last_ingested_at
"""

JOB = "verify"
CHARTS_LANDING = LANDING_DIR / "charts"


def check_landing(conn) -> list[str]:
    known = {r[0]: r[1] for r in conn.execute("SELECT file_sha256, status FROM etl_loaded_file")}
    diffs = []
    files = sorted(CHARTS_LANDING.glob("*.csv")) if CHARTS_LANDING.is_dir() else []
    for path in files:
        sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        if sha256 not in known:
            diffs.append(f"{path.name}: todavía no se carga (espera la siguiente corrida del orquestador)")
    return diffs


def check_weeks(conn) -> list[str]:
    rows = conn.execute(
        """
        SELECT COALESCE(l.chart_week_end, d.date) AS week, l.file_name, l.row_count,
               count(f.song_key) AS facts, min(f.rank), max(f.rank), count(DISTINCT f.rank)
        FROM (SELECT * FROM etl_loaded_file WHERE status = 'loaded') l
        FULL JOIN (fact_chart_week f JOIN dim_date d ON d.date_key = f.week_key)
               ON d.date = l.chart_week_end
        GROUP BY 1, 2, 3
        ORDER BY 1
        """
    ).fetchall()
    diffs = []
    for week, file_name, row_count, facts, min_rank, max_rank, distinct_ranks in rows:
        if file_name is None:
            diffs.append(f"semana {week}: {facts} filas en fact_chart_week sin archivo vigente")
        elif facts != row_count:
            diffs.append(f"semana {week}: el archivo {file_name} tiene {row_count} filas "
                         f"y fact_chart_week {facts}")
        elif distinct_ranks != facts or min_rank < 1 or max_rank > 200:
            diffs.append(f"semana {week}: rank de {min_rank} a {max_rank} con "
                         f"{distinct_ranks} valores distintos en {facts} filas")
    return diffs


def check_raw(conn) -> list[str]:
    diffs = []
    for file_name, sha256, raw_path in conn.execute(
            "SELECT file_name, file_sha256, raw_path FROM etl_loaded_file "
            "WHERE status IN ('loaded', 'replaced') ORDER BY chart_week_end"):
        path = RAW_DIR / raw_path
        if not path.exists():
            diffs.append(f"{file_name}: falta la copia cruda {raw_path}")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
            diffs.append(f"{file_name}: la copia cruda {raw_path} no tiene el mismo sha256")
    return diffs


def check_songs(conn) -> list[str]:
    diffs = []
    for uri, first_seen, first_fact in conn.execute(
            """
            SELECT s.spotify_uri, s.first_seen_week, min(f.week_key)
            FROM dim_song s LEFT JOIN fact_chart_week f ON f.song_key = s.song_key
            GROUP BY s.song_key
            HAVING min(f.week_key) IS DISTINCT FROM s.first_seen_week
            ORDER BY s.spotify_uri
            """):
        if first_fact is None:
            diffs.append(f"{uri}: está en dim_song pero en ninguna semana del chart")
        else:
            diffs.append(f"{uri}: first_seen_week={first_seen}, pero aparece desde {first_fact}")
    return diffs


def check_bridge(conn) -> list[str]:
    diffs = []
    for uri, n_artists, max_order, main_in_bridge in conn.execute(
            """
            SELECT s.spotify_uri, count(sa.artist_key), max(sa.artist_order),
                   bool_or(sa.artist_order = 1 AND sa.artist_key = s.main_artist_key)
            FROM dim_song s LEFT JOIN song_artist sa ON sa.song_key = s.song_key
            GROUP BY s.song_key
            HAVING count(sa.artist_key) = 0
                OR max(sa.artist_order) <> count(sa.artist_key)
                OR NOT bool_or(sa.artist_order = 1 AND sa.artist_key = s.main_artist_key)
            ORDER BY s.spotify_uri
            """):
        diffs.append(f"{uri}: {n_artists} artistas en song_artist, orden máximo {max_order}, "
                     f"artista principal en orden 1: {'sí' if main_in_bridge else 'no'}")
    for (name,) in conn.execute(
            "SELECT a.artist_name FROM dim_artist a "
            "WHERE NOT EXISTS (SELECT 1 FROM song_artist sa WHERE sa.artist_key = a.artist_key) "
            "ORDER BY a.artist_name"):
        diffs.append(f"artista sin canciones: {name}")
    return diffs


def check_uris(conn) -> list[str]:
    diffs = []
    for uri, mapped in conn.execute(
            """
            SELECT s.spotify_uri, u.song_key
            FROM dim_song s LEFT JOIN song_uri u ON u.spotify_uri = s.spotify_uri
            WHERE u.song_key IS DISTINCT FROM s.song_key OR u.link_reason <> 'original'
            ORDER BY 1
            """):
        diffs.append(f"{uri}: es la URI de alta de su canción pero song_uri la asigna a {mapped}")
    # Canciones que siguen partidas: la fila dice venir de un lugar que la
    # semana anterior ocupaba la misma canción con otra song_key.
    for from_key, into_key in conn.execute(PAIRS_SQL):
        diffs.append(f"song_key {from_key} y {into_key} son la misma canción con otra URI "
                     "y siguen separadas")
    return diffs


AUTHOR_FIELDS = {"authorDisplayName", "authorChannelId", "authorChannelUrl", "authorProfileImageUrl"}
COMMENT_FIELDS = {"comment_id", "video_id", "text_original", "like_count", "reply_count",
                  "published_at", "updated_at", "fetched_at", "source"}


def check_youtube(conn, log) -> list[str]:
    """Cuota, cobertura de videos y crudo de comentarios (privacidad y retención)."""
    diffs = []
    for day, units, calls in conn.execute(
            "SELECT quota_date, sum(units), sum(calls) FROM etl_quota_usage "
            "GROUP BY 1 ORDER BY 1 DESC LIMIT 7"):
        log.info("cuota %s (hora del Pacífico): %d unidades en %d llamadas", day, units, calls)
        if units > 9_000:
            diffs.append(f"la cuota del {day} pasó del tope de 9,000: {units}")

    top, with_video, review = conn.execute(
        """
        SELECT count(*), count(s.youtube_video_id), count(*) FILTER (WHERE s.video_match = 'review')
        FROM fact_chart_week f JOIN dim_song s USING (song_key)
        WHERE f.week_key = (SELECT max(week_key) FROM fact_chart_week) AND f.rank <= 50
        """).fetchone()
    log.info("top 50 vigente: %d de %d con video (%d marcados para revisión)", with_video, top, review)

    files = sorted((RAW_DIR / "comments").glob("*.log")) if (RAW_DIR / "comments").is_dir() else []
    lines = invalid = 0
    ids = set()
    oldest_allowed = (date.today() - timedelta(days=30)).isoformat()
    for path in files:
        if path.stem < oldest_allowed:   # el nombre es AAAA-MM-DD: el día de llegada
            diffs.append(f"crudo de comentarios {path.name} con más de 30 días sin borrar")
        with path.open(encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                lines += 1
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    invalid += 1
                    continue
                extra = set(msg) - COMMENT_FIELDS
                if extra & AUTHOR_FIELDS or any(k.lower().startswith("author") for k in msg):
                    diffs.append(f"{path.name}: un mensaje trae campos del autor ({sorted(extra)})")
                    break
                ids.add(msg.get("comment_id"))
    log.info("crudo de comentarios: %d archivos, %d líneas, %d comentarios únicos, %d líneas no JSON",
             len(files), lines, len(ids), invalid)
    return diffs


LYRICS_GOAL = 0.85


def check_lyrics(conn, log) -> list[str]:
    """Letras: versión en el crudo y cobertura contra la meta del RFC."""
    diffs = []
    songs, found, pending, analyzed, english = conn.execute(
        """
        SELECT count(*), count(*) FILTER (WHERE lyrics_status = 'found'),
               count(*) FILTER (WHERE lyrics_status IS NULL),
               count(*) FILTER (WHERE model_version IS NOT NULL),
               count(*) FILTER (WHERE lyrics_language = 'en')
        FROM dim_song
        """).fetchone()
    log.info("letras: %d de %d canciones con letra (%.1f %%), %d analizadas, %d en inglés, "
             "%d sin buscar", found, songs, 100 * found / songs if songs else 0, analyzed,
             english, pending)
    if songs and pending == 0 and found / songs < LYRICS_GOAL:
        diffs.append(f"cobertura de letras {found / songs:.1%}, debajo de la meta de 85 %")
    missing = conn.execute(
        "SELECT count(*) FROM dim_song s WHERE s.lyrics_status = 'found' AND (s.lrclib_id IS NULL "
        "OR NOT EXISTS (SELECT 1 FROM bronze.lyrics_response b WHERE b.spotify_uri = s.spotify_uri))"
    ).fetchone()[0]
    if missing:
        diffs.append(f"{missing} canciones con letra sin su respuesta de LRCLIB en bronze")
    return diffs


def check_comments(conn, log) -> list[str]:
    """Conciliación de comentarios: zona de aterrizaje → bronze → silver."""
    diffs = []
    # 1. Cada línea del crudo, hasta el punto de control de bronze, está en bronze.
    offsets = get_checkpoint(conn, "bronze.youtube_comment", {})
    in_bronze = dict(conn.execute(
        "SELECT landing_file, count(*) FROM bronze.youtube_comment GROUP BY 1").fetchall())
    landing_lines, pending_lines = 0, 0
    folder = RAW_DIR / "comments"
    for path in sorted(folder.glob("*.log")) if folder.is_dir() else []:
        upto = offsets.get(path.name, 0)
        lines = [end for text, end in new_lines(path, 0) if text.strip()]
        loaded = sum(1 for end in lines if end <= upto)
        landing_lines += loaded
        pending_lines += len(lines) - loaded
        if in_bronze.get(path.name, 0) != loaded:
            diffs.append(f"{path.name}: {loaded} líneas hasta el punto de control y "
                         f"{in_bronze.get(path.name, 0)} en bronze.youtube_comment")

    # 2. Cada comentario válido de bronze, hasta el punto de control de silver, está en silver.
    last_id = int(get_checkpoint(conn, "silver.fact_comment", {"last_id": 0})["last_id"])
    video_song, excluded = load_video_songs(conn)
    expected, reasons, not_processed = set(), {}, 0
    with conn.cursor(name="verify_bronze_comments") as cur:
        cur.itersize = 20_000
        cur.execute("SELECT id, raw_line FROM bronze.youtube_comment ORDER BY id")
        for bronze_id, line in cur:
            if bronze_id > last_id:
                not_processed += 1
                continue
            try:
                c = parse_comment(line)
            except InvalidLine as e:
                reasons[e.reason] = reasons.get(e.reason, 0) + 1
                continue
            if c["video_id"] not in video_song:
                reasons["video_sin_cancion"] = reasons.get("video_sin_cancion", 0) + 1
            elif c["video_id"] in excluded:
                reasons["cancion_en_ingles"] = reasons.get("cancion_en_ingles", 0) + 1
            else:
                expected.add(c["comment_id"])
    present = {r[0] for r in conn.execute(
        "SELECT comment_id FROM fact_comment WHERE comment_id = ANY(%s)", (list(expected),))}
    rejected = conn.execute("SELECT count(*) FROM control.rejected_row "
                            "WHERE step = 'silver.fact_comment'").fetchone()[0]
    malformed = sum(reasons.get(r, 0) for r in ("json_invalido", "campos_invalidos", "vacio"))
    total, old = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE ingested_at < now() - interval '30 days') "
        "FROM fact_comment").fetchone()
    log.info("comentarios: %d líneas del crudo en bronze (%d por cargar); %d comentarios únicos "
             "válidos en bronze ya procesado, %d en fact_comment (total %d), %d líneas de bronze "
             "por procesar; descartes por motivo %s; %d filas en control.rejected_row",
             landing_lines, pending_lines, len(expected), len(present), total, not_processed,
             reasons or "{}", rejected)
    if expected - present:
        diffs.append(f"{len(expected - present)} comentarios válidos de bronze no están en "
                     f"fact_comment (ej. {sorted(expected - present)[:3]})")
    if malformed != rejected:
        diffs.append(f"{malformed} líneas mal formadas en bronze y {rejected} en "
                     "control.rejected_row")
    if old:
        diffs.append(f"{old} filas de fact_comment con más de 30 días de ingeridas")
    return diffs


def check_reaction(conn, log) -> list[str]:
    """song_week_reaction al día y consistente con fact_comment."""
    diffs = []
    stale = conn.execute(STALE_SQL).fetchall()
    if stale:
        diffs.append(f"{len(stale)} parejas canción–semana pendientes de recalcular "
                     "(¿corrió el orquestador completo?)")
    mismatched = conn.execute(
        """
        SELECT count(*) FROM song_week_reaction r
        JOIN LATERAL (
            SELECT count(*) AS n FROM fact_comment f
            JOIN dim_date d ON d.date_key = f.date_key
            WHERE f.song_key = r.song_key AND NOT f.discarded
              AND to_char(d.chart_week_end, 'YYYYMMDD')::integer = r.week_key
        ) c ON true
        WHERE r.last_ingested_at > now() - interval '28 days' AND c.n <> r.n_comments
        """).fetchone()[0]
    pairs, comments = conn.execute(
        "SELECT count(*), COALESCE(sum(n_comments), 0) FROM song_week_reaction").fetchone()
    log.info("reacción semanal: %d parejas canción–semana con %d comentarios", pairs, comments)
    if mismatched:
        diffs.append(f"{mismatched} parejas con n_comments distinto al de fact_comment")
    return diffs


def check_views(conn, log) -> list[str]:
    diffs = []
    counts = []
    for view in [f"v_p{i}" for i in range(1, 8)] + ["v_business_check"]:
        try:
            with conn.transaction():
                counts.append(f"{view}={conn.execute(f'SELECT count(*) FROM {view}').fetchone()[0]}")
        except psycopg.Error as e:
            diffs.append(f"{view} no se puede consultar: {e}")
    log.info("vistas: %s", " ".join(counts))
    return diffs


# Capa de cada tabla y vista (docs/data_warehouse.md). El bronce es la zona
# cruda, fuera de la base; check_raw (3) y check_comments (9) la concilian.
LAYERS = {
    "bronze": ["chart_record", "youtube_comment", "lyrics_response", "youtube_search",
               "youtube_stats"],
    "control": ["etl_loaded_file", "etl_quota_usage", "video_watermark", "sentiment_label",
                "video_check", "etl_run", "etl_checkpoint", "rejected_row"],
    "silver": ["dim_date", "dim_artist", "dim_song", "song_uri", "song_artist",
               "fact_chart_week", "fact_comment", "fact_video_daily"],
    "gold": ["song_week_reaction", "model_run", "model_prediction", "v_chart_week", "v_label",
             "v_song", "v_video_week", "v_model_dataset", "v_song_longevity", "v_business_check"]
            + [f"v_p{i}" for i in range(1, 8)],
}


def check_layers(conn, log) -> list[str]:
    """Cada objeto está en la capa que le toca y no queda nada suelto en public."""
    found = {name: schema for schema, name in conn.execute(
        "SELECT table_schema, table_name FROM information_schema.tables "
        "WHERE table_schema IN ('public', 'bronze', 'silver', 'gold', 'control')")}
    diffs = []
    for schema, names in LAYERS.items():
        for name in names:
            if found.get(name) != schema:
                diffs.append(f"{name} debería estar en {schema} y está en {found.get(name, '(no existe)')}")
    extra = sorted(n for n, s in found.items() if s == "public")
    if extra:
        diffs.append(f"objetos sueltos en public: {extra}")
    log.info("capas: %s", " ".join(f"{s}={sum(1 for v in found.values() if v == s)}"
                                    for s in ("bronze", "silver", "gold", "control")))
    return diffs


def check_last_run(conn, log) -> list[str]:
    """La última corrida completa del orquestador: sin pasos con error ni pruebas que bloquean fallidas."""
    row = conn.execute(
        "SELECT run_id, min(started_at) FROM control.etl_run "
        "WHERE layer IN ('bronze', 'silver', 'gold', 'pruebas') "
        "GROUP BY run_id ORDER BY run_id DESC LIMIT 1").fetchone()
    if row is None:
        return ["el orquestador todavía no corre (control.etl_run vacío)"]
    run_id, started = row
    rows = conn.execute(
        "SELECT step, status, rows_read, rows_written, rows_rejected, detail ->> 'severidad' "
        "FROM control.etl_run WHERE run_id = %s ORDER BY started_at", (run_id,)).fetchall()
    log.info("corrida %d (%s): %d pasos; %s", run_id, started, len(rows),
             ", ".join(f"{st}={sum(1 for r in rows if r[1] == st)}"
                       for st in ("ok", "sin_cambios", "omitido", "error", "fallo")))
    diffs = [f"paso {step}: error" for step, status, *_ in rows if status == "error"]
    diffs += [f"prueba {step}: falló y bloquea ({rejected} filas malas)"
              for step, status, _, _, rejected, severity in rows
              if status == "fallo" and severity == "bloquea"]
    return diffs


def main() -> None:
    log = setup_logging(JOB)
    started = time.monotonic()
    log.info("inicio")
    try:
        pg = pg_params()
    except KeyError as e:
        log.error("Falta la variable de entorno %s: ejecuta verify en el contenedor batch", e)
        sys.exit(1)

    try:
        with psycopg.connect(**pg, connect_timeout=10) as conn:
            summary = conn.execute(
                """
                SELECT (SELECT count(*) FROM etl_loaded_file WHERE status = 'loaded'),
                       (SELECT count(*) FROM etl_loaded_file WHERE status = 'replaced'),
                       (SELECT count(*) FROM etl_loaded_file WHERE status = 'rejected'),
                       (SELECT count(*) FROM fact_chart_week),
                       (SELECT count(*) FROM dim_song),
                       (SELECT count(*) FROM dim_artist),
                       (SELECT count(*) FROM song_artist),
                       (SELECT min(chart_week_end) FROM etl_loaded_file WHERE status = 'loaded'),
                       (SELECT max(chart_week_end) FROM etl_loaded_file WHERE status = 'loaded')
                """
            ).fetchone()
            checks = [
                ("1. Archivos de entrada registrados", check_landing(conn)),
                ("2. Filas por semana = filas del archivo", check_weeks(conn)),
                ("3. Copias en la zona cruda", check_raw(conn)),
                ("4. Canciones y first_seen_week", check_songs(conn)),
                ("5. Puente canción–artista", check_bridge(conn)),
                ("6. URI de Spotify por canción", check_uris(conn)),
                ("7. YouTube: cuota y crudo de comentarios sin datos del autor", check_youtube(conn, log)),
                ("8. Letras: crudo y cobertura", check_lyrics(conn, log)),
                ("9. Comentarios: crudo = fact_comment", check_comments(conn, log)),
                ("10. Reacción por canción y semana", check_reaction(conn, log)),
                ("11. Vistas de las preguntas", check_views(conn, log)),
                ("12. Capas del almacén (bronze, silver, gold, control)", check_layers(conn, log)),
                ("13. Última corrida del orquestador", check_last_run(conn, log)),
            ]
    except psycopg.OperationalError as e:
        log.error("No se pudo conectar a PostgreSQL: %s", e)
        sys.exit(1)

    loaded, replaced, rejected, facts, songs, artists, bridge, first_week, last_week = summary
    log.info("archivos: vigentes=%d reemplazados=%d rechazados=%d; semanas %s a %s",
             loaded, replaced, rejected, first_week, last_week)
    log.info("fact_chart_week=%d dim_song=%d dim_artist=%d song_artist=%d",
             facts, songs, artists, bridge)

    all_ok = True
    for title, diffs in checks:
        if diffs:
            all_ok = False
            log.info("%s: %d diferencias", title, len(diffs))
            for d in diffs:
                log.info("    %s", d)
        else:
            log.info("%s: coincide", title)

    log.info("fin; duracion=%.2fs resultado=%s", time.monotonic() - started,
             "OK" if all_ok else "HAY DIFERENCIAS")
    print("OK" if all_ok else "HAY DIFERENCIAS")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
