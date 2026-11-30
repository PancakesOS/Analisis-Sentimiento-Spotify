"""silver.fact_comment: un comentario principal, validado, sin duplicados y con su sentimiento.

Lee las líneas nuevas de bronze.youtube_comment, por bloques de
CHUNK_LINES, y para cada una:

  1. La valida y la descarta con su motivo:
       json_invalido      la línea no es un objeto JSON;
       campos_invalidos   falta un campo, tiene otro tipo o la fecha no es
                          válida;
       vacio              el comentario no tiene texto;
       duplicado          el comment_id ya se procesó (Kafka entrega al
                          menos una vez y el poller puede repetir una
                          página);
       video_sin_cancion  el video ya no es el de ninguna canción (se
                          corrigió a mano);
       cancion_en_ingles  la canción tiene la letra en inglés: queda fuera
                          del análisis de comentarios, igual que de las
                          preguntas de letras.
     Las tres primeras son filas mal formadas: cuentan como rechazadas y
     quedan en control.rejected_row (solo el id de bronze y el motivo). Las
     otras tres son reglas del diseño: solo se cuentan.
  2. Calcula sentimiento y emoción con transform/sentiment.py.
  3. Inserta con ON CONFLICT (comment_id) DO NOTHING.

  * Punto de control: el último id de bronze.youtube_comment procesado
    (control.etl_checkpoint). Cada bloque es una transacción que inserta y
    avanza el punto de control: si falla, el bloque se repite completo.
  * Al final marca como descartados los comentarios cuyo video ya no es el
    de su canción o cuya canción tiene la letra en inglés (y quita la
    marca si deja de cumplirse). gold/song_week_reaction.sql recalcula las
    semanas afectadas.

El día del comentario (date_key) es su fecha de publicación en hora de
México. Nunca escribe el texto de un comentario en el log.
"""

import json
import time
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from warehouse.registry import Result, get_checkpoint, reject, set_checkpoint

TARGET = "silver.fact_comment"
DEPENDS_ON = ["bronze.youtube_comment", "silver.dim_song", "silver.dim_song (letra)",
              "silver.fact_chart_week"]
MEXICO = ZoneInfo("America/Mexico_City")
CHUNK_LINES = 2_000
MIN_DATE_KEY, MAX_DATE_KEY = 20050101, 20351231   # el rango de dim_date
MALFORMED = ("json_invalido", "campos_invalidos", "vacio")
EXCLUDED = ("duplicado", "video_sin_cancion", "cancion_en_ingles")

# Para cada video, la canción a la que pertenece. Si dos canciones comparten
# video, la que apareció en el chart más reciente (y luego la de mejor lugar).
VIDEO_SONG_SQL = """
    SELECT youtube_video_id, song_key, excluded FROM (
        SELECT s.youtube_video_id, s.song_key, max(f.week_key) AS last_week, min(f.rank) AS best,
               COALESCE(s.lyrics_language = 'en', false) AS excluded
        FROM dim_song s
        LEFT JOIN fact_chart_week f ON f.song_key = s.song_key
        WHERE s.youtube_video_id IS NOT NULL
        GROUP BY s.song_key
    ) AS x
    ORDER BY youtube_video_id, last_week DESC NULLS LAST, best, song_key
"""

INSERT_SQL = """
    INSERT INTO fact_comment (comment_id, song_key, video_id, date_key, published_at,
                              text_original, like_count, reply_count, p_pos, p_neu, p_neg,
                              sentiment, emotion, model_version)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (comment_id) DO NOTHING
"""

# Un comentario no cuenta si su video ya no es el de su canción o si la
# canción tiene la letra en inglés. Las dos condiciones nunca dan NULL.
DISCARD_RULE = ("(s.youtube_video_id IS DISTINCT FROM f.video_id"
                " OR s.lyrics_language IS NOT DISTINCT FROM 'en')")
DISCARD_SQL = f"""
    UPDATE fact_comment f SET discarded = {DISCARD_RULE}
    FROM dim_song s
    WHERE s.song_key = f.song_key AND f.discarded <> {DISCARD_RULE}
"""


class InvalidLine(Exception):
    """La línea no es un comentario con el formato del tópico."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def parse_comment(line: str) -> dict:
    """Valida una línea y regresa el comentario listo para insertar.

    Solo lee los campos de la lista blanca del producer; cualquier otro
    campo se ignora.
    """
    try:
        msg = json.loads(line)
    except json.JSONDecodeError:
        raise InvalidLine("json_invalido")
    if not isinstance(msg, dict):
        raise InvalidLine("json_invalido")
    comment_id, video_id = msg.get("comment_id"), msg.get("video_id")
    text, published = msg.get("text_original"), msg.get("published_at")
    if not (isinstance(comment_id, str) and comment_id and isinstance(video_id, str) and video_id
            and isinstance(text, str) and isinstance(published, str)):
        raise InvalidLine("campos_invalidos")
    like_count, reply_count = msg.get("like_count", 0), msg.get("reply_count", 0)
    if not (_is_count(like_count) and _is_count(reply_count)):
        raise InvalidLine("campos_invalidos")
    try:
        published_at = datetime.fromisoformat(published)
    except ValueError:
        raise InvalidLine("campos_invalidos")
    if published_at.tzinfo is None:
        raise InvalidLine("campos_invalidos")
    date_key = int(published_at.astimezone(MEXICO).strftime("%Y%m%d"))
    if not MIN_DATE_KEY <= date_key <= MAX_DATE_KEY:
        raise InvalidLine("campos_invalidos")
    text = text.replace("\x00", "").strip()   # PostgreSQL no acepta el carácter nulo
    if not text:
        raise InvalidLine("vacio")
    return {"comment_id": comment_id, "video_id": video_id, "text": text,
            "published_at": published_at, "date_key": date_key,
            "like_count": like_count, "reply_count": reply_count}


def load_video_songs(conn) -> tuple[dict, set]:
    """({video_id: song_key}, videos de canciones en inglés que no se analizan)."""
    video_song, excluded = {}, set()
    for video_id, song_key, is_excluded in conn.execute(VIDEO_SONG_SQL):
        if video_id not in video_song:
            video_song[video_id] = song_key
            if is_excluded:
                excluded.add(video_id)
    return video_song, excluded


def classify(lines, video_song: dict, excluded: set, seen: set, stats: Counter):
    """Separa las líneas en candidatos a insertar y rechazos [(id de bronze, motivo)]."""
    candidates, malformed = [], []
    for bronze_id, line in lines:
        try:
            comment = parse_comment(line)
        except InvalidLine as e:
            stats[e.reason] += 1
            malformed.append((bronze_id, e.reason))
            continue
        if comment["comment_id"] in seen:
            stats["duplicado"] += 1
            continue
        seen.add(comment["comment_id"])
        song_key = video_song.get(comment["video_id"])
        if song_key is None:
            stats["video_sin_cancion"] += 1
            continue
        if comment["video_id"] in excluded:
            stats["cancion_en_ingles"] += 1
            continue
        comment["song_key"] = song_key
        candidates.append(comment)
    return candidates, malformed


def run(ctx) -> Result:
    result, stats = Result(), Counter()
    last_id = int(get_checkpoint(ctx.conn, TARGET, {"last_id": 0})["last_id"])
    pending = ctx.conn.execute("SELECT count(*) FROM bronze.youtube_comment WHERE id > %s",
                               (last_id,)).fetchone()[0]
    model = model_version = None
    if pending:
        from transform.sentiment import MODEL_VERSION, SentimentModel
        model, model_version = SentimentModel(), MODEL_VERSION
        video_song, excluded = load_video_songs(ctx.conn)
        seen: set[str] = set()
        seconds = 0.0
        while True:
            lines = ctx.conn.execute(
                "SELECT id, raw_line FROM bronze.youtube_comment WHERE id > %s "
                "ORDER BY id LIMIT %s", (last_id, CHUNK_LINES)).fetchall()
            if not lines:
                break
            candidates, malformed = classify(lines, video_song, excluded, seen, stats)
            existing = {r[0] for r in ctx.conn.execute(
                "SELECT comment_id FROM fact_comment WHERE comment_id = ANY(%s)",
                ([c["comment_id"] for c in candidates],))} if candidates else set()
            stats["duplicado"] += len(existing)
            candidates = [c for c in candidates if c["comment_id"] not in existing]
            rows = []
            if candidates:
                started = time.monotonic()
                analyses = model.analyze([c["text"] for c in candidates])
                seconds += time.monotonic() - started
                rows = [(c["comment_id"], c["song_key"], c["video_id"], c["date_key"],
                         c["published_at"], c["text"], c["like_count"], c["reply_count"],
                         round(a.p_pos, 4), round(a.p_neu, 4), round(a.p_neg, 4), a.sentiment,
                         a.emotion, model_version) for c, a in zip(candidates, analyses)]
            last_id = lines[-1][0]
            with ctx.conn.transaction(), ctx.conn.cursor() as cur:
                if rows:
                    cur.executemany(INSERT_SQL, rows)
                    result.written += max(cur.rowcount, 0)
                for bronze_id, reason in malformed:
                    reject(cur, TARGET, f"bronze.youtube_comment:{bronze_id}", reason)
                set_checkpoint(cur, TARGET, {"last_id": last_id})
            result.read += len(lines)
            result.rejected += len(malformed)
        if seconds:
            result.detail["comentarios_por_segundo"] = round(result.written / seconds)

    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute(DISCARD_SQL)
        changed = max(cur.rowcount, 0)
    if changed:
        result.written += changed
        result.detail["cambios_de_descarte"] = changed
    result.detail.update({k: stats[k] for k in MALFORMED + EXCLUDED if stats[k]})
    if model_version:
        result.detail["modelo"] = model_version
    return result
