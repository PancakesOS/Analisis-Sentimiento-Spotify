"""Pruebas del orquestador del almacén: pasos, orden por dependencias y pruebas de datos.

No necesitan la base: revisan los archivos de warehouse/.
"""

import unittest

from warehouse import steps as wh
from warehouse.steps import LAYERS, _toposort, discover, parse_header, plan


class DiscoverTest(unittest.TestCase):
    def test_one_file_per_target(self):
        steps = discover()
        targets = [s.target for s in steps]
        self.assertEqual(len(targets), len(set(targets)), "dos pasos escriben el mismo destino")
        for s in steps:
            self.assertIn(s.layer, LAYERS)
            self.assertTrue(s.target.startswith(("bronze.", "silver.", "gold.")), s.target)
            self.assertEqual(s.target.split(".")[0], s.layer, f"{s.name} escribe en otra capa")

    def test_every_layer_has_steps(self):
        order = plan()
        for layer in LAYERS:
            self.assertTrue(order[layer], f"la capa {layer} no tiene pasos")


class OrderTest(unittest.TestCase):
    def test_dependencies_run_first(self):
        order = plan()
        position, n = {}, 0
        for layer in LAYERS:
            for node in order[layer]:
                for s in node:
                    position[s.name] = n
                    n += 1
        steps = {s.name: s for s in discover()}
        writers = {}
        for s in steps.values():
            writers.setdefault(s.target, []).append(s.name)
        for s in steps.values():
            for dep in s.depends_on:
                for w in writers.get(dep, []):
                    if w != s.name:
                        self.assertLess(position[w], position[s.name],
                                        f"{s.name} corre antes que {w}, del que depende")

    def test_chart_group_is_contiguous_and_ordered(self):
        silver = plan()["silver"]
        groups = [node for node in silver if node[0].unit == "chart_file"]
        self.assertEqual(len(groups), 1)
        names = [s.name for s in groups[0]]
        self.assertEqual(names[0], "silver.dim_artist")
        self.assertEqual(names[-1], "silver.fact_chart_week")
        self.assertLess(names.index("silver.dim_song"), names.index("silver.song_uri"))

    def test_cycle_is_an_error(self):
        with self.assertRaises(ValueError):
            _toposort({"a": {"b"}, "b": {"a"}})

    def test_ties_are_broken_by_name(self):
        self.assertEqual(_toposort({"c": set(), "a": set(), "b": {"a"}}), ["a", "c", "b"])


class DataTestsTest(unittest.TestCase):
    def test_at_least_five_with_reason(self):
        tests = wh.load_tests()
        self.assertGreaterEqual(len(tests), 5)
        for t in tests:
            self.assertIn(t.severity, ("bloquea", "avisa"))
            for text in (t.looks_for, t.on_fail, t.why):
                self.assertGreater(len(text), 20, f"{t.name}: falta explicar qué hace o por qué")
            self.assertTrue(t.sql.upper().startswith("SELECT"), t.name)

    def test_some_block_and_some_warn(self):
        severities = {t.severity for t in wh.load_tests()}
        self.assertEqual(severities, {"bloquea", "avisa"})

    def test_header(self):
        header = parse_header("-- destino: gold.v_p1\n-- depende_de: a, b\n-- tipo: vista\nSELECT 1")
        self.assertEqual(header, {"destino": "gold.v_p1", "depende_de": "a, b", "tipo": "vista"})


if __name__ == "__main__":
    unittest.main()
