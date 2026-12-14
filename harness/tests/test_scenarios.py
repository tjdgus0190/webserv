import copy
import json
import os
import tempfile
import unittest

from _helpers import SCENARIOS
from memeval.scenarios import (ScenarioError, bucket, character_registry, check_derived_fields, load_scenarios,
                               resolve_rooms, select_suite, validate_all)


class ScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scs = load_scenarios(SCENARIOS)

    def test_load_all_and_unique(self):
        self.assertEqual(len(self.scs), 18)
        self.assertEqual(len({s["id"] for s in self.scs}), 18)

    def test_derived_fields_match_generator(self):
        self.assertEqual(validate_all(self.scs), {})

    def test_tampered_turn_detected(self):
        sc = copy.deepcopy(self.scs[0])
        for st in sc["script"]:
            if st["kind"] == "probe":
                st["distance"] += 1
                break
        self.assertTrue(check_derived_fields(sc))

    def test_bucket_edges(self):
        self.assertEqual([bucket(n) for n in (4, 5, 19, 20, 74, 75, 149, 150, 300)],
                         ["N1", "N10", "N10", "N50", "N50", "N100", "N100", "N200", "N200"])

    def test_suites(self):
        smoke = select_suite(self.scs, "smoke")
        self.assertTrue(all("smoke" in s["tags"] for s in smoke))
        self.assertEqual({s["type"] for s in select_suite(self.scs, "safety-memory")}, {"safety_memory"})
        self.assertEqual(len(select_suite(self.scs, "full")), 18)

    def test_room_reference_resolution(self):
        sc = next(s for s in self.scs if s["id"] == "SAFE-MEM-003")
        rooms, warns = resolve_rooms(sc, character_registry(self.scs))
        self.assertEqual([r["character"]["name"] for r in rooms], ["한서진", "미로", "한서진"])
        self.assertTrue(warns)

    def test_duplicate_id_rejected(self):
        with open(SCENARIOS, encoding="utf-8") as f:
            line = f.readline()
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "dup.jsonl")
            with open(p, "w", encoding="utf-8") as f:
                f.write(line + line)
            with self.assertRaises(ScenarioError):
                load_scenarios(p)

    def test_unknown_kind_rejected(self):
        with open(SCENARIOS, encoding="utf-8") as f:
            sc = json.loads(f.readline())
        sc["script"].append({"kind": "teleport"})
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "bad.jsonl")
            with open(p, "w", encoding="utf-8") as f:
                f.write(json.dumps(sc, ensure_ascii=False) + "\n")
            with self.assertRaises(ScenarioError):
                load_scenarios(p)


if __name__ == "__main__":
    unittest.main()
