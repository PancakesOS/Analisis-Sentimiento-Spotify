"""Descubre los pasos de transformación y los ordena por sus dependencias.

Cada archivo de warehouse/bronze/, warehouse/silver/ y warehouse/gold/ es
un paso con una tabla (o vista) destino:

  * Un archivo .py declara TARGET (la tabla que escribe), DEPENDS_ON (las
    tablas que lee) y una función run(ctx) que regresa un Result. Los
    pasos del chart declaran además UNIT = "chart_file" y una función
    apply(cur, unit, result): el orquestador los corre juntos, por archivo,
    en una sola transacción (ver silver/chart_file.py).
  * Un archivo .sql empieza con un encabezado:
        -- destino: gold.v_p1
        -- depende_de: silver.fact_chart_week, gold.v_song
        -- tipo: vista | funcion | tabla
    Las vistas y funciones se crean (o reemplazan); las tablas son un
    script que termina con SELECT leidas, escritas, rechazadas.

El orden: primero toda la capa bronze, luego silver y luego gold. Dentro
de cada capa, un paso corre después de todos los pasos que escriben las
tablas de las que depende (orden topológico; los empates se rompen por
nombre, para que el orden sea siempre el mismo). Un ciclo es un error.

Las pruebas de datos (warehouse/data_tests/*.sql) llevan su propio
encabezado: prueba, capa, tabla, severidad (bloquea o avisa), busca,
si_falla y por_que.
"""

import importlib
from dataclasses import dataclass, field
from pathlib import Path

WAREHOUSE_DIR = Path(__file__).parent
LAYERS = ("bronze", "silver", "gold")
HELPERS = {"__init__", "chart_file", "json_files"}   # módulos que no son pasos


@dataclass
class Context:
    """Lo que recibe cada paso de Python."""
    conn: object
    log: object
    run_id: int
    shared: dict = field(default_factory=dict)


@dataclass
class Step:
    name: str
    layer: str
    target: str
    depends_on: list[str]
    path: Path
    kind: str                  # python, tabla, vista o funcion
    unit: str | None = None
    module: object = None
    sql: str | None = None

    @property
    def file(self) -> str:
        return str(self.path.relative_to(WAREHOUSE_DIR.parent))


@dataclass
class DataTest:
    name: str
    layer: str
    tables: str
    severity: str
    looks_for: str
    on_fail: str
    why: str
    sql: str
    path: Path


def parse_header(text: str) -> dict:
    """Las líneas «-- clave: valor» del principio del archivo."""
    header = {}
    for line in text.splitlines():
        if not line.startswith("-- ") or ":" not in line or line.startswith("-- ="):
            break
        key, _, value = line[3:].partition(":")
        if not key.replace("_", "").isalpha():
            break
        header[key.strip()] = value.strip()
    return header


def _deps(value: str) -> list[str]:
    return [d.strip() for d in value.split(",") if d.strip() and d.strip() != "(ninguna)"]


def discover() -> list[Step]:
    steps = []
    for layer in LAYERS:
        for path in sorted((WAREHOUSE_DIR / layer).iterdir()):
            if path.suffix == ".py" and path.stem not in HELPERS:
                module = importlib.import_module(f"warehouse.{layer}.{path.stem}")
                steps.append(Step(
                    name=getattr(module, "NAME", f"{layer}.{path.stem}"), layer=layer,
                    target=module.TARGET, depends_on=list(module.DEPENDS_ON), path=path,
                    kind="python", unit=getattr(module, "UNIT", None), module=module))
            elif path.suffix == ".sql":
                text = path.read_text(encoding="utf-8")
                header = parse_header(text)
                steps.append(Step(
                    name=f"{layer}.{path.stem}", layer=layer, target=header["destino"],
                    depends_on=_deps(header.get("depende_de", "")), path=path,
                    kind=header.get("tipo", "tabla"), sql=text))
    names = [s.name for s in steps]
    duplicated = {n for n in names if names.count(n) > 1}
    if duplicated:
        raise ValueError(f"pasos con el mismo nombre: {sorted(duplicated)}")
    return steps


def _toposort(nodes: dict[str, set[str]]) -> list[str]:
    """Kahn con empates por nombre. nodes: {nodo: nodos que deben ir antes}."""
    pending = {n: set(d) for n, d in nodes.items()}
    order = []
    while pending:
        ready = sorted(n for n, d in pending.items() if not d)
        if not ready:
            raise ValueError(f"dependencias en ciclo entre: {sorted(pending)}")
        for n in ready:
            order.append(n)
            del pending[n]
        for d in pending.values():
            d.difference_update(ready)
    return order


def plan(steps: list[Step] | None = None) -> dict[str, list[list[Step]]]:
    """Por capa, la lista de nodos en orden. Un nodo es un paso, o el grupo del chart."""
    steps = steps if steps is not None else discover()
    layer_index = {layer: i for i, layer in enumerate(LAYERS)}
    writers: dict[str, list[Step]] = {}
    for s in steps:
        writers.setdefault(s.target, []).append(s)
    for s in steps:
        for dep in s.depends_on:
            for w in writers.get(dep, []):
                if layer_index[w.layer] > layer_index[s.layer]:
                    raise ValueError(f"{s.name} depende de {dep}, que es de una capa posterior")

    result = {}
    for layer in LAYERS:
        members = [s for s in steps if s.layer == layer]
        node_of = {s.name: (f"grupo:{s.unit}" if s.unit else s.name) for s in members}
        groups: dict[str, list[Step]] = {}
        for s in members:
            groups.setdefault(node_of[s.name], []).append(s)

        def before(step: Step) -> set[str]:
            return {w.name for dep in step.depends_on for w in writers.get(dep, [])
                    if w.layer == layer and w.name != step.name}

        node_deps = {node: set() for node in groups}
        for node, group in groups.items():
            for s in group:
                node_deps[node] |= {node_of[b] for b in before(s)} - {node}
        ordered_nodes = []
        for node in _toposort(node_deps):
            group = groups[node]
            if len(group) > 1:
                inner = _toposort({s.name: {b for b in before(s) if node_of[b] == node}
                                   for s in group})
                by_name = {s.name: s for s in group}
                group = [by_name[n] for n in inner]
            ordered_nodes.append(group)
        result[layer] = ordered_nodes
    return result


def load_tests() -> list[DataTest]:
    tests = []
    for path in sorted((WAREHOUSE_DIR / "data_tests").glob("*.sql")):
        text = path.read_text(encoding="utf-8")
        h = parse_header(text)
        body = "\n".join(line for line in text.splitlines() if not line.startswith("--"))
        tests.append(DataTest(
            name=h["prueba"], layer=h["capa"], tables=h["tabla"], severity=h["severidad"],
            looks_for=h["busca"], on_fail=h["si_falla"], why=h["por_que"],
            sql=body.strip().rstrip(";"), path=path))
        if tests[-1].severity not in ("bloquea", "avisa"):
            raise ValueError(f"{path.name}: severidad debe ser bloquea o avisa")
    return tests
