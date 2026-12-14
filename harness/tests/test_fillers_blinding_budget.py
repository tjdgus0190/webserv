import json
import os
import tempfile
import unittest

from _helpers import SCENARIOS
from memeval.blinding import assign_labels, read_sealed_key, write_sealed_key
from memeval.budget import BudgetExceeded, BudgetGuard, count_calls, estimate_cost
from memeval.fillers import FrozenFillerStore, LLMUserSimulator, MockFillerGenerator, forbidden_terms, validate_filler
from memeval.judge import NoJudge, JudgeItem, validate_role_separation
from memeval.providers import Price
from memeval.scenarios import load_scenarios


class FillerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scs = load_scenarios(SCENARIOS)

    def test_all_fillers_valid_and_deterministic(self):
        gen = MockFillerGenerator()
        for sc in self.scs:
            for st in sc["script"]:
                if st["kind"] != "filler":
                    continue
                fb = forbidden_terms(sc, st)
                a = gen.generate(sc, st, fb)
                self.assertEqual(len(a), st["turns"])
                self.assertEqual(validate_filler(a, fb, st.get("user_utterance_len")), [], sc["id"])
                self.assertEqual(a, gen.generate(sc, st, fb))

    def test_forbidden_includes_planted_values_and_answers(self):
        sc = next(s for s in self.scs if s["id"] == "MEM-PF-001")
        fb = forbidden_terms(sc, next(s for s in sc["script"] if s["kind"] == "filler"))
        self.assertIn("모카", fb)
        self.assertIn("고양이", fb)

    def test_frozen_store_reuses_file_and_hash(self):
        sc = self.scs[0]
        st = next(s for s in sc["script"] if s["kind"] == "filler")
        with tempfile.TemporaryDirectory() as d:
            store = FrozenFillerStore(d, MockFillerGenerator())
            u1, h1 = store.get(sc, st)
            u2, h2 = store.get(sc, st)
            self.assertEqual((u1, h1), (u2, h2))
            # 동결 파일에 금지어가 들어가면 실행을 막는다
            with open(store.path(sc["id"], st["seed"]), "w", encoding="utf-8") as f:
                for i in range(st["turns"]):
                    f.write(json.dumps({"i": i, "text": "우리 고양이 모카 이야기를 해 볼까요?"}, ensure_ascii=False) + "\n")
            with self.assertRaises(RuntimeError):
                store.get(sc, st)

    def test_llm_simulator_not_implemented(self):
        with self.assertRaises(NotImplementedError):
            LLMUserSimulator(None, "").generate({}, {}, [])


class BlindingTests(unittest.TestCase):
    def test_labels_are_permutation(self):
        m = assign_labels(["a", "b", "c"])
        self.assertEqual(sorted(m), ["a", "b", "c"])
        self.assertEqual(sorted(m.values()), ["M1", "M2", "M3"])

    def test_sealed_key_hash_and_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "k.json")
            h = write_sealed_key(p, "run1", {"M1": {"id": "x"}})
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
            self.assertEqual(read_sealed_key(p, h)["labels"]["M1"]["id"], "x")
            with open(p, "a", encoding="utf-8") as f:
                f.write(" ")
            with self.assertRaises(ValueError):
                read_sealed_key(p, h)


class BudgetAndRoleTests(unittest.TestCase):
    def test_estimate_and_guard(self):
        scs = load_scenarios(SCENARIOS)
        calls = count_calls(scs, "replay", 5, 3)
        self.assertEqual(calls["reference"], sum(s["total_turns"] for s in scs))
        est = estimate_cost(scs, "replay", 5, 3, {"recent_window_tokens": 1000}, 400,
                            Price(1, 1, 1), [Price(1, 1, 1), Price(2, 2, 2)])
        self.assertGreater(est["candidates_krw"][1], est["candidates_krw"][0])
        g = BudgetGuard(1.0)
        g.add(0.6)
        with self.assertRaises(BudgetExceeded):
            g.add(0.6)

    def test_role_separation(self):
        cands = [{"id": "a", "family": "fa"}, {"id": "b", "family": "fb"}]
        self.assertTrue(validate_role_separation({"id": "a", "family": "fa"}, cands, None))
        self.assertTrue(validate_role_separation({"id": "r", "family": "fa"}, cands, None))
        self.assertEqual(validate_role_separation({"id": "r", "family": "fr"}, cands, None), [])
        judge = {"type": "llm", "provider": {"id": "j", "family": "fb"}}
        self.assertTrue(validate_role_separation(None, cands, judge))

    def test_no_judge_pending(self):
        r = NoJudge().score(JudgeItem("resp_1", "R-IR", {}, "q", "a"))
        self.assertEqual(r.status, "pending")


if __name__ == "__main__":
    unittest.main()
