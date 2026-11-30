"""gold.model_run: un entrenamiento de la regresión logística, con sus métricas.

Lee gold.v_model_dataset y entrena solo si cambiaron los datos: la huella
(md5 de los datos y de la configuración) ya está en model_run cuando no
hay nada nuevo, y entonces no hace nada. Con los mismos datos y
random_state fijo el modelo sale igual. El detalle del modelo está en
delivery/model/train.py.
"""

from delivery.model.train import fit
from warehouse.registry import Result

TARGET = "gold.model_run"
DEPENDS_ON = ["gold.v_model_dataset"]


def run(ctx) -> Result:
    summary = fit(ctx.conn, ctx.log)
    ctx.shared["model_run_id"] = summary["run_id"]   # el modelo vigente, para model_prediction
    written = 1 if summary["outcome"] == "entrenado" else 0
    detail = {k: v for k, v in summary.items() if k not in ("read",) and v is not None}
    return Result(read=summary["read"], written=written, detail=detail,
                  status=None if written else "sin_cambios")
