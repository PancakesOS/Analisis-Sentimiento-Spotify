"""bronze.lyrics_response: la respuesta completa de LRCLIB de cada canción.

lyrics_fetcher deja en data/raw/lyrics/<id de la URI>.json todas las
versiones que regresó LRCLIB y las consultas que hizo. Este paso las copia
a bronze como jsonb, sin cambiar nada (ver bronze/json_files.py).
"""

from warehouse.bronze.json_files import load_folder
from warehouse.landing import LYRICS_RAW
from warehouse.registry import Result

TARGET = "bronze.lyrics_response"
DEPENDS_ON: list[str] = []


def run(ctx) -> Result:
    return load_folder(ctx, LYRICS_RAW, TARGET, TARGET)
