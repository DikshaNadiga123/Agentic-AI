from dataclasses import replace

import pytest

from app.config import settings
from app.extractor import ExtractorError, HealthLogExtractor
from app.schemas import ExtractionResult


def configure_provider_order(monkeypatch, order: str) -> None:
    monkeypatch.setattr(
        "app.extractor.settings",
        replace(settings, llm_provider_order=order),
    )


def test_extraction_uses_openai_when_gemini_fails(monkeypatch) -> None:
    configure_provider_order(monkeypatch, "gemini,openai,ollama")
    extractor = HealthLogExtractor()
    extractor.openai_api_key = "test-key"
    expected = ExtractionResult(
        interpretation="water",
        items=[
            {
                "type": "WATER",
                "value_low": 6,
                "value_high": 6,
                "unit": "glasses",
                "evidence": "6 glass",
            }
        ],
    )

    def fail_gemini(self, message):
        raise ExtractorError("Gemini returned HTTP 504.")

    def use_openai(self, message):
        assert message == "6 glass paani"
        return expected

    monkeypatch.setattr(HealthLogExtractor, "_extract_with_gemini", fail_gemini)
    monkeypatch.setattr(HealthLogExtractor, "_extract_with_openai", use_openai)

    assert extractor.extract("6 glass paani") == expected


def test_extraction_tries_local_model_without_cloud_fallback_key(monkeypatch) -> None:
    configure_provider_order(monkeypatch, "gemini,openai,ollama")
    extractor = HealthLogExtractor()
    extractor.openai_api_key = None
    expected = ExtractionResult(interpretation="no logs", items=[])

    monkeypatch.setattr(
        HealthLogExtractor,
        "_extract_with_gemini",
        lambda self, message: (_ for _ in ()).throw(ExtractorError("Gemini unavailable.")),
    )
    monkeypatch.setattr(
        HealthLogExtractor,
        "_extract_with_ollama",
        lambda self, message: expected,
    )

    assert extractor.extract("hello") == expected


def test_all_extraction_providers_report_failure(monkeypatch) -> None:
    configure_provider_order(monkeypatch, "gemini,openai,ollama")
    extractor = HealthLogExtractor()
    extractor.openai_api_key = "test-key"

    def fail(self, message):
        raise ExtractorError("provider unavailable")

    monkeypatch.setattr(HealthLogExtractor, "_extract_with_gemini", fail)
    monkeypatch.setattr(HealthLogExtractor, "_extract_with_openai", fail)
    monkeypatch.setattr(HealthLogExtractor, "_extract_with_ollama", fail)

    with pytest.raises(ExtractorError, match="All extraction providers failed") as error:
        extractor.extract("hello")

    assert "Gemini:" in str(error.value)
    assert "OpenAI:" in str(error.value)
    assert "Ollama:" in str(error.value)


def test_summary_uses_openai_when_gemini_fails(monkeypatch) -> None:
    configure_provider_order(monkeypatch, "gemini,openai,ollama")
    extractor = HealthLogExtractor()
    extractor.openai_api_key = "test-key"
    facts = {"days_with_logs": 1, "total_water_glasses": 6}
    expected = "You logged today. Water total was 6 glasses."

    def fail_gemini(self, summary_facts):
        raise ExtractorError("Gemini returned HTTP 504.")

    def use_openai(self, summary_facts):
        assert summary_facts == facts
        return expected

    monkeypatch.setattr(HealthLogExtractor, "_summarize_with_gemini", fail_gemini)
    monkeypatch.setattr(HealthLogExtractor, "_summarize_with_openai", use_openai)

    assert extractor.summarize(facts) == expected


def test_summary_uses_local_model_when_cloud_providers_fail(monkeypatch) -> None:
    configure_provider_order(monkeypatch, "gemini,openai,ollama")
    extractor = HealthLogExtractor()
    extractor.openai_api_key = None
    facts = {"days_with_logs": 1, "total_water_glasses": 6}
    expected = "You logged today. Water total was 6 glasses."

    def fail(self, summary_facts):
        raise ExtractorError("provider unavailable")

    monkeypatch.setattr(HealthLogExtractor, "_summarize_with_gemini", fail)
    monkeypatch.setattr(HealthLogExtractor, "_summarize_with_ollama", lambda self, facts: expected)

    assert extractor.summarize(facts) == expected
