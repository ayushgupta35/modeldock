import json
import subprocess
import sys
import unittest
from pathlib import Path


class EvaluateAdaptiveTests(unittest.TestCase):
    def test_default_evaluation_is_offline_and_has_explicit_labels(self):
        root = Path(__file__).parents[1]
        completed = subprocess.run(
            [sys.executable, str(root / "scripts" / "evaluate-adaptive.py"), "--config", str(root / "config" / "config.example.yaml")],
            check=True,
            capture_output=True,
            text=True,
        )
        result = json.loads(completed.stdout)
        self.assertEqual(result["status"], "measured")
        self.assertEqual(result["methodology"]["sample_count"], 1)
        self.assertIn("estimate", result["methodology"]["token_estimate"])
        self.assertGreater(result["savings"]["estimated_input_tokens_saved"], 0)
        self.assertIsNone(result["prewarm"]["cold_request_latency_ms"])
        self.assertIsNone(result["savings"]["projected_cost_usd"])
        self.assertEqual(result["live"] if "live" in result else None, None)

    def test_scenario_rate_is_parameterized(self):
        root = Path(__file__).parents[1]
        completed = subprocess.run(
            [
                sys.executable,
                str(root / "scripts" / "evaluate-adaptive.py"),
                "--config",
                str(root / "config" / "config.example.yaml"),
                "--input-rate-per-million",
                "2",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        result = json.loads(completed.stdout)
        self.assertEqual(result["savings"]["input_rate_usd_per_million"], 2)
        self.assertGreater(result["savings"]["projected_cost_usd"], 0)
        self.assertIn("scenario rate", result["savings"]["rate_label"])

    def test_cold_warm_options_are_explicitly_opt_in(self):
        root = Path(__file__).parents[1]
        completed = subprocess.run(
            [
                sys.executable,
                str(root / "scripts" / "evaluate-adaptive.py"),
                "--help",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("--live-cold-samples", completed.stdout)
        self.assertIn("--live-ollama-model", completed.stdout)


if __name__ == "__main__":
    unittest.main()
