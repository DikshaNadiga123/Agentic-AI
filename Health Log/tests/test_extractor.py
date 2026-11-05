from app.config import settings
from google.genai import errors, types

from app.extractor import (
    ExtractorError,
    HealthLogExtractor,
    _deterministic_items,
    _generate_content,
)
from app.schemas import ExtractionResult


def test_gemini_overload_is_retried(monkeypatch) -> None:
    class FakeModels:
        calls = 0

        def generate_content(self, **kwargs):
            self.calls += 1
            if self.calls < 2:
                raise errors.APIError(503, {"error": {"message": "temporarily busy"}})
            return "response"

    class FakeClient:
        def __init__(self) -> None:
            self.models = FakeModels()

    client = FakeClient()
    delays = []
    monkeypatch.setattr("app.extractor.time.sleep", delays.append)

    response = _generate_content(client, model="test", contents="hello")

    assert response == "response"
    assert client.models.calls == 2
    assert delays == [1]


def test_non_overload_gemini_error_is_not_retried(monkeypatch) -> None:
    class FakeModels:
        calls = 0

        def generate_content(self, **kwargs):
            self.calls += 1
            raise errors.APIError(401, {"error": {"message": "unauthorized"}})

    class FakeClient:
        def __init__(self) -> None:
            self.models = FakeModels()

    client = FakeClient()
    monkeypatch.setattr("app.extractor.time.sleep", lambda _: None)

    try:
        _generate_content(client, model="test", contents="hello")
    except errors.APIError as error:
        assert error.code == 401
    else:
        raise AssertionError("Expected Gemini API error.")

    assert client.models.calls == 1


def test_ollama_extraction_uses_structured_schema(monkeypatch) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {
                "message": {
                    "content": '{"interpretation":"water","items":[]}'
                }
            }

    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("app.extractor.httpx.post", fake_post)
    extractor = HealthLogExtractor()

    result = extractor._extract_with_ollama("hello")

    assert result == ExtractionResult(interpretation="water", items=[])
    assert calls[0][0].endswith("/api/chat")
    assert calls[0][1]["json"]["model"] == settings.ollama_model
    assert calls[0][1]["json"]["format"] == ExtractionResult.model_json_schema()
    assert calls[0][1]["trust_env"] is False


def test_deterministic_extraction_covers_water_sleep_and_mood() -> None:
    cases = [
        ("aaj 6 glass paani piya", [("WATER", 6.0, "glasses", None)]),
        ("raat ko 7 ghante soyi", [("SLEEP", 7.0, "hours", None)]),
        ("4-5 glass paani piya", [("WATER", 5.0, "glasses", None)]),
        ("I drank 3 glasses of water", [("WATER", 3.0, "glasses", None)]),
        ("slept for 6 hours last night", [("SLEEP", 6.0, "hours", None)]),
        ("पानी के 8 गिलास पिए", [("WATER", 8.0, "glasses", None)]),
        ("आज 5 घंटे सोई", [("SLEEP", 5.0, "hours", None)]),
        (
            "Had 2 glasses in the morning and 4 later",
            [
                ("WATER", 2.0, "glasses", None),
                ("WATER", 4.0, "glasses", None),
            ],
        ),
        ("I feel happy and energetic", [("MOOD", "good", None, "good")]),
        (
            "aaj 2 glass paani aur 8 ghante ki neend",
            [
                ("WATER", 2.0, "glasses", None),
                ("SLEEP", 8.0, "hours", None),
            ],
        ),
    ]

    for message, expected in cases:
        items, _ = _deterministic_items(message)
        actual = [
            (
                item.type,
                item.value_high if item.type in {"WATER", "SLEEP"} else item.label,
                item.unit,
                item.label if item.type == "MOOD" else None,
            )
            for item in items
        ]
        assert actual == expected


def test_deterministic_extraction_replaces_model_water_and_mood_items(monkeypatch) -> None:
    from dataclasses import replace

    from app.config import settings

    monkeypatch.setattr(
        "app.extractor.settings",
        replace(settings, llm_provider_order="ollama"),
    )
    monkeypatch.setattr(
        HealthLogExtractor,
        "_extract_with_ollama",
        lambda self, message: ExtractionResult(
            items=[
                {"type": "WATER", "evidence": "6 glass", "unit": "glasses"},
                {"type": "MOOD", "label": "neutral", "evidence": "low"},
                {"type": "SYMPTOM", "label": "fatigue", "evidence": "tired"},
            ]
        ),
    )

    result = HealthLogExtractor().extract("aaj 6 glass paani piya; I feel tired and low")

    assert [(item.type, item.value_high, item.label) for item in result.items] == [
        ("SYMPTOM", None, "fatigue"),
        ("WATER", 6, None),
        ("MOOD", None, "low"),
    ]


def test_deterministic_items_are_returned_when_provider_fails(monkeypatch) -> None:
    from dataclasses import replace

    from app.config import settings

    monkeypatch.setattr(
        "app.extractor.settings",
        replace(settings, llm_provider_order="ollama"),
    )

    def fail_provider(self, message):
        raise ExtractorError("Ollama unavailable.")

    monkeypatch.setattr(HealthLogExtractor, "_extract_with_ollama", fail_provider)

    result = HealthLogExtractor().extract("I feel happy and energetic")

    assert [(item.type, item.label) for item in result.items] == [("MOOD", "good")]
