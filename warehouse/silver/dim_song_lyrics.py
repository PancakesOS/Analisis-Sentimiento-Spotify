"""silver.dim_song (letra): idioma, sentimiento y emoción de la letra de cada canción.

Es un paso de enriquecimiento de dim_song: solo escribe las columnas de la
letra (lyrics_language, lyrics_sentiment, lyrics_p_pos, lyrics_p_neu,
lyrics_p_neg, lyrics_emotion y model_version).

lyrics_fetcher eligió la versión de consenso de LRCLIB (lrclib_id) y dejó
la respuesta completa en bronze.lyrics_response. Para cada canción con
letra que todavía no tiene sentimiento con el modelo actual:

  1. Toma el texto de esa versión de la respuesta más reciente de bronze.
  2. Lo corta en estrofas (bloques separados por línea vacía; un bloque de
     más de 8 líneas se corta en pedazos de 4), porque el modelo trunca a
     128 tokens.
  3. Analiza cada estrofa y promedia ponderando por palabras: el coro que
     se repite pesa más, como pesa al escucharla. La emoción dominante no
     cuenta "others".
  4. Calcula el idioma contando palabras comunes de cada idioma; las
     letras en inglés quedan fuera de las preguntas de letras (v_song).

  * Punto de control: model_version de cada canción. Solo se procesan las
    que no tienen la versión actual del modelo, así que correrlo dos veces
    no repite nada, y si cambia el modelo se recalculan todas.
  * Si la versión elegida ya no está en bronze, la canción regresa a
    pendiente para que lyrics_fetcher la vuelva a buscar.
  * Una canción, una transacción.
"""

import re
from collections import Counter

from transform.match import lyrics_text
from transform.normalize import normalize_text
from warehouse.registry import Result

TARGET = "silver.dim_song (letra)"
NAME = "silver.dim_song_lyrics"
DEPENDS_ON = ["bronze.lyrics_response", "silver.dim_song"]
MAX_BLOCK_LINES = 8
CHUNK_LINES = 4

_BLANK_LINE = re.compile(r"\n\s*\n")
_WORD = re.compile(r"[a-zñ']+")
# Palabras muy comunes que casi no se comparten entre los dos idiomas. No
# incluye "baby" ni "oh", que aparecen igual en las letras en español.
_SPANISH = frozenset("de la que el en y los se mi te tu una por con para lo es yo pero como "
                     "si ya le las del al mas porque cuando esta todo nada quiero".split())
_ENGLISH = frozenset("the and you to my it is on your that of for i'm don't be we all so what "
                     "with this just like know".split())

PENDING_SQL = """
    SELECT song_key, spotify_uri, track_name, lrclib_id
    FROM dim_song
    WHERE lyrics_status = 'found' AND model_version IS DISTINCT FROM %s
    ORDER BY song_key
"""

# La versión elegida, de la respuesta más reciente de LRCLIB en bronze.
RECORD_SQL = """
    SELECT rec
    FROM bronze.lyrics_response r,
         jsonb_array_elements(r.payload -> 'queries') q,
         jsonb_array_elements(q -> 'results') rec
    WHERE r.spotify_uri = %s AND jsonb_typeof(rec) = 'object' AND (rec ->> 'id')::bigint = %s
    ORDER BY r.loaded_at DESC
    LIMIT 1
"""

SAVE_SQL = """
    UPDATE dim_song SET lyrics_language = %(language)s, lyrics_sentiment = %(sentiment)s,
           lyrics_p_pos = %(p_pos)s, lyrics_p_neu = %(p_neu)s, lyrics_p_neg = %(p_neg)s,
           lyrics_emotion = %(emotion)s, model_version = %(model_version)s, updated_at = now()
    WHERE song_key = %(song_key)s AND lrclib_id = %(lrclib_id)s
"""

RESET_SQL = """
    UPDATE dim_song SET lyrics_status = NULL, lrclib_id = NULL, model_version = NULL,
           updated_at = now()
    WHERE song_key = %s
"""


def split_stanzas(text: str) -> list[str]:
    """Estrofas de una letra: bloques separados por línea vacía, de 8 líneas o menos."""
    stanzas = []
    for block in _BLANK_LINE.split(text.replace("\r\n", "\n")):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) <= MAX_BLOCK_LINES:
            chunks = [lines] if lines else []
        else:
            chunks = [lines[i:i + CHUNK_LINES] for i in range(0, len(lines), CHUNK_LINES)]
        stanzas.extend("\n".join(chunk) for chunk in chunks)
    return stanzas


def word_count(text: str) -> int:
    return len(_WORD.findall(normalize_text(text)))


def guess_language(text: str) -> str:
    """"es" o "en" según las palabras comunes de cada idioma (empate: "es")."""
    words = _WORD.findall(normalize_text(text))
    spanish = sum(w in _SPANISH for w in words)
    english = sum(w in _ENGLISH for w in words)
    return "en" if english > spanish else "es"


def combine(stanzas: list[str], analyses: list) -> dict:
    """Junta el análisis de las estrofas en el de la canción (promedio ponderado por palabras)."""
    weights = [max(word_count(s), 1) for s in stanzas]
    total = sum(weights)
    p_pos = sum(w * a.p_pos for w, a in zip(weights, analyses)) / total
    p_neu = sum(w * a.p_neu for w, a in zip(weights, analyses)) / total
    p_neg = sum(w * a.p_neg for w, a in zip(weights, analyses)) / total
    probas = {"POS": p_pos, "NEU": p_neu, "NEG": p_neg}
    emotion_weight = Counter()
    for w, a in zip(weights, analyses):
        if a.emotion != "others":
            emotion_weight[a.emotion] += w
    emotion = (max(sorted(emotion_weight), key=emotion_weight.__getitem__)
               if emotion_weight else "others")
    return {"sentiment": max(probas, key=probas.__getitem__), "p_pos": round(p_pos, 4),
            "p_neu": round(p_neu, 4), "p_neg": round(p_neg, 4), "emotion": emotion}


def run(ctx) -> Result:
    from transform.sentiment import MODEL_VERSION
    result, stats = Result(), Counter()
    pending = ctx.conn.execute(PENDING_SQL, (MODEL_VERSION,)).fetchall()
    result.read = len(pending)
    if not pending:
        return result
    from transform.sentiment import SentimentModel
    model = SentimentModel()
    for song_key, uri, track_name, lrclib_id in pending:
        row = ctx.conn.execute(RECORD_SQL, (uri, lrclib_id)).fetchone()
        if row is None:
            with ctx.conn.transaction():
                ctx.conn.execute(RESET_SQL, (song_key,))
            stats["bronze_faltante"] += 1
            ctx.log.warning("«%s»: la versión %s no está en bronze; se vuelve a buscar",
                            track_name, lrclib_id)
            continue
        text = lyrics_text(row[0])
        stanzas = split_stanzas(text)
        if not stanzas:
            stats["sin_texto"] += 1
            result.rejected += 1
            continue
        analysis = combine(stanzas, model.analyze(stanzas))
        language = guess_language(text)
        with ctx.conn.transaction():
            ctx.conn.execute(SAVE_SQL, {**analysis, "language": language,
                                        "model_version": MODEL_VERSION,
                                        "song_key": song_key, "lrclib_id": lrclib_id})
        result.written += 1
        stats["estrofas"] += len(stanzas)
        stats[f"idioma_{language}"] += 1
    result.detail.update(dict(stats))
    result.detail["modelo"] = MODEL_VERSION
    return result
