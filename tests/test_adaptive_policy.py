import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

from adaptive_policy import (  # noqa: E402
    AdaptivePolicy,
    ContextOptimizer,
    HardwareSnapshot,
    PrefixCache,
    ResidencySnapshot,
    catalog_from_config,
)


class AdaptivePolicyTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.config = Path(self.tempdir.name) / "config.yaml"
        self.config.write_text(
            """\
model_list:
  - model_name: auto
    litellm_params:
      model: ollama_chat/qwen2.5-coder:3b
  - model_name: Qwen 2.5 Coder 3B
    litellm_params:
      model: ollama_chat/qwen2.5-coder:3b
  - model_name: Amazon Ergo
    litellm_params:
      model: openrouter/amazon/ergo-1.0
""",
            encoding="utf-8",
        )
        self.state = Path(self.tempdir.name) / "adaptive-state.json"
        self.hardware = HardwareSnapshot(16 * 1024**3, 1 * 1024**3, "critical", "test")
        self.residency = ResidencySnapshot((), "test")

    def policy(self):
        return AdaptivePolicy(
            config_path=self.config,
            state_path=self.state,
            hardware_probe=lambda: self.hardware,
            residency_probe=lambda: self.residency,
            cache=PrefixCache(mode="memory"),
        )

    def test_critical_memory_routes_complex_request_to_cloud_only_when_allowed(self):
        request = {
            "model": "auto",
            "adaptive_privacy": "standard",
            "messages": [
                {"role": "user", "content": "Please debug and refactor this repository architecture."}
            ],
        }
        with patch.dict(os.environ, {"LITELLM_ADAPTIVE_ALLOW_CLOUD": "1"}, clear=False):
            decision = self.policy().decide(request)
        self.assertEqual(decision.model, "Amazon Ergo")
        self.assertEqual(decision.route_kind, "cloud")
        self.assertIn("critical memory pressure", decision.reason)

    def test_local_privacy_never_selects_cloud(self):
        request = {
            "model": "auto",
            "adaptive_privacy": "local",
            "messages": [
                {"role": "user", "content": "Debug and refactor this multi-step code change."}
            ],
        }
        with patch.dict(os.environ, {"LITELLM_ADAPTIVE_ALLOW_CLOUD": "1"}, clear=False):
            decision = self.policy().decide(request)
        self.assertEqual(decision.model, "Qwen 2.5 Coder 3B")
        self.assertEqual(decision.route_kind, "local")

    def test_prefix_cache_normalizes_volatile_fields_and_invalidates_versions(self):
        cache = PrefixCache(mode="memory", ttl_seconds=60)
        system = [{"role": "system", "content": "stable", "request_id": "one"}]
        first = cache.prepare("agent", system, [], "v1")
        second = cache.prepare("agent", [{"role": "system", "content": "stable", "request_id": "two"}], [], "v1")
        self.assertFalse(first[2])
        self.assertTrue(second[2])
        self.assertEqual(first[3], second[3])
        third = cache.prepare("agent", system, [], "v2")
        self.assertFalse(third[2])

    def test_metadata_cache_does_not_store_prefix_content(self):
        cache = PrefixCache(mode="metadata", ttl_seconds=60)
        cache.prepare("agent", [{"role": "system", "content": "private"}], [], "v1")
        self.assertNotIn("private", json.dumps(cache._entries))

    def test_prefix_cache_deduplicates_tool_schemas(self):
        cache = PrefixCache(mode="memory")
        tool = {"type": "function", "function": {"name": "read_file"}}
        _, tools, _, _ = cache.prepare("agent", [], [tool, tool], "v1")
        self.assertEqual(tools, [tool])

    def test_context_optimizer_deduplicates_tools_and_preserves_decisions(self):
        optimizer = ContextOptimizer(budget_tokens=1024)
        messages = [
            {"role": "system", "content": "Rules"},
            {"role": "tool", "tool_call_id": "1", "content": "same output"},
            {"role": "tool", "tool_call_id": "1", "content": "same output"},
            {"role": "user", "content": "old context " * 500},
            {"role": "assistant", "content": "stale implementation note"},
            {"role": "user", "content": "stale repository output"},
            {"role": "assistant", "content": "stale tool summary"},
            {"role": "assistant", "content": "Decision: keep the API contract."},
            {"role": "user", "content": "latest request"},
        ]
        compacted, changed = optimizer.compact(messages)
        self.assertTrue(changed)
        self.assertEqual(sum(item["role"] == "tool" for item in compacted), 1)
        self.assertTrue(any("Decision:" in item.get("content", "") for item in compacted))
        self.assertTrue(any("compacted" in item.get("content", "") for item in compacted))

    def test_prewarmer_skips_recent_cloud_prediction(self):
        self.state.write_text(
            json.dumps(
                {
                    "selected_model": "Amazon Ergo",
                    "route_kind": "cloud",
                    "timestamp": 1_700_000_000,
                }
            ),
            encoding="utf-8",
        )
        policy = self.policy()
        policy.hardware_probe = lambda: HardwareSnapshot(16 * 1024**3, 4 * 1024**3, "elevated", "test")
        with patch("adaptive_policy.time.time", return_value=1_700_000_100):
            plan = policy.prewarm_plan("qwen2.5-coder:3b")
        self.assertEqual(plan["action"], "skip")
        self.assertIn("cloud request", plan["reason"])

    def test_prewarmer_can_unload_only_with_explicit_opt_in(self):
        with patch.dict(os.environ, {"LITELLM_ADAPTIVE_UNLOAD_ON_PRESSURE": "1"}, clear=False):
            plan = self.policy().prewarm_plan("qwen2.5-coder:3b")
        self.assertEqual(plan["action"], "unload")

    def test_catalog_from_config_classifies_gemini_as_cloud(self):
        self.config.write_text(
            """\
model_list:
  - model_name: Qwen 2.5 Coder 3B
    litellm_params:
      model: ollama_chat/qwen2.5-coder:3b
  - model_name: Gemini 4 Hydrogen
    litellm_params:
      model: gemini/gemini-4-hydrogen
""",
            encoding="utf-8",
        )
        catalog = catalog_from_config(self.config)
        self.assertEqual(catalog.get("Qwen 2.5 Coder 3B"), "local")
        self.assertEqual(catalog.get("Gemini 4 Hydrogen"), "cloud")

    def test_tool_heavy_request_routes_to_cloud_under_normal_memory(self):
        self.hardware = HardwareSnapshot(16 * 1024**3, 8 * 1024**3, "normal", "test")
        tools = [
            {"type": "function", "function": {"name": f"tool_{i}", "parameters": {"type": "object"}}}
            for i in range(6)
        ]
        request = {
            "model": "auto",
            "adaptive_privacy": "standard",
            "messages": [{"role": "user", "content": "show me overall project structure"}],
            "tools": tools,
        }
        with patch.dict(os.environ, {"LITELLM_ADAPTIVE_ALLOW_CLOUD": "1"}, clear=False):
            decision = self.policy().decide(request)
        self.assertEqual(decision.model, "Amazon Ergo")
        self.assertEqual(decision.route_kind, "cloud")
        self.assertIn("tool-heavy", " ".join(decision.reason))

    def test_simple_no_tool_request_stays_local_even_when_cloud_allowed(self):
        self.hardware = HardwareSnapshot(16 * 1024**3, 8 * 1024**3, "normal", "test")
        request = {
            "model": "auto",
            "adaptive_privacy": "standard",
            "messages": [{"role": "user", "content": "hi"}],
        }
        with patch.dict(os.environ, {"LITELLM_ADAPTIVE_ALLOW_CLOUD": "1"}, clear=False):
            decision = self.policy().decide(request)
        self.assertNotEqual(decision.route_kind, "cloud")

    def test_large_prompt_exceeding_local_ctx_routes_to_cloud(self):
        self.hardware = HardwareSnapshot(16 * 1024**3, 8 * 1024**3, "normal", "test")
        request = {
            "model": "auto",
            "adaptive_privacy": "standard",
            "messages": [{"role": "user", "content": "x" * 24000}],
        }
        with patch.dict(os.environ, {"LITELLM_ADAPTIVE_ALLOW_CLOUD": "1"}, clear=False):
            decision = self.policy().decide(request)
        self.assertEqual(decision.model, "Amazon Ergo")
        self.assertEqual(decision.route_kind, "cloud")
        self.assertIn("context budget", " ".join(decision.reason))


if __name__ == "__main__":
    unittest.main()
