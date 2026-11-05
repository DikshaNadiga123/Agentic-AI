from dataclasses import replace

from app.config import settings
from app.extractor import HealthLogExtractor
from app.main import get_extractor
from app.schemas import ExtractedItem, ExtractionResult


def test_water_accumulates_and_sleep_replaces(client, fake_extractor) -> None:
    user_id = client.post("/users", json={"name": "Test"}).json()["id"]

    fake_extractor.result = ExtractionResult(
        items=[
            ExtractedItem(
                type="WATER",
                value_low=6,
                value_high=6,
                unit="glasses",
                evidence="6 glass",
            )
        ]
    )
    first = client.post(
        f"/users/{user_id}/messages", json={"message": "6 glass paani"}
    )
    second = client.post(
        f"/users/{user_id}/messages", json={"message": "6 glass paani"}
    )
    assert first.status_code == 200
    assert second.status_code == 200

    fake_extractor.result = ExtractionResult(
        items=[
            ExtractedItem(
                type="SLEEP",
                value_low=7,
                value_high=7,
                unit="hours",
                evidence="7 hours",
            )
        ]
    )
    client.post(f"/users/{user_id}/messages", json={"message": "slept 7 hours"})
    fake_extractor.result = ExtractionResult(
        items=[
            ExtractedItem(
                type="SLEEP",
                value_low=8,
                value_high=8,
                unit="hours",
                evidence="8 hours",
            )
        ]
    )
    client.post(f"/users/{user_id}/messages", json={"message": "slept 8 hours"})

    result = client.get(f"/users/{user_id}/logs")

    assert result.status_code == 200
    assert result.json()["totals"] == {"water_glasses": 12, "sleep_hours": 8}
    assert len([entry for entry in result.json()["entries"] if entry["type"] == "SLEEP"]) == 1


def test_unknown_user_returns_404(client, fake_extractor) -> None:
    response = client.post("/users/999/messages", json={"message": "hello"})

    assert response.status_code == 404


def test_out_of_range_value_is_reported_not_saved(client, fake_extractor) -> None:
    user_id = client.post("/users", json={"name": "Test"}).json()["id"]
    fake_extractor.result = ExtractionResult(
        items=[
            ExtractedItem(
                type="SLEEP",
                value_low=20,
                value_high=20,
                unit="hours",
                evidence="20 hours",
            )
        ]
    )

    response = client.post(
        f"/users/{user_id}/messages", json={"message": "slept 20 hours"}
    )

    assert response.status_code == 200
    assert response.json()["saved"] == []
    assert response.json()["rejected"][0]["reason"] == (
        "Sleep must be between 0 and 16 hours."
    )


def test_water_and_mood_logs_are_saved_from_deterministic_extraction(
    client, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.extractor.settings",
        replace(settings, llm_provider_order="ollama"),
    )
    monkeypatch.setattr(
        HealthLogExtractor,
        "_extract_with_ollama",
        lambda self, message: ExtractionResult(),
    )
    extractor = HealthLogExtractor()
    client.app.dependency_overrides[get_extractor] = lambda: extractor
    user_id = client.post("/users", json={"name": "Test"}).json()["id"]

    water_response = client.post(
        f"/users/{user_id}/messages",
        json={"message": "aaj 6 glass paani piya"},
    )
    mood_response = client.post(
        f"/users/{user_id}/messages",
        json={"message": "I feel happy and energetic"},
    )

    assert water_response.status_code == 200
    assert [
        (entry["type"], entry["value"], entry["unit"])
        for entry in water_response.json()["saved"]
    ] == [("WATER", 6.0, "glasses")]
    assert mood_response.status_code == 200
    assert [(entry["type"], entry["value"]) for entry in mood_response.json()["saved"]] == [
        ("MOOD", "good")
    ]
