"""Zona de aterrizaje: dónde dejan sus archivos las fuentes y cómo se leen.

  data/landing/charts/          CSV del chart que se descargan a mano
  data/raw/charts/              copia de cada CSV, con parte de su sha256
  data/raw/lyrics/<uri>.json    respuestas de LRCLIB (lyrics_fetcher)
  data/raw/search/<uri>.json    respuestas de search.list (video_finder)
  data/raw/stats/<día>/<hora>   respuestas de videos.list (stats_snapshot)
  data/raw/comments/<día>.log   mensajes de Kafka, uno por línea (consumer)

Los pasos de warehouse/bronze/ copian estos archivos a las tablas de
bronze tal como están.
"""

from common.jobs import LANDING_DIR, RAW_DIR

CHARTS_LANDING = LANDING_DIR / "charts"
CHARTS_RAW = RAW_DIR / "charts"
LYRICS_RAW = RAW_DIR / "lyrics"
SEARCH_RAW = RAW_DIR / "search"
STATS_RAW = RAW_DIR / "stats"
COMMENTS_RAW = RAW_DIR / "comments"


def new_lines(path, offset: int) -> list[tuple[str, int]]:
    """Líneas completas desde el byte offset: lista de (texto, byte donde termina).

    Solo toma líneas que ya terminan en salto de línea: si el consumer va
    a medio escribir una, se queda para la siguiente corrida.
    """
    with path.open("rb") as f:
        f.seek(offset)
        chunk = f.read()
    end = chunk.rfind(b"\n") + 1
    lines, position = [], offset
    for raw in chunk[:end].split(b"\n")[:-1]:
        position += len(raw) + 1
        lines.append((raw.decode("utf-8", errors="replace"), position))
    return lines


def pg_text(text: str) -> str:
    """PostgreSQL no acepta el carácter nulo en un text."""
    return text.replace("\x00", "")


def pg_json(text: str) -> str:
    """Ni el carácter nulo escapado (\\u0000) en un jsonb."""
    return pg_text(text).replace("\\u0000", "")


def uri_from_file(path) -> str:
    """raw/lyrics/<id>.json → spotify:track:<id>."""
    return f"spotify:track:{path.stem}"
