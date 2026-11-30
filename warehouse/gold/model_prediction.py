"""gold.model_prediction: probabilidad de subir de cada canción del top 50 más reciente.

Usa el modelo vigente (el que corresponde a los datos actuales, según
model_run.py) sobre las canciones de
la semana más reciente de gold.v_model_dataset. Solo actualiza una fila si
su probabilidad o el modelo cambiaron, así que correrlo dos veces deja la
tabla idéntica.
"""

from delivery.model.train import load_dataset, predict_latest
from warehouse.registry import Result

TARGET = "gold.model_prediction"
DEPENDS_ON = ["gold.model_run", "gold.v_model_dataset"]


def run(ctx) -> Result:
    run_id = ctx.shared.get("model_run_id")
    if run_id is None:
        return Result(status="sin_cambios", detail={"motivo": "todavía no hay modelo"})
    before = ctx.conn.execute(
        "SELECT count(*), max(predicted_at) FROM model_prediction").fetchone()
    df = load_dataset(ctx.conn)
    predicted = predict_latest(ctx.conn, df, run_id)
    after = ctx.conn.execute(
        "SELECT count(*), max(predicted_at) FROM model_prediction").fetchone()
    changed = before != after
    return Result(read=predicted, written=predicted if changed else 0,
                  detail={"run_id": run_id})
