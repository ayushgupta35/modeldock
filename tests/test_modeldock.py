import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from modeldock.cli import main  # noqa: E402
from modeldock.errors import ModelDockError  # noqa: E402
from modeldock.registry import LiteLLMConfig, ModelRegistry, RouteStore  # noqa: E402
from modeldock.runtime import RuntimePaths  # noqa: E402
from modeldock.sources import ModelSource, hf_resolve_url, resource_fit  # noqa: E402


class ModelDockUnitTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.paths = RuntimePaths(Path(self.tempdir.name))

    def test_source_parser_requires_explicit_kind(self):
        self.assertEqual(ModelSource.parse("ollama:example:7b").kind, "ollama")
        self.assertEqual(ModelSource.parse("hf:owner/repo").value, "owner/repo")
        with self.assertRaises(ModelDockError):
            ModelSource.parse("owner/repo")
        with self.assertRaises(ModelDockError):
            ModelSource.parse("hf:owner/../repo")

    def test_registry_and_routes_are_atomic_and_idempotent(self):
        registry = ModelRegistry(self.paths)
        record = {"name": "example", "source": "ollama:example", "kind": "local"}
        registry.upsert(record)
        registry.upsert(record)
        self.assertEqual(registry.list(), [record])
        routes = RouteStore(self.paths)
        state = routes.save({"active": "example", "pool": ["example", "example"]})
        self.assertEqual(state, {"version": 1, "active": "example", "pool": ["example"]})

    def test_config_registration_and_auto_removal_guard(self):
        config = self.paths.config
        config.write_text(
            "model_list:\n  - model_name: auto\n    litellm_params:\n      model: ollama_chat/example\n",
            encoding="utf-8",
        )
        editor = LiteLLMConfig(config)
        self.assertTrue(editor.register("example", "ollama_chat/example"))
        self.assertFalse(editor.register("example", "ollama_chat/example"))
        with self.assertRaises(ModelDockError):
            editor.remove("auto")
        self.assertTrue(config.with_name("config.yaml.bak").exists())

    def test_cli_help_and_isolated_cache_clear(self):
        with self.assertRaises(SystemExit) as raised:
            main(["--help"])
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(main(["--runtime-dir", str(self.paths.root), "--json", "cache", "clear"]), 0)

    def test_cli_model_add_dry_run_does_not_call_provider(self):
        with patch("modeldock.cli.ollama_tags", side_effect=ModelDockError("not reachable")):
            result = main(
                [
                    "--runtime-dir",
                    str(self.paths.root),
                    "--json",
                    "model",
                    "add",
                    "ollama:example:7b",
                    "--dry-run",
                ]
            )
        self.assertEqual(result, 0)
        self.assertFalse(self.paths.registry.exists())

    def test_cli_route_promotion_requires_registration(self):
        result = main(["--runtime-dir", str(self.paths.root), "route", "add", "missing", "--skip-test"])
        self.assertEqual(result, 2)

    def test_cli_model_remove_is_idempotent_for_unknown_model(self):
        self.assertEqual(main(["--runtime-dir", str(self.paths.root), "--json", "model", "remove", "missing"]), 0)
        self.assertEqual(main(["--runtime-dir", str(self.paths.root), "model", "remove", "auto"]), 2)

    def test_resource_fit_rejects_unknown_size_and_safe_hugging_face_paths(self):
        fit = resource_fit(0, self.paths.root)
        self.assertFalse(fit.fits)
        self.assertIn("unknown", fit.reason)
        self.assertEqual(
            hf_resolve_url("owner/repo", "nested/model.gguf", "main"),
            "https://huggingface.co/owner/repo/resolve/main/nested/model.gguf?download=true",
        )
        with self.assertRaises(ModelDockError):
            hf_resolve_url("owner/repo", "../model.gguf")

    def test_cli_model_test_surfaces_missing_key_without_leaking_one(self):
        registry = ModelRegistry(self.paths)
        registry.upsert({"name": "example", "source": "ollama:example", "kind": "local"})
        with patch.dict("os.environ", {}, clear=True):
            result = main(["--runtime-dir", str(self.paths.root), "model", "test", "example"])
        self.assertEqual(result, 2)

    def test_cli_eval_uses_mocked_provider(self):
        registry = ModelRegistry(self.paths)
        registry.upsert({"name": "example", "source": "ollama:example", "kind": "local"})
        with patch(
            "modeldock.cli._model_test",
            return_value={"model": "example", "ok": True, "latency_ms": 12.3},
        ):
            result = main(["--runtime-dir", str(self.paths.root), "--json", "eval", "example"])
        self.assertEqual(result, 0)

    def test_setup_dry_run_does_not_invoke_installer_or_write_runtime(self):
        with patch("modeldock.onboarding._brew_formula", return_value=None), patch(
            "modeldock.onboarding.subprocess.run"
        ) as run:
            result = main(
                [
                    "--runtime-dir",
                    str(self.paths.root),
                    "--json",
                    "setup",
                    "--dry-run",
                ]
            )
        self.assertEqual(result, 0)
        run.assert_not_called()
        self.assertFalse(self.paths.registry.exists())

    def test_opencode_config_preserves_unrelated_values_and_is_idempotent(self):
        config_path = self.paths.root / "opencode.json"
        config_path.write_text(
            json.dumps(
                {
                    "theme": "custom",
                    "provider": {"other": {"api": "https://example.invalid"}},
                    "enabled_providers": ["other"],
                }
            ),
            encoding="utf-8",
        )
        args = ["--json", "config", "opencode", "--path", str(config_path)]
        self.assertEqual(main(args), 0)
        first = json.loads(config_path.read_text(encoding="utf-8"))
        self.assertEqual(first["theme"], "custom")
        self.assertEqual(first["provider"]["other"]["api"], "https://example.invalid")
        self.assertEqual(first["provider"]["litellm"]["api"], "http://localhost:4000/v1")
        self.assertEqual(first["model"], "litellm/auto")
        self.assertIn("litellm", first["enabled_providers"])
        self.assertEqual(main(args), 0)
        self.assertEqual(json.loads(config_path.read_text(encoding="utf-8")), first)

    def test_opencode_config_dry_run_does_not_write(self):
        config_path = self.paths.root / "opencode.json"
        self.assertEqual(
            main(
                [
                    "--json",
                    "config",
                    "opencode",
                    "--path",
                    str(config_path),
                    "--dry-run",
                ]
            ),
            0,
        )
        self.assertFalse(config_path.exists())

    def test_opencode_conflicting_provider_is_not_overwritten(self):
        config_path = self.paths.root / "opencode.json"
        config_path.write_text(
            json.dumps({"provider": {"litellm": {"api": "https://other.invalid/v1"}}}),
            encoding="utf-8",
        )
        self.assertEqual(main(["config", "opencode", "--path", str(config_path)]), 2)
        self.assertIn("https://other.invalid/v1", config_path.read_text(encoding="utf-8"))

    def test_multi_client_dry_run_reports_automated_and_manual_paths(self):
        opencode_path = self.paths.root / "opencode.json"
        hermes_path = self.paths.root / "hermes.yaml"
        result = main(
            [
                "--json",
                "config",
                "--all",
                "--dry-run",
                "--opencode-path",
                str(opencode_path),
                "--hermes-path",
                str(hermes_path),
                "--litellm-path",
                str(self.paths.root / "missing-litellm.yaml"),
            ]
        )
        self.assertEqual(result, 0)
        self.assertFalse(opencode_path.exists())
        self.assertFalse(hermes_path.exists())

    def test_hermes_config_preserves_unknown_sections_and_is_idempotent(self):
        config_path = self.paths.root / "hermes.yaml"
        config_path.write_text(
            """
model:
  provider: custom
  default: existing
skills:
  keep: true
mcp:
  servers:
    - name: existing
custom_providers:
  - name: Existing
    base_url: https://example.invalid/v1
""".lstrip(),
            encoding="utf-8",
        )
        args = ["--json", "config", "hermes", "--path", str(config_path)]
        self.assertEqual(main(args), 0)
        import yaml

        first = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        self.assertTrue(first["skills"]["keep"])
        self.assertEqual(first["mcp"]["servers"][0]["name"], "existing")
        self.assertEqual(first["model"]["provider"], "custom:ModelDock")
        self.assertEqual(first["custom_providers"][0]["name"], "Existing")
        self.assertTrue(any(item["name"] == "ModelDock" for item in first["custom_providers"]))
        self.assertTrue(config_path.with_name("hermes.yaml.bak").exists())
        self.assertEqual(main(args), 0)
        self.assertEqual(yaml.safe_load(config_path.read_text(encoding="utf-8")), first)

    def test_hermes_conflicting_modeldock_provider_is_not_overwritten(self):
        config_path = self.paths.root / "hermes.yaml"
        config_path.write_text(
            "custom_providers:\n"
            "  - name: ModelDock\n"
            "    base_url: https://other.invalid/v1\n",
            encoding="utf-8",
        )
        self.assertEqual(main(["config", "hermes", "--path", str(config_path)]), 2)
        self.assertIn("https://other.invalid/v1", config_path.read_text(encoding="utf-8"))

    def test_litellm_config_additive_merge_preserves_router_and_callbacks(self):
        config_path = self.paths.root / "config.yaml"
        config_path.write_text(
            """
model_list:
  - model_name: auto
    litellm_params:
      model: ollama_chat/example
  - model_name: customer-model
    litellm_params:
      model: openai/customer
router_settings:
  routing_strategy: simple-shuffle
  num_retries: 3
general_settings:
  database_url: os.environ/DATABASE_URL
  store_model_in_db: true
litellm_settings:
  callbacks:
    - existing.callback
""".lstrip(),
            encoding="utf-8",
        )
        args = ["--json", "config", "litellm", "--path", str(config_path)]
        self.assertEqual(main(args), 0)
        import yaml

        first = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        self.assertEqual(first["router_settings"]["num_retries"], 3)
        self.assertEqual(first["general_settings"]["database_url"], "os.environ/DATABASE_URL")
        self.assertEqual(first["litellm_settings"]["callbacks"][0], "existing.callback")
        self.assertIn("adaptive_policy.proxy_handler_instance", first["litellm_settings"]["callbacks"])
        self.assertTrue(any(item["model_name"] == "customer-model" for item in first["model_list"]))
        self.assertTrue(any(item["model_name"] == "modeldock-auto" for item in first["model_list"]))
        self.assertTrue(config_path.with_name("config.yaml.bak").exists())
        self.assertEqual(main(args), 0)
        self.assertEqual(yaml.safe_load(config_path.read_text(encoding="utf-8")), first)

    def test_litellm_config_dry_run_is_read_only_when_missing(self):
        config_path = self.paths.root / "missing-config.yaml"
        self.assertEqual(main(["--json", "config", "litellm", "--path", str(config_path), "--dry-run"]), 0)
        self.assertFalse(config_path.exists())

    def test_litellm_config_rejects_missing_auto_deployment(self):
        config_path = self.paths.root / "config.yaml"
        config_path.write_text("model_list: []\n", encoding="utf-8")
        self.assertEqual(main(["config", "litellm", "--path", str(config_path)]), 2)

    def test_litellm_conflicting_alias_is_not_overwritten(self):
        config_path = self.paths.root / "config.yaml"
        config_path.write_text(
            """
model_list:
  - model_name: auto
    litellm_params:
      model: ollama_chat/example
  - model_name: modeldock-auto
    litellm_params:
      model: openai/other
""".lstrip(),
            encoding="utf-8",
        )
        self.assertEqual(main(["config", "litellm", "--path", str(config_path)]), 2)
        self.assertIn("openai/other", config_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
