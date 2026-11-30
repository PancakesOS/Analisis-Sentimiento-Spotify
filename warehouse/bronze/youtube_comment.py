"""bronze.youtube_comment: cada línea del crudo de comentarios, como texto.

El consumer de Kafka escribe un archivo por día en data/raw/comments/
(AAAA-MM-DD.log), con un mensaje por línea. Este paso copia a bronze las
líneas nuevas, aunque no sean JSON válido: la validación es de silver.

  * Punto de control: en control.etl_checkpoint, el byte hasta el que se
    leyó cada archivo ({"2026-11-24.log": 39070346, …}). Solo toma
    líneas completas; si el consumer va a medio escribir una, se queda
    para la siguiente corrida.
  * Por bloques de BLOCK_LINES líneas; cada bloque es una transacción que
    inserta las líneas y avanza el punto de control. Si algo falla, el
    punto no se mueve, y la llave (archivo, byte) evita duplicados al
    repetir.
  * Los archivos que ya borró retention salen del punto de control.
"""

from warehouse.landing import COMMENTS_RAW, new_lines, pg_text
from warehouse.registry import Result, get_checkpoint, set_checkpoint

TARGET = "bronze.youtube_comment"
DEPENDS_ON: list[str] = []
BLOCK_LINES = 5_000


def run(ctx) -> Result:
    result = Result()
    offsets: dict = dict(get_checkpoint(ctx.conn, TARGET, {}))
    files = sorted(COMMENTS_RAW.glob("*.log")) if COMMENTS_RAW.is_dir() else []
    present = {p.name for p in files}
    removed = [name for name in offsets if name not in present]
    for name in removed:
        del offsets[name]
    if removed:
        with ctx.conn.transaction(), ctx.conn.cursor() as cur:
            set_checkpoint(cur, TARGET, offsets)

    for path in files:
        offset = offsets.get(path.name, 0)
        if path.stat().st_size <= offset:
            continue
        lines = new_lines(path, offset)
        for i in range(0, len(lines), BLOCK_LINES):
            block = lines[i:i + BLOCK_LINES]
            rows = [(path.name, end, pg_text(text)) for text, end in block if text.strip()]
            with ctx.conn.transaction(), ctx.conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO bronze.youtube_comment (landing_file, byte_end, raw_line)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (landing_file, byte_end) DO NOTHING
                    """, rows)
                written = cur.rowcount
                offsets[path.name] = block[-1][1]
                set_checkpoint(cur, TARGET, offsets)
            result.read += len(block)
            result.written += max(written, 0)
        result.detail[path.name] = offsets.get(path.name, offset)
    return result
