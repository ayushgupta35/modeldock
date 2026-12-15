import json
import os
import plistlib
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from modeldock.cli import main  # noqa: E402
from modeldock.auth import discover_api_key  # noqa: E402
from modeldock.catalog import catalog_rows  # noqa: E402
from modeldock.errors import ModelDockError  # noqa: E402
from modeldock.registry import LiteLLMConfig, ModelRegistry, RouteStore  # noqa: E402
from modeldock.runtime import RuntimePaths, discover_runtime, resolve_runtime_paths  # noqa: E402
from modeldock.sources import ModelSource, hf_resolve_url, resource_fit  # noqa: E402
from modeldock.terminal import Terminal  # noqa: E402
from modeldock.onboarding import configure_claude, configure_cline  # noqa: E402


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

    def test_api_key_discovery_prefers_scoped_key_over_master_key(self):
        with patch.dict(
            "os.environ",
            {
                "LITELLM_API_KEY": "scoped-secret",
                "LITELLM_MASTER_KEY": "master-secret",
            },
            clear=True,
        ):
            credential = discover_api_key(self.paths)
        self.assertEqual(credential.value, "scoped-secret")
        self.assertEqual(credential.kind, "api_key")
        self.assertEqual(credential.name, "LITELLM_API_KEY")
        self.assertNotIn("scoped-secret", str(credential.metadata()))

    def test_api_key_discovery_explicit_selector_does_not_fallback(self):
        with patch.dict("os.environ", {"LITELLM_MASTER_KEY": "master-secret"}, clear=True):
            with self.assertRaises(ModelDockError) as raised:
                discover_api_key(self.paths, api_key_env="LITELLM_API_KEY")
        self.assertIn("selected API-key environment variable", str(raised.exception))
        self.assertNotIn("master-secret", str(raised.exception))

    def test_api_key_discovery_reads_runtime_env_and_launchd_sources(self):
        self.paths.env_file.write_text("LITELLM_API_KEY=env-secret\n", encoding="utf-8")
        launchd = self.paths.root / "launchd"
        launchd.mkdir()
        plist = launchd / "local.litellm.router.plist"
        import plistlib

        plist.write_bytes(
            plistlib.dumps(
                {
                    "EnvironmentVariables": {
                        "LITELLM_PROXY_API_KEY": "plist-secret",
                    }
                }
            )
        )
        with patch.dict("os.environ", {}, clear=True):
            credential = discover_api_key(self.paths)
        self.assertEqual(credential.value, "env-secret")
        self.assertIn("env file", credential.source)

    def test_api_key_discovery_resolves_configured_env_reference(self):
        self.paths.config.write_text(
            "general_settings:\n  master_key: os.environ/CUSTOM_LITELLM_KEY\n",
            encoding="utf-8",
        )
        with patch.dict("os.environ", {"CUSTOM_LITELLM_KEY": "config-ref-secret"}, clear=True):
            credential = discover_api_key(self.paths)
        self.assertEqual(credential.value, "config-ref-secret")
        self.assertIn("via process environment", credential.source)

    def test_api_key_file_and_auth_status_are_redacted(self):
        key_file = self.paths.root / "key.txt"
        key_file.write_text("file-secret\n", encoding="utf-8")
        with patch("modeldock.http.lite_models", return_value=[{"id": "auto"}]):
            output = StringIO()
            with redirect_stdout(output):
                result = main(
                    [
                        "--runtime-dir",
                        str(self.paths.root),
                        "auth",
                        "status",
                        "--api-key-file",
                        str(key_file),
                    ]
                )
        self.assertEqual(result, 0)
        rendered = output.getvalue()
        self.assertIn("AUTHENTICATED", rendered)
        self.assertNotIn("file-secret", rendered)

    def test_auth_set_validates_before_writing_runtime_key(self):
        with patch.dict("os.environ", {"PREMINTED_KEY": "preminted-secret"}, clear=True), patch(
            "modeldock.cli.lite_models", return_value=[{"id": "auto"}]
        ):
            output = StringIO()
            with redirect_stdout(output):
                result = main(
                    [
                        "--runtime-dir",
                        str(self.paths.root),
                        "--json",
                        "auth",
                        "set",
                        "--key-env",
                        "PREMINTED_KEY",
                    ]
                )
        self.assertEqual(result, 0)
        self.assertIn("MODELDOCK_LITELLM_API_KEY=preminted-secret", self.paths.env_file.read_text(encoding="utf-8"))
        self.assertNotIn("preminted-secret", output.getvalue())

    def test_auth_set_does_not_write_after_validation_failure(self):
        with patch.dict("os.environ", {"PREMINTED_KEY": "preminted-secret"}, clear=True), patch(
            "modeldock.cli.lite_models",
            side_effect=ModelDockError("request failed with HTTP 401: models"),
        ):
            result = main(
                [
                    "--runtime-dir",
                    str(self.paths.root),
                    "auth",
                    "set",
                    "--key-env",
                    "PREMINTED_KEY",
                ]
            )
        self.assertEqual(result, 2)
        self.assertFalse(self.paths.env_file.exists())

    def test_auth_replace_refuses_external_runtime(self):
        self.paths.env_file.write_text("MODELDOCK_LITELLM_API_KEY=old-secret\n", encoding="utf-8")
        with patch.dict("os.environ", {"PREMINTED_KEY": "new-secret"}, clear=True):
            result = main(
                [
                    "--runtime-dir",
                    str(self.paths.root),
                    "auth",
                    "replace",
                    "--yes",
                    "--key-env",
                    "PREMINTED_KEY",
                ]
            )
        self.assertEqual(result, 2)
        self.assertIn("old-secret", self.paths.env_file.read_text(encoding="utf-8"))

    def test_setup_plan_exposes_component_ownership_without_writing(self):
        from modeldock.onboarding import setup_plan

        with patch("modeldock.onboarding._probe", return_value=False), patch(
            "modeldock.onboarding._brew_formula", return_value=None
        ), patch("modeldock.onboarding._available", return_value=False):
            plan = setup_plan(self.paths)
        self.assertIn("components", plan)
        self.assertEqual(plan["components"]["claude"]["status"], "configure")
        self.assertEqual(plan["components"]["cline"]["status"], "manual")
        self.assertEqual(plan["components"]["litellm_auth"]["redacted"], True)
        self.assertFalse(self.paths.env_file.exists())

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
        self.assertEqual(first["model"]["provider"], "custom")
        self.assertEqual(first["model"]["default"], "existing")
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
        self.assertTrue(any(item["model_name"] == "auto" for item in first["model_list"]))
        self.assertFalse(any(item["model_name"] == "modeldock-auto" for item in first["model_list"]))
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

    def test_litellm_config_does_not_duplicate_auto_router(self):
        config_path = self.paths.root / "config.yaml"
        config_path.write_text(
            """
model_list:
  - model_name: auto
    litellm_params:
      model: ollama_chat/example
""".lstrip(),
            encoding="utf-8",
        )
        self.assertEqual(main(["config", "litellm", "--path", str(config_path)]), 0)
        import yaml

        updated = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        self.assertEqual([item["model_name"] for item in updated["model_list"]], ["auto"])
        self.assertIn("adaptive_policy.proxy_handler_instance", updated["litellm_settings"]["callbacks"])

    def test_catalog_rows_deduplicate_and_preserve_unknown_source(self):
        rows = catalog_rows(
            [
                {"id": "auto", "owned_by": "gateway"},
                {"id": "openai/gpt", "owned_by": "openai"},
                {"id": "custom/model", "owned_by": "vendor"},
                {"id": "openai/gpt", "owned_by": "openai"},
            ],
            [{"name": "local-model"}],
            [{"name": "registered-model", "source": "ollama:registered"}],
        )
        by_id = {row["id"]: row for row in rows}
        self.assertEqual(
            set(by_id),
            {"auto", "custom/model", "local-model", "openai/gpt", "registered-model"},
        )
        self.assertEqual(by_id["openai/gpt"]["source"], "cloud")
        self.assertEqual(by_id["custom/model"]["source"], "unknown")
        self.assertEqual(by_id["local-model"]["status"], "installed")
        self.assertEqual(by_id["registered-model"]["status"], "registered")

    def test_models_all_and_local_filters_are_safe(self):
        with patch(
            "modeldock.cli.lite_models",
            return_value=[
                {"id": "auto", "owned_by": "gateway"},
                {"id": "openai/gpt", "owned_by": "openai"},
            ],
        ), patch("modeldock.cli.ollama_tags", return_value=[{"name": "local-model"}]):
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(
                    main(
                        [
                            "--runtime-dir",
                            str(self.paths.root),
                            "models",
                            "--all",
                            "--json",
                        ]
                    ),
                    0,
                )
            all_rows = json.loads(output.getvalue())["models"]
            self.assertEqual({row["id"] for row in all_rows}, {"auto", "openai/gpt", "local-model"})
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(
                    main(
                        [
                            "--runtime-dir",
                            str(self.paths.root),
                            "models",
                            "--local",
                            "--json",
                        ]
                    ),
                    0,
                )
            local_rows = json.loads(output.getvalue())["models"]
            self.assertEqual([row["id"] for row in local_rows], ["local-model"])

    def test_models_human_table_is_aligned_and_single_dash_alias_is_friendly(self):
        with patch("modeldock.cli.ollama_tags", return_value=[
            {"name": "a-model-with-long-punctuation/v1"},
            {"name": "tiny"},
        ]):
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(
                    main(["--runtime-dir", str(self.paths.root), "models", "-local"]),
                    0,
                )
        rendered = output.getvalue()
        self.assertIn("Model catalog", rendered)
        self.assertIn("a-model-with-long-punctuation/v1", rendered)
        self.assertNotIn("\t", rendered)
        header = next(line for line in rendered.splitlines() if "Model" in line and "Source" in line)
        row = next(line for line in rendered.splitlines() if "a-model-with-long-punctuation/v1" in line)
        self.assertEqual(header.index("Source"), row.index("local"))
        self.assertEqual(header.index("Provider"), row.index("ollama"))

    def test_invalid_flag_has_actionable_error_without_traceback(self):
        error = StringIO()
        with redirect_stderr(error):
            with self.assertRaises(SystemExit) as raised:
                main(["models", "--loc"])
        self.assertEqual(raised.exception.code, 2)
        message = error.getvalue()
        self.assertIn("did you mean `--local`", message)
        self.assertNotIn("Traceback", message)

    def test_runtime_discovery_prefers_explicit_config_and_runtime(self):
        explicit_config = self.paths.root / "explicit.yaml"
        explicit_config.write_text("model_list: []\n", encoding="utf-8")
        discovered = resolve_runtime_paths(self.paths.root / "state", explicit_config)
        self.assertEqual(discovered.root, (self.paths.root / "state").resolve())
        self.assertEqual(discovered.config, explicit_config.resolve())
        self.assertEqual(discovered.discovery_source, "explicit --config")

    def test_runtime_discovery_uses_environment_config_outside_repo(self):
        config = self.paths.root / "managed.yaml"
        config.write_text("model_list: []\n", encoding="utf-8")
        with patch.dict(
            os.environ,
            {"MODELDOCK_CONFIG": str(config), "LITELLM_CONFIG": ""},
            clear=True,
        ), patch("modeldock.runtime.shutil_which", return_value=None), patch(
            "modeldock.runtime.Path.cwd", return_value=Path("/tmp/unrelated-cwd")
        ):
            discovered = discover_runtime()
        self.assertEqual(discovered.config, config.resolve())
        self.assertIn("MODELDOCK_CONFIG", discovered.source)

    def test_runtime_discovery_reads_launchd_plist_working_directory(self):
        runtime = self.paths.root / "managed-runtime"
        runtime.mkdir()
        (runtime / "config.yaml").write_text("model_list: []\n", encoding="utf-8")
        home = self.paths.root / "home"
        plist_dir = home / "Library" / "LaunchAgents"
        plist_dir.mkdir(parents=True)
        (plist_dir / "local.litellm.router.plist").write_bytes(
            plistlib.dumps(
                {
                    "Label": "local.litellm.router",
                    "WorkingDirectory": str(runtime),
                    "ProgramArguments": ["/bin/bash", str(runtime / "run-router.sh")],
                }
            )
        )
        with patch("modeldock.runtime.Path.home", return_value=home), patch(
            "modeldock.runtime.shutil_which", return_value=None
        ), patch("modeldock.runtime.Path.cwd", return_value=Path("/tmp/unrelated-cwd")):
            discovered = discover_runtime()
        self.assertEqual(discovered.root, runtime.resolve())
        self.assertEqual(discovered.config, (runtime / "config.yaml").resolve())

    def test_runtime_discovery_rejects_ambiguous_known_configs(self):
        home = self.paths.root / "home"
        first = home / ".modeldock"
        second = home / ".config" / "modeldock"
        first.mkdir(parents=True)
        second.mkdir(parents=True)
        (first / "config.yaml").write_text("model_list: []\n", encoding="utf-8")
        (second / "config.yaml").write_text("model_list: []\n", encoding="utf-8")
        with patch("modeldock.runtime.Path.home", return_value=home), patch(
            "modeldock.runtime.shutil_which", return_value=None
        ), patch("modeldock.runtime.Path.cwd", return_value=Path("/tmp/unrelated-cwd")):
            with self.assertRaises(ModelDockError) as raised:
                discover_runtime()
        self.assertIn("multiple LiteLLM runtime configs", str(raised.exception))
        self.assertIn("--config PATH", str(raised.exception))

    def test_config_all_reports_manual_and_missing_litellm_without_failing(self):
        opencode_path = self.paths.root / "opencode.json"
        hermes_path = self.paths.root / "hermes.yaml"
        home = Path(self.tempdir.name) / "home"
        home.mkdir()
        output = StringIO()
        with patch("modeldock.onboarding.Path.home", return_value=home), patch(
            "modeldock.onboarding.CLAUDE_SETTINGS", home / ".claude" / "settings.json"
        ), redirect_stdout(output):
            result = main(
                [
                    "--runtime-dir",
                    str(self.paths.root),
                    "--config",
                    str(self.paths.root / "missing.yaml"),
                    "config",
                    "--all",
                    "--opencode-path",
                    str(opencode_path),
                    "--hermes-path",
                    str(hermes_path),
                ]
            )
        self.assertEqual(result, 0)
        rendered = output.getvalue()
        self.assertIn("Claude Code", rendered)
        self.assertIn("Cline", rendered)
        self.assertIn("BLOCKED", rendered)
        self.assertIn("manual setup for cline", rendered)
        self.assertIn("modeldock setup --dry-run", rendered)
        self.assertTrue(opencode_path.exists())
        self.assertTrue(hermes_path.exists())

    def test_cline_is_manual_when_extension_installed(self):
        home = Path(self.tempdir.name) / "home"
        extension = home / ".vscode" / "extensions" / "saoudrizwan.claude-dev-1.0.0"
        extension.mkdir(parents=True)
        (extension / "package.json").write_text(
            json.dumps({"version": "1.0.0", "contributes": {"configuration": {"properties": {}}}}),
            encoding="utf-8",
        )
        output = StringIO()
        with patch("modeldock.onboarding.Path.home", return_value=home), redirect_stdout(output):
            main(
                [
                    "--runtime-dir",
                    str(self.paths.root),
                    "--config",
                    str(self.paths.root / "missing.yaml"),
                    "config",
                    "cline",
                    "--dry-run",
                ]
            )
        self.assertIn("MANUAL", output.getvalue())

    def test_config_all_json_uses_component_statuses(self):
        output = StringIO()
        with redirect_stdout(output):
            result = main(
                [
                    "--runtime-dir",
                    str(self.paths.root),
                    "--config",
                    str(self.paths.root / "missing.yaml"),
                    "--json",
                    "config",
                    "--all",
                    "--opencode-path",
                    str(self.paths.root / "opencode.json"),
                    "--hermes-path",
                    str(self.paths.root / "hermes.yaml"),
                ]
            )
        self.assertEqual(result, 0)
        payload = json.loads(output.getvalue())
        by_client = {item["client"]: item for item in payload["clients"]}
        self.assertEqual(by_client["opencode"]["status"], "added")
        self.assertEqual(by_client["claude"]["status"], "blocked")
        self.assertEqual(payload["litellm"]["status"], "blocked")

    def test_claude_configuration_uses_supported_settings_and_key_helper(self):
        home = self.paths.root / "home"
        runtime = self.paths.root / "runtime"
        runtime.mkdir()
        (runtime / ".env").write_text("LITELLM_MASTER_KEY=fixture-secret\n", encoding="utf-8")
        settings = home / ".claude" / "settings.json"
        with patch("modeldock.onboarding.Path.home", return_value=home), patch(
            "modeldock.onboarding.CLAUDE_SETTINGS", settings
        ):
            result = configure_claude(RuntimePaths(runtime))
            second = configure_claude(RuntimePaths(runtime))
        self.assertEqual(result["status"], "configured")
        rendered = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(rendered["env"]["ANTHROPIC_BASE_URL"], "http://localhost:4000")
        self.assertEqual(rendered["env"]["ANTHROPIC_MODEL"], "auto")
        helper = Path(rendered["apiKeyHelper"])
        self.assertTrue(helper.is_file())
        self.assertNotIn("fixture-secret", settings.read_text(encoding="utf-8"))
        helper_result = __import__("subprocess").run(
            [str(helper)], capture_output=True, text=True, check=True
        )
        self.assertEqual(helper_result.stdout.strip(), "fixture-secret")
        self.assertEqual(second["status"], "configured")
        self.assertEqual(second["changed"], [])

    def test_claude_configuration_blocks_conflicts_until_yes(self):
        home = self.paths.root / "home"
        runtime = self.paths.root / "runtime"
        runtime.mkdir()
        (runtime / ".env").write_text("LITELLM_MASTER_KEY=fixture-secret\n", encoding="utf-8")
        settings = home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://other.example"}}),
            encoding="utf-8",
        )
        with patch("modeldock.onboarding.Path.home", return_value=home):
            blocked = configure_claude(RuntimePaths(runtime), settings_path=settings)
            applied = configure_claude(RuntimePaths(runtime), settings_path=settings, yes=True)
        self.assertEqual(blocked["status"], "blocked")
        self.assertIn("env.ANTHROPIC_BASE_URL", blocked["conflicts"])
        self.assertEqual(applied["status"], "configured")
        self.assertTrue(settings.with_name("settings.json.bak").exists())

    def test_cline_configuration_writes_non_secret_handoff_and_keeps_secret_manual(self):
        home = self.paths.root / "home"
        extension = home / ".vscode" / "extensions" / "saoudrizwan.claude-dev-4.1.28"
        extension.mkdir(parents=True)
        (extension / "package.json").write_text(
            json.dumps(
                {
                    "name": "claude-dev",
                    "version": "4.1.28",
                    "contributes": {"configuration": {"properties": {}}},
                }
            ),
            encoding="utf-8",
        )
        runtime = self.paths.root / "runtime"
        runtime.mkdir()
        (runtime / ".env").write_text("LITELLM_MASTER_KEY=fixture-secret\n", encoding="utf-8")
        with patch("modeldock.onboarding.Path.home", return_value=home):
            result = configure_cline(RuntimePaths(runtime))
        handoff = Path(result["path"])
        self.assertEqual(result["status"], "manual")
        self.assertTrue(handoff.is_file())
        content = handoff.read_text(encoding="utf-8")
        self.assertNotIn("fixture-secret", content)
        self.assertFalse(result["secret_written"])
        self.assertEqual(json.loads(content)["model"], "auto")

    def test_json_output_is_pure_and_no_color_is_respected(self):
        with patch("modeldock.cli.ollama_tags", return_value=[{"name": "local"}]):
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(
                    main(
                        [
                            "--runtime-dir",
                            str(self.paths.root),
                            "models",
                            "--local",
                            "--json",
                            "--no-color",
                        ]
                    ),
                    0,
                )
        self.assertNotIn("\033[", output.getvalue())
        self.assertEqual(json.loads(output.getvalue())["models"][0]["id"], "local")

    def test_terminal_tty_color_and_plain_modes(self):
        class FakeTTY(StringIO):
            def isatty(self):
                return True

        colored = FakeTTY()
        Terminal(stream=colored).table(["Name", "Status"], [["model", "OK"]])
        self.assertIn("\033[", colored.getvalue())
        plain = FakeTTY()
        Terminal(stream=plain, no_color=True).table(["Name", "Status"], [["model", "OK"]])
        self.assertNotIn("\033[", plain.getvalue())

    def test_cli_eval_benchmark_reports_aggregates(self):
        output = StringIO()
        with patch(
            "modeldock.cli._model_test",
            side_effect=[
                {"model": "auto", "ok": True, "latency_ms": 10.0},
                {"model": "auto", "ok": True, "latency_ms": 20.0},
                {"model": "auto", "ok": True, "latency_ms": 30.0},
            ],
        ) as model_test, redirect_stdout(output):
            self.assertEqual(
                main(
                    [
                        "--runtime-dir",
                        str(self.paths.root),
                        "--json",
                        "eval",
                        "auto",
                        "--samples",
                        "3",
                        "--keep-alive",
                        "30m",
                    ]
                ),
                0,
            )
        result = json.loads(output.getvalue())
        self.assertEqual(result["warm"]["sample_count"], 3)
        self.assertEqual(result["warm"]["p95_ms"], 30.0)
        self.assertEqual(result["prewarm_impact"]["status"], "not_measured")
        self.assertEqual(model_test.call_args.args[-1], "30m")

    def test_catalog_sync_preserves_client_config_and_is_idempotent(self):
        opencode_path = self.paths.root / "opencode.json"
        hermes_path = self.paths.root / "hermes.yaml"
        opencode_path.write_text(
            json.dumps(
                {
                    "skills": {"keep": True},
                    "provider": {
                        "other": {"api": "https://example.invalid/v1"},
                        "litellm": {
                            "api": "http://localhost:4000/v1",
                            "models": {"auto": {"name": "LiteLLM auto"}},
                        },
                    },
                    "model": "litellm/auto",
                }
            ),
            encoding="utf-8",
        )
        hermes_path.write_text(
            "model:\n  default: auto\n  provider: custom:ModelDock\n"
            "mcp:\n  servers:\n    - name: keep\n",
            encoding="utf-8",
        )
        catalog = [
            {"id": "auto", "owned_by": "gateway"},
            {"id": "openai/gpt", "owned_by": "openai"},
        ]
        with patch("modeldock.cli.lite_models", return_value=catalog):
            self.assertEqual(
                main(
                    [
                        "--runtime-dir",
                        str(self.paths.root),
                        "--json",
                        "catalog",
                        "sync",
                        "--client",
                        "all",
                        "--opencode-path",
                        str(opencode_path),
                        "--hermes-path",
                        str(hermes_path),
                    ]
                ),
                0,
            )
        first_opencode = json.loads(opencode_path.read_text(encoding="utf-8"))
        self.assertTrue(first_opencode["skills"]["keep"])
        self.assertEqual(first_opencode["provider"]["other"]["api"], "https://example.invalid/v1")
        self.assertIn("openai/gpt", first_opencode["provider"]["litellm"]["models"])
        import yaml

        first_hermes = yaml.safe_load(hermes_path.read_text(encoding="utf-8"))
        self.assertEqual(first_hermes["mcp"]["servers"][0]["name"], "keep")
        self.assertIn("openai/gpt", first_hermes["custom_providers"][0]["models"])
        opencode_before = opencode_path.read_bytes()
        hermes_before = hermes_path.read_bytes()
        with patch("modeldock.cli.lite_models", return_value=catalog):
            self.assertEqual(
                main(
                    [
                        "--runtime-dir",
                        str(self.paths.root),
                        "catalog",
                        "sync",
                        "--client",
                        "all",
                        "--opencode-path",
                        str(opencode_path),
                        "--hermes-path",
                        str(hermes_path),
                    ]
                ),
                0,
            )
        self.assertEqual(opencode_path.read_bytes(), opencode_before)
        self.assertEqual(hermes_path.read_bytes(), hermes_before)

    def test_catalog_sync_dry_run_and_conflict_refuse_writes(self):
        opencode_path = self.paths.root / "opencode.json"
        opencode_path.write_text(
            json.dumps(
                {
                    "provider": {
                        "litellm": {
                            "models": {"openai/gpt": "not-an-object"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        with patch("modeldock.cli.lite_models", return_value=[{"id": "openai/gpt"}]):
            self.assertEqual(
                main(
                    [
                        "--runtime-dir",
                        str(self.paths.root),
                        "catalog",
                        "sync",
                        "--client",
                        "opencode",
                        "--opencode-path",
                        str(opencode_path),
                        "--dry-run",
                    ]
                ),
                2,
            )
        self.assertEqual(json.loads(opencode_path.read_text(encoding="utf-8"))["provider"]["litellm"]["models"]["openai/gpt"], "not-an-object")

    def test_catalog_sync_auth_failure_is_safe(self):
        with patch("modeldock.cli.lite_models", side_effect=ModelDockError("LiteLLM master key is not configured")):
            self.assertEqual(
                main(
                    [
                        "--runtime-dir",
                        str(self.paths.root),
                        "catalog",
                        "sync",
                        "--dry-run",
                    ]
                ),
                2,
            )


if __name__ == "__main__":
    unittest.main()
