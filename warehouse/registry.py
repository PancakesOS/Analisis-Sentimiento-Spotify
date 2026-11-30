"""Registro de corridas (control.etl_run) y puntos de control (control.etl_checkpoint).

Cada paso de cada corrida deja un renglón en control.etl_run con su hora
de inicio y de fin, su estado y sus filas leídas, escritas y rechazadas.
El registro se escribe en su propia transacción (autocommit), separado
de la transacción del paso: si el paso falla y hace ROLLBACK, el renglón
queda igual, con estado error.

Los pasos incrementales guardan en control.etl_checkpoint hasta dónde
llegaron. El punto de control se escribe con el cursor del paso, dentro
de su misma transacción: o avanzan los datos y el punto juntos, o
ninguno.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

import psycopg
from psycopg.types.json import Jsonb


@dataclass
class Result:
    """Lo que un paso reporta al terminar."""
    read: int = 0
    written: int = 0
    rejected: int = 0
    detail: dict = field(default_factory=dict)
    status: str | None = None     # None: "ok" si escribió algo, "sin_cambios" si no

    def final_status(self) -> str:
        if self.status:
            return self.status
        return "ok" if (self.written or self.rejected) else "sin_cambios"


def new_run_id(conn: psycopg.Connection) -> int:
    return conn.execute("SELECT nextval('control.etl_run_id_seq')").fetchone()[0]


def start(conn: psycopg.Connection, run_id: int, step: str, layer: str) -> datetime:
    started = datetime.now(timezone.utc)
    conn.execute(
        """
        INSERT INTO control.etl_run (run_id, step, layer, started_at, status)
        VALUES (%s, %s, %s, %s, 'corriendo')
        ON CONFLICT (run_id, step) DO UPDATE SET started_at = EXCLUDED.started_at,
            status = 'corriendo', finished_at = NULL
        """, (run_id, step, layer, started))
    return started


def finish(conn: psycopg.Connection, run_id: int, step: str, status: str,
           result: Result | None = None) -> None:
    r = result or Result()
    conn.execute(
        """
        UPDATE control.etl_run
        SET finished_at = now(), status = %s, rows_read = %s, rows_written = %s,
            rows_rejected = %s, detail = %s
        WHERE run_id = %s AND step = %s
        """, (status, r.read, r.written, r.rejected, Jsonb(r.detail) if r.detail else None,
              run_id, step))


def record_job(pg: dict, step: str, layer: str, started_at: datetime, status: str,
               read: int = 0, written: int = 0, rejected: int = 0,
               detail: dict | None = None) -> None:
    """Para los trabajos de ingesta que no corren dentro del orquestador.

    Nunca lanza excepciones: si la base no responde, el trabajo ya dejó su
    línea de fin en el log y no debe fallar por el registro.
    """
    try:
        with psycopg.connect(**pg, connect_timeout=10, autocommit=True) as conn:
            run_id = new_run_id(conn)
            conn.execute(
                """
                INSERT INTO control.etl_run (run_id, step, layer, started_at, finished_at, status,
                                             rows_read, rows_written, rows_rejected, detail)
                VALUES (%s, %s, %s, %s, now(), %s, %s, %s, %s, %s)
                """, (run_id, step, layer, started_at, status, read, written, rejected,
                      Jsonb(detail) if detail else None))
    except Exception:
        pass


def get_checkpoint(conn, step: str, default):
    row = conn.execute("SELECT value FROM control.etl_checkpoint WHERE step = %s",
                       (step,)).fetchone()
    return default if row is None else row[0]


def set_checkpoint(cur, step: str, value) -> None:
    """Guarda el punto de control con el cursor del paso (misma transacción)."""
    cur.execute(
        """
        INSERT INTO control.etl_checkpoint (step, value, updated_at) VALUES (%s, %s, now())
        ON CONFLICT (step) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        WHERE control.etl_checkpoint.value IS DISTINCT FROM EXCLUDED.value
        """, (step, Jsonb(value)))


def reject(cur, step: str, source_ref: str, reason: str) -> None:
    """Anota una fila mal formada (solo la referencia y el motivo, nunca el contenido)."""
    cur.execute(
        """
        INSERT INTO control.rejected_row (step, source_ref, reason) VALUES (%s, %s, %s)
        ON CONFLICT (step, source_ref) DO NOTHING
        """, (step, source_ref, reason))


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
