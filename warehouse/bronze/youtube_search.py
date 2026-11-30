"""bronze.youtube_search: la respuesta de search.list de cada canción.

video_finder deja en data/raw/search/<id de la URI>.json la respuesta con
la que eligió el video oficial. Este paso la copia a bronze como jsonb,
sin cambiar nada (ver bronze/json_files.py).
"""

from warehouse.bronze.json_files import load_folder
from warehouse.landing import SEARCH_RAW
from warehouse.registry import Result

TARGET = "bronze.youtube_search"
DEPENDS_ON: list[str] = []


def run(ctx) -> Result:
    return load_folder(ctx, SEARCH_RAW, TARGET, TARGET)
