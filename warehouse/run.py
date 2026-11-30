"""Orquestador del almacén: corre los pasos de bronze, silver y gold en orden, con pruebas.

    docker compose exec batch /app/.venv/bin/python -m warehouse.run           # una corrida
    docker compose exec batch /app/.venv/bin/python -m warehouse.run --plan    # solo muestra el orden

Corre cada 15 minutos con cron. En cada corrida:

  1. bronze: copia de la zona de aterrizaje lo nuevo (cada paso sabe hasta
     dónde llegó por su punto de control).
  2. silver: limpia, valida, deduplica y enriquece desde bronze.
  3. Pruebas de datos de bronze y silver (warehouse/data_tests/). Si una
     prueba que «bloquea» encuentra filas malas, gold NO se actualiza en
     esta corrida: el dashboard sigue mostrando la última versión buena, y
     la corrida queda con estado fallo.
  4. gold: la reacción semanal, las vistas de las preguntas y el modelo.
  5. Pruebas de datos de gold.

Qué hace cuando algo falla:

  * Un paso que falla hace ROLLBACK de su transacción (sus datos y su
    punto de control quedan como estaban), se registra con estado error y
    la corrida sigue con los pasos que no dependen de él. Los que sí
    dependen se registran como omitidos: no tiene caso calcularlos con
    datos incompletos. La siguiente corrida repite lo que faltó.
  * Si se pierde la conexión con PostgreSQL, la corrida se detiene y la
    siguiente vuelve a empezar.
  * Dos corridas no se enciman: un candado (flock) hace que la segunda se
    omita.

Cada paso deja un renglón en control.etl_run (hora de inicio y fin,
estado y filas leídas, escritas y rechazadas) y una línea en
logs/warehouse.log.
"""

import argparse
import re
import sys
import time

import psycopg

from common.jobs import pg_params, setup_logging, single_run
from warehouse import registry
from warehouse.registry import Result
from warehouse.steps import Context, Step, load_tests, plan

JOB = "warehouse"
VIEW_RE = re.compile(r"CREATE VIEW (\S+) AS", re.IGNORECASE)


def last_result(cur):
    """La última consulta de un script: (leídas, escritas, rechazadas)."""
    row = None
    while True:
        if cur.description:
            rows = cur.fetchall()
            if rows:
                row = rows[-1]
        if not cur.nextset():
            break
    return row


def run_sql_table(ctx: Context, step: Step) -> Result:
    with ctx.conn.transaction(), ctx.conn.cursor() as cur:
        cur.execute(step.sql)
        row = last_result(cur)
    read, written, rejected = (int(v) for v in row) if row else (0, 0, 0)
    return Result(read=read, written=written, rejected=rejected)


def run_sql_view(ctx: Context, step: Step) -> Result:
    """Crea o reemplaza la vista (o función). Si cambiaron sus columnas, la vuelve a crear."""
    name = step.target
    before = None
    if step.kind == "vista":
        before = ctx.conn.execute("SELECT pg_get_viewdef(to_regclass(%s))", (name,)).fetchone()[0]
    sql = VIEW_RE.sub(r"CREATE OR REPLACE VIEW \1 AS", step.sql, count=1)
    try:
        with ctx.conn.transaction():
            ctx.conn.execute(sql)
    except psycopg.errors.InvalidTableDefinition:
        # CREATE OR REPLACE no puede quitar ni cambiar columnas: se borra y se crea.
        # CASCADE borra las vistas que dependen de esta; se vuelven a crear después,
        # porque van más adelante en el orden.
        with ctx.conn.transaction():
            ctx.conn.execute(f"DROP VIEW IF EXISTS {name} CASCADE")
            ctx.conn.execute(step.sql)
    if step.kind != "vista":
        return Result(status="ok")
    after = ctx.conn.execute("SELECT pg_get_viewdef(to_regclass(%s))", (name,)).fetchone()[0]
    rows = ctx.conn.execute(f"SELECT count(*) FROM {name}").fetchone()[0]
    return Result(read=rows, detail={"filas_en_la_vista": rows},
                  status="ok" if before != after else "sin_cambios")


class Runner:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.failed_targets: set[str] = set()
        self.errors = 0

    def blocked_by(self, step: Step) -> list[str]:
        return [d for d in step.depends_on if d in self.failed_targets]

    def record(self, step: Step, started: float, status: str, result: Result) -> None:
        registry.finish(self.ctx.conn, self.ctx.run_id, step.name, status, result)
        self.ctx.log.info("paso=%s estado=%s leidas=%d escritas=%d rechazadas=%d duracion=%.1fs",
                          step.name, status, result.read, result.written, result.rejected,
                          time.monotonic() - started)

    def skip(self, step: Step, reason: str) -> None:
        registry.start(self.ctx.conn, self.ctx.run_id, step.name, step.layer)
        registry.finish(self.ctx.conn, self.ctx.run_id, step.name, "omitido",
                        Result(detail={"motivo": reason}))
        self.failed_targets.add(step.target)
        self.ctx.log.warning("paso=%s estado=omitido motivo=%s", step.name, reason)

    def run_step(self, step: Step) -> None:
        blocked = self.blocked_by(step)
        if blocked:
            self.skip(step, f"falló antes un paso que escribe {', '.join(blocked)}")
            return
        registry.start(self.ctx.conn, self.ctx.run_id, step.name, step.layer)
        started = time.monotonic()
        try:
            if step.kind == "python":
                result = step.module.run(self.ctx)
            elif step.kind == "tabla":
                result = run_sql_table(self.ctx, step)
            else:
                result = run_sql_view(self.ctx, step)
        except psycopg.OperationalError:
            raise
        except Exception as e:
            self.errors += 1
            self.failed_targets.add(step.target)
            self.ctx.log.exception("paso=%s falló (ROLLBACK de su transacción)", step.name)
            self.record(step, started, "error", Result(detail={"error": str(e)[:500]}))
            return
        self.record(step, started, result.final_status(), result)

    def run_group(self, group: list[Step]) -> None:
        """Los pasos del chart: por cada archivo pendiente, todos juntos en una transacción."""
        from warehouse.silver import chart_file
        blocked = sorted({d for s in group for d in self.blocked_by(s)})
        if blocked:
            for s in group:
                self.skip(s, f"falló antes un paso que escribe {', '.join(blocked)}")
            return
        started = time.monotonic()
        results = {s.name: Result() for s in group}
        for s in group:
            registry.start(self.ctx.conn, self.ctx.run_id, s.name, s.layer)
        failed = None
        for unit in chart_file.pending(self.ctx.conn):
            try:
                chart_file.prepare(unit)
            except chart_file.InvalidFile as e:
                rejected = chart_file.reject(self.ctx.conn, unit, str(e))
                last = results[group[-1].name]
                last.rejected += rejected
                last.detail.setdefault("archivos_rechazados", {})[unit.file_name] = str(e)[:300]
                self.ctx.log.error("%s rechazado: %s. No se carga nada de él; queda registrado "
                                   "en control.etl_loaded_file", unit.file_name, e)
                continue
            try:
                with self.ctx.conn.transaction(), self.ctx.conn.cursor() as cur:
                    for s in group:
                        if s.target == "silver.fact_chart_week":
                            s.module.apply(cur, unit, results[s.name], self.ctx.log)
                        else:
                            s.module.apply(cur, unit, results[s.name])
                    chart_file.finish(cur, unit)
                self.ctx.log.info("%s cargado en silver; semana=%s filas=%d", unit.file_name,
                                  unit.week_end, len(unit.rows))
            except psycopg.OperationalError:
                raise
            except Exception as e:
                self.errors += 1
                failed = str(e)[:500]
                self.ctx.log.exception("%s no se cargó (ROLLBACK); se reintenta en la siguiente "
                                       "corrida", unit.file_name)
        for s in group:
            if failed:
                results[s.name].detail["error"] = failed
                self.failed_targets.add(s.target)
            self.record(s, started, "error" if failed else results[s.name].final_status(),
                        results[s.name])

    def run_layer(self, nodes: list[list[Step]]) -> None:
        for node in nodes:
            if node[0].unit:
                self.run_group(node)
            else:
                self.run_step(node[0])

    def run_tests(self, layers: tuple[str, ...]) -> bool:
        """Corre las pruebas de esas capas. Regresa True si falló alguna que bloquea."""
        blocking_failed = False
        for test in [t for t in load_tests() if t.layer in layers]:
            step = f"prueba.{test.name}"
            registry.start(self.ctx.conn, self.ctx.run_id, step, "pruebas")
            started = time.monotonic()
            try:
                bad = self.ctx.conn.execute(f"SELECT count(*) FROM ({test.sql}) t").fetchone()[0]
                sample = []
                if bad:
                    cur = self.ctx.conn.execute(f"SELECT * FROM ({test.sql}) t LIMIT 5")
                    cols = [c.name for c in cur.description]
                    sample = [dict(zip(cols, (str(v) for v in row))) for row in cur.fetchall()]
            except psycopg.OperationalError:
                raise
            except Exception as e:
                bad, sample = -1, [{"error": str(e)[:300]}]
            detail = {"severidad": test.severity, "tabla": test.tables, "busca": test.looks_for}
            if bad:
                detail.update(muestra=sample, si_falla=test.on_fail)
            status = "ok" if bad == 0 else "fallo"
            registry.finish(self.ctx.conn, self.ctx.run_id, step, status,
                            Result(read=0, rejected=max(bad, 0), detail=detail))
            if bad == 0:
                self.ctx.log.info("prueba=%s ok (%.1fs)", test.name, time.monotonic() - started)
            elif test.severity == "bloquea":
                blocking_failed = True
                self.ctx.log.error("prueba=%s FALLÓ (bloquea): %s filas malas. %s", test.name,
                                   bad if bad >= 0 else "error al correrla", test.on_fail)
            else:
                self.ctx.log.warning("prueba=%s avisa: %s filas. %s", test.name, bad, test.on_fail)
        return blocking_failed


def print_plan() -> None:
    order = plan()
    n = 1
    for layer, nodes in order.items():
        print(f"\n{layer}")
        for node in nodes:
            for s in node:
                together = "  (por archivo, en una transacción con su grupo)" if s.unit else ""
                print(f"  {n:>2}. {s.name:<34} → {s.target:<26} {s.file}{together}")
                if s.depends_on:
                    print(f"      depende de: {', '.join(s.depends_on)}")
                n += 1
    print("\npruebas de datos")
    for t in load_tests():
        print(f"  - {t.name:<28} capa={t.layer:<7} severidad={t.severity}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Orquestador del almacén (bronze → silver → gold)")
    parser.add_argument("--plan", action="store_true", help="solo muestra el orden de los pasos")
    args = parser.parse_args()
    if args.plan:
        print_plan()
        return

    log = setup_logging(JOB)
    with single_run(JOB) as acquired:
        if not acquired:
            log.warning("Otra corrida del orquestador sigue en curso; esta se omite")
            return
        started = time.monotonic()
        try:
            order = plan()
            with psycopg.connect(**pg_params(), connect_timeout=10, autocommit=True) as conn:
                ctx = Context(conn=conn, log=log, run_id=registry.new_run_id(conn))
                log.info("inicio; corrida=%d pasos=%d", ctx.run_id,
                         sum(len(n) for nodes in order.values() for n in nodes))
                runner = Runner(ctx)
                runner.run_layer(order["bronze"])
                runner.run_layer(order["silver"])
                blocked = runner.run_tests(("bronze", "silver"))
                if blocked:
                    for node in order["gold"]:
                        for s in node:
                            runner.skip(s, "una prueba de datos que bloquea falló en bronze o "
                                           "silver; gold se queda como en la última corrida buena")
                else:
                    runner.run_layer(order["gold"])
                gold_failed = runner.run_tests(("gold",))
                status = "fallo" if (blocked or gold_failed) else (
                    "con errores" if runner.errors else "ok")
                log.info("fin; corrida=%d duracion=%.1fs errores=%d resultado=%s", ctx.run_id,
                         time.monotonic() - started, runner.errors, status)
        except psycopg.OperationalError as e:
            log.error("No se pudo conectar a PostgreSQL; se reintenta en la siguiente corrida: %s", e)
            log.info("fin; duracion=%.1fs errores=1 resultado=error", time.monotonic() - started)
            sys.exit(1)
    sys.exit(0 if status == "ok" else 1)


if __name__ == "__main__":
    main()
