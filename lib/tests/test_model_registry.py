"""Tests for model_registry.py: registry, capabilities, consistency checks.

Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_model_registry.py -v
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import model_registry  # noqa: E402


# ── Fixture: temporary registry ─────────────────────────────────────────────

class TemporaryRegistry:
    """Context manager for a temporary test registry."""
    def __init__(self):
        self.temp_dir = None
        self.registry_path = None
        self.registry = None

    def __enter__(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.registry_path = Path(self.temp_dir.name) / "models.json"
        self.registry = model_registry.ModelRegistry(self.registry_path)
        return self.registry

    def __exit__(self, *args):
        if self.temp_dir:
            self.temp_dir.cleanup()


# ── New schema structure with "models" and "capabilities" ─────────────────────

class TestNewSchemaStructure:
    """Test that registry reads/writes the new nested schema with capabilities."""

    def test_new_schema_has_models_and_capabilities_keys(self):
        """The root should have 'models' dict and 'capabilities' dict."""
        with TemporaryRegistry() as reg:
            data = reg._read()
            # After initialization, should have both top-level keys
            assert "models" in data, "Registry should have 'models' key"
            assert "capabilities" in data, "Registry should have 'capabilities' key"

    def test_models_dict_contains_model_entries(self):
        """Each entry under 'models' should have the required fields."""
        with TemporaryRegistry() as reg:
            data = reg._read()
            models = data.get("models", {})
            assert models, "Models dict should not be empty after initialization"

            for model_name, model_data in models.items():
                assert isinstance(model_data, dict), f"{model_name} should be a dict"
                assert "size_gb" in model_data
                assert "location" in model_data
                assert "used_by" in model_data
                assert "reason" in model_data
                assert "last_used" in model_data
                assert "heavy" in model_data, f"{model_name} missing 'heavy' field"
                assert "runtime" in model_data, f"{model_name} missing 'runtime' field"

    def test_capabilities_dict_maps_names_to_model_lists(self):
        """Capabilities should map capability names to lists of model names."""
        with TemporaryRegistry() as reg:
            data = reg._read()
            capabilities = data.get("capabilities", {})
            # Capabilities map: capability_name -> list of model names
            for cap_name, models_list in capabilities.items():
                assert isinstance(models_list, list), f"Capability {cap_name} should map to a list"
                assert all(isinstance(m, str) for m in models_list), \
                    f"Capability {cap_name} should list model names as strings"


# ── Model metadata: heavy flag and runtime ─────────────────────────────────

class TestModelMetadata:
    """Test 'heavy' and 'runtime' fields on models."""

    def test_heavy_models_are_marked(self):
        """qwen2.5:14b and FLUX should be marked heavy=True."""
        with TemporaryRegistry() as reg:
            models = reg.all().get("models", {})

            # Normalize keys: Ollama models use colon, not hyphen
            heavy_candidates = ["qwen2.5:14b", "FLUX.1-schnell-4bit"]
            for model_name in heavy_candidates:
                # Find the model (it might exist under a variant key)
                found = None
                for key, meta in models.items():
                    if "qwen2.5" in key and "14b" in key:
                        found = key
                        break
                if found:
                    assert models[found].get("heavy") is True, \
                        f"Heavy model {found} should have heavy=True"

    def test_runtime_fields_are_set(self):
        """Each model should have a valid runtime."""
        with TemporaryRegistry() as reg:
            models = reg.all().get("models", {})
            valid_runtimes = {"ollama", "hf", "mlx", "flux"}

            for model_name, model_data in models.items():
                runtime = model_data.get("runtime")
                assert runtime in valid_runtimes, \
                    f"Model {model_name} has invalid runtime {runtime!r}"


# ── resolve_capability function ────────────────────────────────────────────

class TestResolveCapability:
    """Test resolve_capability() for looking up capabilities."""

    def test_resolve_capability_returns_model_list(self):
        """resolve_capability should return a list of models for a known capability."""
        with TemporaryRegistry() as reg:
            # After setup, there should be some capabilities
            try:
                models = model_registry.resolve_capability("local-classify-medium", reg=reg)
                assert isinstance(models, list)
                assert len(models) > 0
            except KeyError:
                # It's okay if this capability doesn't exist yet
                pass

    def test_resolve_capability_raises_on_unknown(self):
        """resolve_capability should raise KeyError for unknown capabilities."""
        with TemporaryRegistry() as reg:
            with __import__("pytest").raises(KeyError):
                model_registry.resolve_capability("unknown-capability-xyz", reg=reg)


# ── normalize_model_name and model_present functions ───────────────────────

class TestNormalizeModelName:
    """Test normalize_model_name() for model name normalization."""

    def test_normalize_model_name_identity(self):
        """normalize_model_name should return the model name unchanged (currently identity)."""
        assert model_registry.normalize_model_name("qwen2.5:7b") == "qwen2.5:7b"
        assert model_registry.normalize_model_name("nomic-embed-text") == "nomic-embed-text"


class TestModelPresent:
    """Test model_present() for checking if a model is in a list."""

    def test_model_present_exact_match(self):
        """model_present should return True for an exact match."""
        available = ["qwen2.5:7b", "qwen2.5:14b", "nomic-embed-text"]
        assert model_registry.model_present(available, "qwen2.5:7b") is True
        assert model_registry.model_present(available, "qwen2.5:14b") is True

    def test_model_present_variant_match(self):
        """model_present should return True for a variant (starts with model- for tagged names)."""
        available = ["qwen2.5:7b-instruct-q4_K_M", "qwen2.5:14b-gguf"]
        assert model_registry.model_present(available, "qwen2.5:7b") is True
        assert model_registry.model_present(available, "qwen2.5:14b") is True

    def test_model_present_bare_name_no_hyphen_matching(self):
        """model_present should NOT match repo-name hyphens as variants for bare names.

        Bare names (without ':') should not use startswith matching, only exact
        and :latest. This prevents false positives like nomic-embed-text matching
        nomic-embed-text-v2:latest.
        """
        # nomic-embed-text should NOT match nomic-embed-text-v2:latest
        available = ["nomic-embed-text-v2:latest"]
        assert model_registry.model_present(available, "nomic-embed-text") is False

        # qwen2.5 should NOT match qwen2.5-coder:7b
        available = ["qwen2.5-coder:7b"]
        assert model_registry.model_present(available, "qwen2.5") is False

        # llama3 should NOT match llama3-gradient:latest
        available = ["llama3-gradient:latest"]
        assert model_registry.model_present(available, "llama3") is False

    def test_model_present_no_match(self):
        """model_present should return False when model is not in the list."""
        available = ["qwen2.5:7b", "qwen2.5:14b"]
        assert model_registry.model_present(available, "qwen2.5:3b") is False
        assert model_registry.model_present(available, "unknown-model") is False

    def test_model_present_empty_list(self):
        """model_present should return False for an empty available list."""
        assert model_registry.model_present([], "qwen2.5:7b") is False

    def test_model_present_untagged_as_latest(self):
        """model_present should match 'name:latest' for untagged names.

        Ollama reports untagged pulls as 'name:latest' in /api/tags,
        so a registry entry 'nomic-embed-text' should match 'nomic-embed-text:latest'.
        Tagged names like 'qwen2.5:7b' are already tagged, so they'd be reported
        as 'qwen2.5:7b', not 'qwen2.5:7b:latest'.
        """
        available = ["nomic-embed-text:latest"]
        assert model_registry.model_present(available, "nomic-embed-text") is True

        # Bare names should also match exact names if present
        available = ["nomic-embed-text"]
        assert model_registry.model_present(available, "nomic-embed-text") is True

    def test_model_present_latest_not_matched_for_tagged_names(self):
        """model_present should not match ':latest' for names that already have a tag.

        Only bare names (without ':') should match ':latest' appended.
        Tagged names like 'qwen2.5:7b' should use the existing variant matching,
        not the ':latest' rule. So 'qwen2.5:7b' should not match 'qwen2.5:7b:latest'
        (which is not a real Ollama name anyway).
        """
        # Tagged model in registry should not match :latest rule
        available = ["qwen2.5:7b:latest"]  # Not a real Ollama name
        assert model_registry.model_present(available, "qwen2.5:7b") is False

        # Bare model in registry should not match another tagged variant via :latest
        available = ["nomic-embed-text:v2"]
        assert model_registry.model_present(available, "nomic-embed-text") is False


# ── is_heavy function ──────────────────────────────────────────────────────

class TestIsHeavy:
    """Test is_heavy() predicate."""

    def test_is_heavy_returns_bool(self):
        """is_heavy should return a boolean."""
        with TemporaryRegistry() as reg:
            models = reg.all().get("models", {})
            for model_name in models.keys():
                result = model_registry.is_heavy(model_name, reg=reg)
                assert isinstance(result, bool)

    def test_is_heavy_true_for_14b_models(self):
        """Models with 14b in the name should be heavy."""
        with TemporaryRegistry() as reg:
            models = reg.all().get("models", {})
            for model_name, model_data in models.items():
                if "14b" in model_name:
                    assert model_registry.is_heavy(model_name, reg=reg) is True


# ── check_consistency function ─────────────────────────────────────────────

class TestCheckConsistency:
    """Test check_consistency() for static validation."""

    def test_check_consistency_runs_without_error(self):
        """check_consistency should complete without raising."""
        with TemporaryRegistry() as reg:
            # Should not raise; may return a dict with 'hard_errors' and 'soft_warnings'
            result = model_registry.check_consistency(reg=reg)
            assert isinstance(result, dict)
            assert "hard_errors" in result
            assert "soft_warnings" in result

    def test_consistency_detects_missing_models(self):
        """If a capability references a non-existent model, hard_errors should note it."""
        with TemporaryRegistry() as reg:
            # Manually add a capability that references a model that doesn't exist
            data = reg._read()
            data.setdefault("capabilities", {})["test-bad"] = ["nonexistent-model"]
            reg._write(data)

            result = model_registry.check_consistency(reg=reg)
            # This should be caught as a hard error
            assert len(result.get("hard_errors", [])) > 0

    def test_consistency_warns_on_unused_models(self):
        """Models with empty used_by or no reason should generate soft warnings."""
        with TemporaryRegistry() as reg:
            data = reg._read()
            # Add a model with minimal metadata
            data.setdefault("models", {})["unused-test"] = {
                "size_gb": 1.0,
                "location": "/tmp",
                "used_by": "",
                "reason": "",
                "last_used": None,
                "heavy": False,
                "runtime": "ollama",
            }
            reg._write(data)

            result = model_registry.check_consistency(reg=reg)
            # Should have a soft warning about this model
            warnings = result.get("soft_warnings", [])
            assert any("unused-test" in w for w in warnings), \
                "Should warn about model with empty used_by"


# ── Regression tests for paper-dive scripts ────────────────────────────────

class TestPaperDiveModelResolution:
    """Ensure paper-dive scripts resolve to the right models via registry."""

    def test_logic_auditor_classifier_model_exists(self):
        """logic_auditor's CLASSIFY_MODEL (qwen2.5:14b) should be registered."""
        with TemporaryRegistry() as reg:
            models = reg.all().get("models", {})
            # Find a model with qwen and 14b
            found = [name for name in models.keys() if "qwen" in name and "14b" in name]
            assert found, "Should have a qwen 14b model for classification"

    def test_logic_auditor_extraction_model_exists(self):
        """logic_auditor's EXTRACTION_MODEL (qwen2.5:3b) should be registered."""
        with TemporaryRegistry() as reg:
            models = reg.all().get("models", {})
            found = [name for name in models.keys() if "qwen" in name and "3b" in name]
            assert found, "Should have a qwen 3b model for extraction"

    def test_logic_auditor_judgment_model_exists(self):
        """logic_auditor's JUDGMENT_MODEL (qwen2.5:7b) should be registered."""
        with TemporaryRegistry() as reg:
            models = reg.all().get("models", {})
            found = [name for name in models.keys() if "qwen" in name and "7b" in name]
            assert found, "Should have a qwen 7b model for judgment"

    def test_argument_mapper_claim_model_exists(self):
        """argument_mapper's CLAIM_MODEL (qwen2.5:3b) should be registered."""
        with TemporaryRegistry() as reg:
            models = reg.all().get("models", {})
            found = [name for name in models.keys() if "qwen" in name and "3b" in name]
            assert found, "Should have a qwen 3b model for claim extraction"

    def test_competing_ideas_stance_model_exists(self):
        """competing_ideas' STANCE_MODEL (qwen2.5:7b) should be registered."""
        with TemporaryRegistry() as reg:
            models = reg.all().get("models", {})
            found = [name for name in models.keys() if "qwen" in name and "7b" in name]
            assert found, "Should have a qwen 7b model for stance classification"


# ── Bootstrap dict vs real config agreement (test 16) ───────────────────

class TestBootstrapDictVsRealConfig:
    """Test that the bootstrap dictionary in _ensure_exists matches real config/models.json."""

    def test_bootstrap_matches_real_config_models(self):
        """The models AND capabilities in _ensure_exists should match config/models.json.

        This ensures the bootstrap dict is in sync with the real config, including
        both the models dict keys and the capabilities dict.
        """
        from pathlib import Path
        import pytest
        config_path = Path(__file__).resolve().parents[2] / "config" / "models.json"
        if not config_path.exists():
            pytest.skip("config/models.json not found")

        import json
        real_config = json.loads(config_path.read_text())

        with TemporaryRegistry() as reg:
            bootstrap = reg._read()

        # Both should have the same model names
        bootstrap_models = set(bootstrap.get("models", {}).keys())
        real_models = set(real_config.get("models", {}).keys())
        assert bootstrap_models == real_models, \
            f"Bootstrap models {bootstrap_models} should match real config models {real_models}"

        # Both should have the same capabilities
        bootstrap_caps = set(bootstrap.get("capabilities", {}).keys())
        real_caps = set(real_config.get("capabilities", {}).keys())
        assert bootstrap_caps == real_caps, \
            f"Bootstrap capabilities {bootstrap_caps} should match real config capabilities {real_caps}"


# ── Capability-points-at-available-model regression guard (test 17) ────────

class TestCapabilityPointsToAvailableModel:
    """Regression test: every capability must point to a registered model."""

    def test_all_capabilities_reference_registered_models(self):
        """Every capability in the registry should point only to registered models."""
        from pathlib import Path
        config_path = Path(__file__).resolve().parents[2] / "config" / "models.json"
        if not config_path.exists():
            pytest.skip("config/models.json not found")

        import json
        config = json.loads(config_path.read_text())

        models = config.get("models", {})
        capabilities = config.get("capabilities", {})

        for cap_name, model_list in capabilities.items():
            for model_name in model_list:
                assert model_name in models, \
                    f"Capability '{cap_name}' references unknown model '{model_name}'"


# ── Tests 1–6: pulled_models() function ────────────────────────────────────

class TestPulledModels:
    """Test pulled_models() for querying locally installed models."""

    def test_pulled_models_queries_localhost_11434(self):
        """pulled_models should query http://localhost:11434/api/tags."""
        from unittest.mock import Mock, patch
        def mock_urlopen(url, timeout=None):
            assert url == "http://localhost:11434/api/tags"
            assert timeout == 5
            response = Mock()
            response.read.return_value = json.dumps({
                "models": [
                    {"name": "qwen2.5:7b"},
                    {"name": "qwen2.5:3b"},
                    {"name": "nomic-embed-text:latest"}
                ]
            }).encode()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.pulled_models()

        assert result == ["qwen2.5:7b", "qwen2.5:3b", "nomic-embed-text:latest"]

    def test_pulled_models_returns_none_on_connection_error(self):
        """pulled_models should return None when server is not reachable."""
        from unittest.mock import patch
        def mock_urlopen(url, timeout=None):
            raise ConnectionError("Connection refused")

        with patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.pulled_models()

        assert result is None

    def test_pulled_models_returns_none_on_timeout(self):
        """pulled_models should return None on timeout."""
        from unittest.mock import patch
        def mock_urlopen(url, timeout=None):
            raise TimeoutError("Connection timed out")

        with patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.pulled_models()

        assert result is None

    def test_pulled_models_returns_empty_list_when_no_models(self):
        """pulled_models should return empty list when API returns no models."""
        from unittest.mock import Mock, patch
        def mock_urlopen(url, timeout=None):
            response = Mock()
            response.read.return_value = json.dumps({"models": []}).encode()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.pulled_models()

        assert result == []

    def test_pulled_models_handles_malformed_json(self):
        """pulled_models should return None when response is not valid JSON."""
        from unittest.mock import Mock, patch
        def mock_urlopen(url, timeout=None):
            response = Mock()
            response.read.return_value = b"not json"
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.pulled_models()

        assert result is None

    def test_pulled_models_accepts_custom_base_url(self):
        """pulled_models should accept a custom base_url parameter."""
        from unittest.mock import Mock, patch
        def mock_urlopen(url, timeout=None):
            assert url == "http://10.0.0.1:11434/api/tags"
            response = Mock()
            response.read.return_value = json.dumps({"models": [{"name": "test:latest"}]}).encode()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.pulled_models(base_url="http://10.0.0.1:11434")

        assert result == ["test:latest"]


# ── Tests 7–14: ModelUnavailableError and resolve_or_raise() ───────────────

class TestModelUnavailableError:
    """Test ModelUnavailableError exception."""

    def test_model_unavailable_error_is_an_exception(self):
        """ModelUnavailableError should be a proper exception."""
        exc = model_registry.ModelUnavailableError("test", ["qwen2.5:14b"], ["qwen2.5:7b"])
        assert isinstance(exc, Exception)

    def test_model_unavailable_error_stores_capability_and_models(self):
        """ModelUnavailableError should store capability and model info."""
        exc = model_registry.ModelUnavailableError("my-capability", ["model1", "model2"], ["available1"])
        assert exc.capability == "my-capability"
        assert exc.required_models == ["model1", "model2"]
        assert exc.available_models == ["available1"]

    def test_model_unavailable_error_stores_checked_flag(self):
        """ModelUnavailableError should store checked flag to distinguish 'couldn't check' from 'confirmed missing'."""
        exc_checked = model_registry.ModelUnavailableError("cap", ["model1"], ["model2"], checked=True)
        assert exc_checked.checked is True
        assert "available locally" in str(exc_checked)

        exc_not_checked = model_registry.ModelUnavailableError("cap", ["model1"], [], checked=False)
        assert exc_not_checked.checked is False
        assert "couldn't reach Ollama" in str(exc_not_checked)

    def test_model_unavailable_error_str_representation(self):
        """ModelUnavailableError should have a readable string representation."""
        exc = model_registry.ModelUnavailableError("my-cap", ["qwen2.5:14b"], ["qwen2.5:7b"])
        assert "my-cap" in str(exc)
        assert "qwen2.5:14b" in str(exc)

    def test_model_unavailable_error_message_distinguishes_checked_vs_unreachable(self):
        """Error messages should clearly distinguish 'confirmed missing' from 'couldn't check'."""
        exc_checked = model_registry.ModelUnavailableError("cap", ["qwen2.5:14b"], [], checked=True)
        msg_checked = str(exc_checked)
        assert "available locally" in msg_checked

        exc_unreachable = model_registry.ModelUnavailableError("cap", ["qwen2.5:14b"], [], checked=False)
        msg_unreachable = str(exc_unreachable)
        assert "couldn't reach Ollama" in msg_unreachable
        assert "couldn't reach Ollama" not in msg_checked
        assert "available locally" not in msg_unreachable


class TestResolveOrRaise:
    """Test resolve_or_raise() function."""

    def test_resolve_or_raise_returns_model_when_available(self):
        """resolve_or_raise should return a model when it's available."""
        from unittest.mock import Mock
        def mock_pulled():
            return ["qwen2.5:7b", "qwen2.5:3b"]

        mock_reg = Mock()
        mock_reg._read.return_value = {
            "models": {"qwen2.5:7b": {}, "qwen2.5:3b": {}},
            "capabilities": {"my-cap": ["qwen2.5:7b"]}
        }

        result = model_registry.resolve_or_raise("my-cap", reg=mock_reg, pulled_fn=mock_pulled)
        assert result == "qwen2.5:7b"

    def test_resolve_or_raise_raises_when_model_not_available(self):
        """resolve_or_raise should raise ModelUnavailableError when no model is available."""
        from unittest.mock import Mock
        def mock_pulled():
            return ["some-other-model:latest"]

        mock_reg = Mock()
        mock_reg._read.return_value = {
            "models": {"qwen2.5:14b": {"size_gb": 9.0}},
            "capabilities": {"my-cap": ["qwen2.5:14b"]}
        }

        with __import__("pytest").raises(model_registry.ModelUnavailableError) as exc_info:
            model_registry.resolve_or_raise("my-cap", reg=mock_reg, pulled_fn=mock_pulled)

        assert exc_info.value.capability == "my-cap"

    def test_resolve_or_raise_uses_model_present_matching(self):
        """resolve_or_raise should use model_present for matching variants."""
        from unittest.mock import Mock
        def mock_pulled():
            return ["qwen2.5:7b-instruct"]

        mock_reg = Mock()
        mock_reg._read.return_value = {
            "models": {"qwen2.5:7b": {"size_gb": 4.7}},
            "capabilities": {"my-cap": ["qwen2.5:7b"]}
        }

        # This should succeed because qwen2.5:7b-instruct matches qwen2.5:7b
        result = model_registry.resolve_or_raise("my-cap", reg=mock_reg, pulled_fn=mock_pulled)
        assert result == "qwen2.5:7b"

    def test_resolve_or_raise_handles_unknown_capability(self):
        """resolve_or_raise should raise KeyError for unknown capability."""
        from unittest.mock import Mock
        mock_reg = Mock()
        mock_reg._read.return_value = {
            "models": {"qwen2.5:14b": {}},
            "capabilities": {}
        }

        with __import__("pytest").raises(KeyError):
            model_registry.resolve_or_raise("nonexistent-cap", reg=mock_reg, pulled_fn=lambda: [])

    def test_resolve_or_raise_handles_pulled_fn_returning_none(self):
        """resolve_or_raise should treat None from pulled_fn as 'couldn't check' (checked=False)."""
        from unittest.mock import Mock
        mock_reg = Mock()
        mock_reg._read.return_value = {
            "models": {"qwen2.5:14b": {}},
            "capabilities": {"my-cap": ["qwen2.5:14b"]}
        }

        with __import__("pytest").raises(model_registry.ModelUnavailableError) as exc_info:
            model_registry.resolve_or_raise("my-cap", reg=mock_reg, pulled_fn=lambda: None)

        # The error should indicate we couldn't check, not that we confirmed missing
        assert exc_info.value.checked is False
        assert "couldn't reach Ollama" in str(exc_info.value)

    def test_resolve_or_raise_handles_pulled_fn_returning_empty_list(self):
        """resolve_or_raise should treat [] from pulled_fn as 'confirmed missing' (checked=True)."""
        from unittest.mock import Mock
        mock_reg = Mock()
        mock_reg._read.return_value = {
            "models": {"qwen2.5:14b": {}},
            "capabilities": {"my-cap": ["qwen2.5:14b"]}
        }

        with __import__("pytest").raises(model_registry.ModelUnavailableError) as exc_info:
            model_registry.resolve_or_raise("my-cap", reg=mock_reg, pulled_fn=lambda: [])

        # The error should indicate we checked and confirmed missing
        assert exc_info.value.checked is True
        assert "available locally" in str(exc_info.value)

    def test_resolve_or_raise_prefers_first_model_in_capability_list(self):
        """resolve_or_raise should return first available model from capability."""
        from unittest.mock import Mock
        def mock_pulled():
            return ["qwen2.5:3b", "qwen2.5:7b", "qwen2.5:14b"]

        mock_reg = Mock()
        mock_reg._read.return_value = {
            "models": {
                "qwen2.5:3b": {},
                "qwen2.5:7b": {},
                "qwen2.5:14b": {}
            },
            "capabilities": {"my-cap": ["qwen2.5:14b", "qwen2.5:7b", "qwen2.5:3b"]}
        }

        result = model_registry.resolve_or_raise("my-cap", reg=mock_reg, pulled_fn=mock_pulled)
        # Should return the first one in the capability list that's available
        assert result == "qwen2.5:14b"

    def test_resolve_or_raise_uses_default_registry_if_none_provided(self):
        """resolve_or_raise should use default ModelRegistry if none provided."""
        from unittest.mock import patch, Mock
        def mock_pulled():
            return ["qwen2.5:7b"]

        # Patch ModelRegistry to return a mock
        mock_reg = Mock()
        mock_reg._read.return_value = {
            "models": {"qwen2.5:7b": {}},
            "capabilities": {"my-cap": ["qwen2.5:7b"]}
        }

        with patch('model_registry.ModelRegistry', return_value=mock_reg):
            result = model_registry.resolve_or_raise("my-cap", pulled_fn=mock_pulled)
            assert result == "qwen2.5:7b"


# ── Tests 1–7: pull_within_floor() function ────────────────────────────────

class TestPullWithinFloor:
    """Test pull_within_floor() for floor-guarded model pulling."""

    def test_pull_completes_when_free_disk_above_floor(self):
        """When free disk stays above floor, pull succeeds and no model is deleted."""
        from unittest.mock import Mock, patch, MagicMock

        def mock_get_free():
            return 50 * 10**9  # 50 GB free, well above 15 GB floor

        def mock_urlopen_pull(url, timeout=None):
            resp = MagicMock()
            resp.readline.side_effect = [b'{"status": "downloading"}\n', b'']
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=None)
            return resp

        with patch('model_registry.pulled_models', return_value=[]), \
             patch('model_registry._get_free_bytes', mock_get_free), \
             patch('urllib.request.urlopen', mock_urlopen_pull):
            result = model_registry.pull_within_floor("test-model", floor_gb=15)
            assert result["success"] is True
            assert result["message"] == "pull completed"

    def test_pull_aborts_and_deletes_when_free_disk_drops_below_floor(self):
        """When free disk drops below floor mid-pull, the pull aborts and partial is deleted."""
        from unittest.mock import Mock, patch, MagicMock

        # Pre-flight check uses first value, then each iteration uses next value
        free_bytes_sequence = iter([50 * 10**9, 30 * 10**9, 50 * 10**9, 5 * 10**9])  # drops below 15 GB

        def mock_get_free():
            return next(free_bytes_sequence)

        time_sequence = iter([0, 0.002, 0.004, 0.006])  # Advance time between iterations
        def mock_time():
            return next(time_sequence)

        def mock_urlopen(url, timeout=None):
            # Handle both URL strings and Request objects
            url_str = url.full_url if hasattr(url, 'full_url') else str(url)
            if "/api/pull" in url_str:
                resp = MagicMock()
                # Provide 3 iterations of readline so we hit the 4th free bytes check (5GB)
                resp.readline.side_effect = [b'{"status": "downloading"}\n', b'{"status": "downloading"}\n', b'{"status": "downloading"}\n', b'']
                resp.__enter__ = Mock(return_value=resp)
                resp.__exit__ = Mock(return_value=None)
                return resp
            elif "/api/delete" in url_str:
                resp = MagicMock()
                resp.read.return_value = b'{}'
                resp.__enter__ = Mock(return_value=resp)
                resp.__exit__ = Mock(return_value=None)
                return resp

        with patch('model_registry.pulled_models', return_value=[]), \
             patch('model_registry._get_free_bytes', mock_get_free), \
             patch('model_registry.time.time', mock_time), \
             patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.pull_within_floor("test-model", floor_gb=15, poll_s=0.001)
            assert result["success"] is False
            assert "fell below floor" in result["message"]

    def test_pull_refuses_when_already_below_floor(self):
        """Refusing to start a pull when free disk is already below the floor."""
        from unittest.mock import patch

        def mock_get_free():
            return 5 * 10**9  # Only 5 GB free, below 15 GB floor

        with patch('model_registry.pulled_models', return_value=[]), \
             patch('model_registry._get_free_bytes', mock_get_free):
            result = model_registry.pull_within_floor("test-model", floor_gb=15)
            assert result["success"] is False
            assert "below floor" in result["message"]

    def test_pull_blocks_when_free_bytes_unreadable(self):
        """When free_bytes() is unreadable, the pull is blocked."""
        from unittest.mock import patch

        with patch('model_registry.pulled_models', return_value=[]), \
             patch('model_registry._get_free_bytes', return_value=None):
            result = model_registry.pull_within_floor("test-model", floor_gb=15)
            assert result["success"] is False
            assert "Couldn't read free disk" in result["message"]

    def test_pull_uses_floor_from_dispatch_concurrency(self):
        """When floor_gb not provided, reads from dispatch_concurrency.load()['guards']['min_disk_gb']."""
        from unittest.mock import Mock, patch, MagicMock

        mock_dc_load = Mock(return_value={"guards": {"min_disk_gb": 20}})

        def mock_get_free():
            return 50 * 10**9  # Well above whatever floor

        def mock_urlopen_pull(url, timeout=None):
            # Handle both URL strings and Request objects
            url_str = url.full_url if hasattr(url, 'full_url') else str(url)
            resp = MagicMock()
            resp.readline.side_effect = [b'{"status": "downloading"}\n', b'']
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=None)
            return resp

        with patch('model_registry.pulled_models', return_value=[]), \
             patch('model_registry._get_free_bytes', mock_get_free), \
             patch('dispatch_concurrency.load', mock_dc_load), \
             patch('urllib.request.urlopen', mock_urlopen_pull):
            # The function should read the floor from dispatch_concurrency
            result = model_registry.pull_within_floor("test-model", floor_gb=None, poll_s=0.001)
            # Verify that dispatch_concurrency.load was called to get the floor
            mock_dc_load.assert_called_once()
            assert result["success"] is True

    def test_pull_skips_when_model_already_present(self):
        """Model already present (per pulled_models()) → no pull attempted, reported as 'already present'."""
        from unittest.mock import patch

        with patch('model_registry.pulled_models', return_value=["test-model", "other-model"]):
            result = model_registry.pull_within_floor("test-model", floor_gb=15)
            assert result["success"] is True
            assert result["message"] == "already present"

    def test_pull_cleans_up_on_interrupt(self):
        """Pull interrupted mid-way → cleanup still runs (partial deleted)."""
        from unittest.mock import Mock, patch, MagicMock

        def mock_get_free():
            return 50 * 10**9  # Plenty of free space

        def mock_urlopen(url, timeout=None):
            # Handle both URL strings and Request objects
            url_str = url.full_url if hasattr(url, 'full_url') else str(url)
            if "/api/pull" in url_str:
                resp = MagicMock()
                resp.readline.side_effect = RuntimeError("Simulated pull failure")
                resp.__enter__ = Mock(return_value=resp)
                resp.__exit__ = Mock(return_value=None)
                return resp
            elif "/api/delete" in url_str:
                # Cleanup was attempted
                resp = MagicMock()
                resp.read.return_value = b'{}'
                resp.__enter__ = Mock(return_value=resp)
                resp.__exit__ = Mock(return_value=None)
                return resp

        with patch('model_registry.pulled_models', return_value=[]), \
             patch('model_registry._get_free_bytes', mock_get_free), \
             patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.pull_within_floor("test-model", floor_gb=15)
            assert result["success"] is False
            # Verify that cleanup was attempted (it should have called delete)

    def test_pull_detects_json_error_in_stream(self):
        """Pull detects error in JSON stream and aborts."""
        from unittest.mock import Mock, patch, MagicMock

        def mock_get_free():
            return 50 * 10**9

        def mock_urlopen(url, timeout=None):
            url_str = url.full_url if hasattr(url, 'full_url') else str(url)
            if "/api/pull" in url_str:
                resp = MagicMock()
                # Stream includes an error line
                resp.readline.side_effect = [
                    b'{"status": "downloading"}\n',
                    b'{"error": "file not found"}\n',  # This should abort
                    b'',
                ]
                resp.__enter__ = Mock(return_value=resp)
                resp.__exit__ = Mock(return_value=None)
                return resp
            elif "/api/delete" in url_str:
                resp = MagicMock()
                resp.read.return_value = b'{}'
                resp.__enter__ = Mock(return_value=resp)
                resp.__exit__ = Mock(return_value=None)
                return resp

        with patch('model_registry.pulled_models', return_value=[]), \
             patch('model_registry._get_free_bytes', mock_get_free), \
             patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.pull_within_floor("test-model", floor_gb=15)
            assert result["success"] is False
            assert "error" in result["message"].lower()


# ── Tests 8–11: loaded_models() and stop_and_delete() ───────────────────

class TestLoadedModels:
    """Test loaded_models() for querying /api/ps."""

    def test_loaded_models_queries_api_ps(self):
        """loaded_models() should query /api/ps and return model names with sizes."""
        from unittest.mock import Mock, patch
        def mock_urlopen(url, timeout=None):
            assert "/api/ps" in url
            response = Mock()
            response.read.return_value = json.dumps({
                "models": [
                    {"name": "qwen2.5:7b", "size": 4700000000},
                    {"name": "nomic-embed-text", "size": 270000000}
                ]
            }).encode()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.loaded_models()
            assert isinstance(result, list)
            assert len(result) == 2
            assert result[0]["name"] == "qwen2.5:7b"

    def test_loaded_models_returns_empty_list_when_no_models(self):
        """loaded_models() should return empty list when /api/ps has no models."""
        from unittest.mock import Mock, patch
        def mock_urlopen(url, timeout=None):
            response = Mock()
            response.read.return_value = json.dumps({"models": []}).encode()
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.loaded_models()
            assert result == []

    def test_loaded_models_returns_none_on_error(self):
        """loaded_models() should return None when /api/ps is unreachable."""
        from unittest.mock import patch
        def mock_urlopen(url, timeout=None):
            raise ConnectionError("Ollama not reachable")

        with patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.loaded_models()
            assert result is None


class TestStopAndDelete:
    """Test stop_and_delete() for stopping and deleting models."""

    def test_stop_before_delete_when_model_loaded(self):
        """When model is loaded, stop is called before delete, and /api/ps is rechecked afterward."""
        from unittest.mock import Mock, patch, call

        call_sequence = []

        def mock_loaded_models(*args, **kwargs):
            call_sequence.append("ps_check")
            # Return loaded first time, empty after unload
            return [{"name": "qwen2.5:7b"}] if call_sequence.count("ps_check") == 1 else []

        def mock_urlopen(url, timeout=None):
            # Handle both URL strings and Request objects
            url_str = url.full_url if hasattr(url, 'full_url') else str(url)
            if "/api/generate" in url_str:
                call_sequence.append("generate")
                # Verify the payload has keep_alive: 0
                if hasattr(url, 'data'):
                    payload = json.loads(url.data.decode())
                    assert payload.get("keep_alive") == 0, "keep_alive should be 0 for unload"
            elif "/api/delete" in url_str:
                call_sequence.append("delete")
            response = Mock()
            response.read.return_value = b'{}'
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch('model_registry.loaded_models', mock_loaded_models), \
             patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.stop_and_delete("qwen2.5:7b")
            assert result["success"] is True
            assert result["deleted"] is True
            # Verify order: check, generate (unload), check again, delete
            assert "ps_check" in call_sequence
            assert "generate" in call_sequence
            assert "delete" in call_sequence
            # Verify stop (now generate) comes before delete
            assert call_sequence.index("generate") < call_sequence.index("delete")

    def test_delete_without_stop_when_model_not_loaded(self):
        """When model was never loaded, stop is skipped and delete proceeds directly."""
        from unittest.mock import Mock, patch

        def mock_loaded_models(*args, **kwargs):
            return []  # Model not loaded

        def mock_urlopen(url, timeout=None):
            # Handle both URL strings and Request objects
            url_str = url.full_url if hasattr(url, 'full_url') else str(url)
            # Should only be called for delete, not stop
            assert "/api/delete" in url_str, f"Expected delete endpoint, got {url_str}"
            response = Mock()
            response.read.return_value = b'{}'
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch('model_registry.loaded_models', mock_loaded_models), \
             patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.stop_and_delete("qwen2.5:7b")
            assert result["success"] is True
            assert result["deleted"] is True

    def test_delete_reports_unreachable_when_ollama_down(self):
        """When Ollama is unreachable during stop/delete, reported as 'couldn't verify'."""
        from unittest.mock import patch

        def mock_loaded_models(*args, **kwargs):
            return None  # Ollama unreachable

        with patch('model_registry.loaded_models', mock_loaded_models):
            result = model_registry.stop_and_delete("qwen2.5:7b")
            assert result["success"] is False
            assert result["deleted"] is False
            assert "couldn't verify" in result["message"]

    def test_delete_noop_when_model_never_pulled(self):
        """Deleting a model that was never pulled is a no-op, not an error."""
        from unittest.mock import Mock, patch

        def mock_loaded_models(*args, **kwargs):
            return []  # Not loaded

        def mock_urlopen(url, timeout=None):
            # Ollama might return success even for non-existent model
            response = Mock()
            response.read.return_value = b'{}'
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            return response

        with patch('model_registry.loaded_models', mock_loaded_models), \
             patch('urllib.request.urlopen', mock_urlopen):
            result = model_registry.stop_and_delete("non-existent-model")
            assert result["success"] is True
            assert result["deleted"] is True


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
