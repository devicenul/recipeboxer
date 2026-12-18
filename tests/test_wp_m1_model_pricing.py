"""Tests for WP-M1: Model ID remediation and pricing table validation.

Asserts that every model referenced by QUALITY_PROFILES, PROFILE_PARAMS, and
default settings is strictly priced in config/pricing.toml so that budget guards
and spend caps operate deterministically across all pipeline stages.
"""

from pathlib import Path
import pytest

from recipeboxer.ai.cost import PriceTable
from recipeboxer.config import (
    DEFAULT_CONSISTENCY_MODEL,
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_FLASH_LITE_MODEL,
    DEFAULT_FLASH_MODEL,
    DEFAULT_PRO_MODEL,
    PROFILE_PARAMS,
    QUALITY_PROFILES,
    Settings,
)
from recipeboxer.models.pipeline import PipelineStartRequest
from recipeboxer.models.session import IngestionConfig


def test_pricing_table_covers_all_quality_profiles():
    """Verify every model in QUALITY_PROFILES for every profile and stage is priced."""
    table = PriceTable.load()

    for profile_name, stage_map in QUALITY_PROFILES.items():
        for stage, model_id in stage_map.items():
            assert table.is_priced(model_id), (
                f"Model '{model_id}' in QUALITY_PROFILES['{profile_name}']['{stage}'] "
                f"is not priced in config/pricing.toml"
            )
            price = table.prices[model_id]
            assert price is not None
            assert price.input_per_mtok >= 0.0
            assert price.output_per_mtok >= 0.0


def test_pricing_table_covers_all_defaults():
    """Verify all default model constants and field defaults are priced."""
    table = PriceTable.load()

    defaults = [
        DEFAULT_FLASH_MODEL,
        DEFAULT_FLASH_LITE_MODEL,
        DEFAULT_PRO_MODEL,
        DEFAULT_CONSISTENCY_MODEL,
        DEFAULT_EMBEDDING_MODEL,
        Settings().default_model,
        Settings().embedding_model,
        PipelineStartRequest(scans_dir="tests/fixtures").model,
        IngestionConfig().model,
    ]

    for model_id in defaults:
        assert model_id is not None
        assert table.is_priced(model_id), (
            f"Default model '{model_id}' is not priced in config/pricing.toml"
        )


def test_pricing_table_covers_profile_params_models():
    """Verify any model referenced in PROFILE_PARAMS is priced."""
    table = PriceTable.load()

    for profile_name, params in PROFILE_PARAMS.items():
        if "other_model" in params:
            model_id = params["other_model"]
            assert table.is_priced(model_id), (
                f"Model '{model_id}' in PROFILE_PARAMS['{profile_name}']['other_model'] "
                f"is not priced in config/pricing.toml"
            )


def test_quality_profile_stage_mappings():
    """Verify explicit stage-to-model assignments per WP-M1 specification."""
    # Economy: all stages gemini-3.5-flash-lite except TRANSCRIBE/STRUCTURE gemini-4-hydrogen
    econ = QUALITY_PROFILES["economy"]
    assert econ["TRANSCRIBE"] == "gemini-4-hydrogen"
    assert econ["STRUCTURE"] == "gemini-4-hydrogen"
    assert econ["FINGERPRINT"] == "gemini-3.5-flash-lite"
    assert econ["SET_VERIFY"] == "gemini-3.5-flash-lite"
    assert econ["GROUNDING"] == "gemini-3.5-flash-lite"
    assert econ["REPAIR"] == "gemini-3.5-flash-lite"
    assert econ["JUDGE"] == "gemini-3.5-flash-lite"
    assert econ["MODALITY"] == "gemini-3.5-flash-lite"

    # Balanced: gemini-4-hydrogen for all SUT stages, JUDGE gemini-4-neon
    bal = QUALITY_PROFILES["balanced"]
    assert bal["FINGERPRINT"] == "gemini-4-hydrogen"
    assert bal["SET_VERIFY"] == "gemini-4-hydrogen"
    assert bal["TRANSCRIBE"] == "gemini-4-hydrogen"
    assert bal["STRUCTURE"] == "gemini-4-hydrogen"
    assert bal["GROUNDING"] == "gemini-4-hydrogen"
    assert bal["REPAIR"] == "gemini-4-hydrogen"
    assert bal["MODALITY"] == "gemini-4-hydrogen"
    assert bal["JUDGE"] == "gemini-4-neon"

    # Best: FINGERPRINT gemini-4-hydrogen, SET_VERIFY/TRANSCRIBE/STRUCTURE/GROUNDING/REPAIR/JUDGE gemini-4-neon
    best = QUALITY_PROFILES["best"]
    assert best["FINGERPRINT"] == "gemini-4-hydrogen"
    assert best["SET_VERIFY"] == "gemini-4-neon"
    assert best["TRANSCRIBE"] == "gemini-4-neon"
    assert best["STRUCTURE"] == "gemini-4-neon"
    assert best["GROUNDING"] == "gemini-4-neon"
    assert best["REPAIR"] == "gemini-4-neon"
    assert best["JUDGE"] == "gemini-4-neon"


def test_pricing_table_gemini4_and_legacy_models_with_batch_discount(tmp_path: Path):
    """Verify Gemini 4 defaults, legacy Gemini 3 entries, and batch_discount pricing."""
    assert DEFAULT_FLASH_MODEL == "gemini-4-hydrogen"
    assert DEFAULT_PRO_MODEL == "gemini-4-neon"

    table = PriceTable.load()

    for model_id in (
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-3.8-flash",
        "gemini-3.1-pro-preview",
    ):
        assert table.is_priced(model_id), f"Expected '{model_id}' to be priced"
        price = table.prices[model_id]
        assert price.batch_discount == pytest.approx(0.5)
        cost = table.cost_usd(model_id, input_tokens=1_000_000, output_tokens=1_000_000, thinking_tokens=1_000_000)
        assert cost is not None and cost > 0

    hydrogen = table.prices["gemini-4-hydrogen"]
    assert hydrogen.input_per_mtok == pytest.approx(1.50)
    assert hydrogen.output_per_mtok == pytest.approx(7.50)
    assert hydrogen.thinking_per_mtok == pytest.approx(7.50)
    assert hydrogen.verified_on == "2026-12-17"

    neon = table.prices["gemini-4-neon"]
    assert neon.input_per_mtok == pytest.approx(3.00)
    assert neon.output_per_mtok == pytest.approx(15.00)
    assert neon.thinking_per_mtok == pytest.approx(15.00)
    assert neon.verified_on == "2026-12-17"

    # Custom TOML with explicit vs omitted batch_discount
    custom_toml = tmp_path / "batch_pricing.toml"
    custom_toml.write_text(
        """
["custom-with-discount"]
input_per_mtok = 2.0
output_per_mtok = 10.0
batch_discount = 0.4

["custom-default-discount"]
input_per_mtok = 1.0
output_per_mtok = 5.0
""",
        encoding="utf-8",
    )
    custom_table = PriceTable.load(custom_toml)
    assert custom_table.prices["custom-with-discount"].batch_discount == pytest.approx(0.4)
    assert custom_table.prices["custom-default-discount"].batch_discount == pytest.approx(0.5)


def test_self_consistency_other_model_balanced():
    """Verify self-consistency other model for balanced is gemini-3.6-flash."""
    assert DEFAULT_CONSISTENCY_MODEL == "gemini-3.6-flash"
    assert PROFILE_PARAMS["balanced"].get("other_model") == "gemini-3.6-flash"


def test_embedding_default_model():
    """Verify embedding default model is gemini-embedding-2."""
    assert DEFAULT_EMBEDDING_MODEL == "gemini-embedding-2"
    assert Settings().embedding_model == "gemini-embedding-2"


def test_no_unpriced_or_nonexistent_models_in_profiles():
    """Verify that unpriced or nonexistent models are not present in QUALITY_PROFILES or defaults."""
    forbidden = ["gemini-3.7-flash", "gemini-3.7-pro", "gemini-2.5-pro", "gemini-embedding-001"]

    for profile_name, stage_map in QUALITY_PROFILES.items():
        for stage, model_id in stage_map.items():
            assert model_id not in forbidden, (
                f"Forbidden model '{model_id}' found in QUALITY_PROFILES['{profile_name}']['{stage}']"
            )

    settings = Settings()
    assert settings.default_model not in forbidden
    assert settings.embedding_model not in forbidden
