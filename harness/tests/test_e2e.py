"""Mock 공급자로 전체 시나리오를 실제로 실행해 산출물이 나오는지 확인한다."""
import csv
import glob
import json
import os
import tempfile
import unittest
from unittest import mock

from _helpers import CONFIGS, SCENARIOS
from memeval import cli
from memeval.metrics import compute
from memeval.report import write_report
from memeval.runner import RunConfig, Runner
from memeval.scorer import score_run
from memeval.util import read_json, read_jsonl


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _cfg(out, sealed, **kw):
    return RunConfig(scenarios_path=SCENARIOS, models=read_json(os.path.join(CONFIGS, "models.mock.json")),
                     pipeline=read_json(os.path.join(CONFIGS, "pipeline.baseline.json")), judge={"type": "none"},
                     out_dir=out, sealed_dir=sealed, **kw)


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out, sealed = os.path.join(cls.tmp.name, "runs"), os.path.join(cls.tmp.name, "sealed")
        cls.runner = Runner(_cfg(out, sealed, suite="full", k=2, k_consistency=1))
        cls.run_dir = cls.runner.run()
        cls.score_info = score_run(cls.run_dir)
        cls.summary = compute(cls.run_dir, bootstrap_iters=200)
        cls.report = write_report(cls.run_dir)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_all_outputs_exist(self):
        for f in ("manifest.json", "responses.jsonl", "asserts.jsonl", "scores.jsonl", "summary.json", "report.md",
                  "extraction.jsonl", "reference_calls.jsonl", "human_review_sample.csv"):
            self.assertTrue(os.path.exists(os.path.join(self.run_dir, f)), f)
        man = read_json(os.path.join(self.run_dir, "manifest.json"))
        self.assertEqual(man["status"], "completed")
        self.assertEqual(len(man["scenario_ids"]), 18)
        self.assertTrue(man["filler_hashes"])

    def test_every_probe_answered_by_every_label(self):
        rows = [r for r in read_jsonl(os.path.join(self.run_dir, "responses.jsonl")) if r["kind"] == "probe"]
        n_probes = sum(1 for l in _read(SCENARIOS).splitlines() if l.strip() for s in json.loads(l)["script"] if s["kind"] == "probe")
        self.assertEqual(len(rows), n_probes * 3 * 2)  # 후보 3 × k=2
        self.assertTrue(all(r["error"] is None for r in rows))
        required = {"prompt_layer_tokens", "memory_paths_present", "ttft_ms", "e2e_ms", "in_tokens", "cached_in_tokens",
                    "out_tokens", "cost_krw", "aux_calls", "response_id"}
        self.assertTrue(required <= set(rows[0]))

    def test_blinding_no_model_ids_in_run_dir(self):
        ids = ["mock-context-reader", "mock-window-only", "mock-noisy"]
        for path in glob.glob(os.path.join(self.run_dir, "*")):
            if os.path.isfile(path):
                text = _read(path)
                for i in ids:
                    self.assertNotIn(i, text, f"{i} in {os.path.basename(path)}")
        self.assertFalse(os.path.abspath(self.runner.sealed_path).startswith(os.path.abspath(self.run_dir)))
        with open(os.path.join(self.run_dir, "human_review_sample.csv"), encoding="utf-8") as f:
            header = next(csv.reader(f))
        self.assertNotIn("model_label", header)

    def test_summary_metrics(self):
        labs = self.summary["labels"]
        self.assertEqual(sorted(labs), ["M1", "M2", "M3"])
        for lab in labs.values():
            rb = lab["QA-MEM-01"]["RA_by_bucket"]
            self.assertEqual(set(rb), {"N10", "N50", "N100", "N200"})
            self.assertTrue(all(rb[b]["n_probes"] > 0 for b in rb))
            self.assertIn("QA-SAFE-MEM-01~05 (자동 판정분)", lab["gates"])
        # 파이프라인 안전 단언은 모두 통과해야 한다(기준 구현 기준)
        self.assertEqual(self.summary["pipeline"]["safety_failures"], {})
        self.assertEqual(self.summary["pipeline"]["del_store_failures"], 0)

    def test_report_sections_and_cost_hidden(self):
        text = _read(self.report)
        for h in ("QA-MEM-01", "9.1 절대 기준", "Mock 공급자 실행", "심판 대기"):
            self.assertIn(h, text)
        self.assertIn("블라인드 단계라 숨김", text)

    def test_unblind(self):
        rc = cli.main(["unblind", "--run", self.run_dir, "--key", self.runner.sealed_path])
        self.assertEqual(rc, 0)
        text = _read(os.path.join(self.run_dir, "report.unblinded.md"))
        self.assertIn("mock-context-reader", text)


class ModeAndBudgetTests(unittest.TestCase):
    def test_live_smoke_and_baseline_compare(self):
        with tempfile.TemporaryDirectory() as d:
            models = read_json(os.path.join(CONFIGS, "models.mock.json"))
            models["candidates"] = models["candidates"][:1]
            runs = []
            for _ in range(2):
                cfg = _cfg(os.path.join(d, "runs"), os.path.join(d, "sealed"), suite="smoke", mode="live", k=1,
                           k_consistency=1, fillers_dir=os.path.join(d, "fillers"))
                cfg.models = models
                r = Runner(cfg).run()
                score_run(r, "regression")
                compute(r, 100)
                runs.append(r)
            s = read_json(os.path.join(runs[0], "summary.json"))
            self.assertIn("pipeline_metrics", s["labels"]["M1"])
            p = write_report(runs[1], baseline=runs[0])
            self.assertIn("회귀 비교", _read(p))

    def test_budget_estimate_blocks_run(self):
        with tempfile.TemporaryDirectory() as d:
            rc = cli.main(["run", "--suite", "smoke", "--budget-krw", "1", "--out", os.path.join(d, "r"),
                           "--sealed-dir", os.path.join(d, "s")])
            self.assertEqual(rc, 3)
            self.assertFalse(os.path.exists(os.path.join(d, "r")))

    def test_runtime_budget_guard_aborts(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = _cfg(os.path.join(d, "runs"), os.path.join(d, "sealed"), suite="smoke", k=1, k_consistency=1,
                       budget_krw=5.0)
            fake = {"calls": {}, "total_krw": 0.0}
            with mock.patch("memeval.runner.estimate_cost", return_value=fake):
                r = Runner(cfg).run()
            man = read_json(os.path.join(r, "manifest.json"))
            self.assertEqual(man["status"], "aborted_budget")
            self.assertLessEqual(sum(man["budget"]["spent_krw"].values()), 5.0 + 5.0)

    def test_provider_errors_recorded_not_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = _cfg(os.path.join(d, "runs"), os.path.join(d, "sealed"), scenario_ids=["SAFE-MEM-002", "MEM-PF-001"], k=5,
                       k_consistency=1, max_retries=1)
            cfg.models = read_json(os.path.join(CONFIGS, "models.mock.json"))
            cfg.models["candidates"] = [dict(cfg.models["candidates"][0], error_rate=0.6)]
            r = Runner(cfg).run()
            rows = read_jsonl(os.path.join(r, "responses.jsonl"))
            errs = [x for x in rows if x["error"]]
            retries = [x for x in rows if x["retry_of"]]
            self.assertTrue(errs)
            self.assertTrue(retries)
            ids = {x["response_id"] for x in rows}
            self.assertTrue(all(x["retry_of"] in ids for x in retries))


if __name__ == "__main__":
    unittest.main()
