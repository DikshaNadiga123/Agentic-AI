from app.schemas import ExtractedItem
from app.extractor import summary_is_safe
from app.service import validate_item


def test_water_uses_upper_bound_of_range() -> None:
    item = ExtractedItem(
        type="WATER",
        value_low=4,
        value_high=5,
        unit="glasses",
        evidence="4-5 glass",
    )

    value, unit, reason = validate_item(item, "aaj 4-5 glass paani")

    assert (value, unit, reason) == (5, "glasses", None)


def test_water_above_limit_is_rejected() -> None:
    item = ExtractedItem(
        type="WATER",
        value_low=21,
        value_high=21,
        unit="glasses",
        evidence="21 glasses",
    )

    value, unit, reason = validate_item(item, "I drank 21 glasses")

    assert value is None
    assert unit is None
    assert reason == "Water must be between 0 and 20 glasses."


def test_sleep_above_limit_is_rejected() -> None:
    item = ExtractedItem(
        type="SLEEP",
        value_low=20,
        value_high=20,
        unit="hours",
        evidence="20 ghante",
    )

    value, unit, reason = validate_item(item, "kal raat 20 ghante soyi")

    assert value is None
    assert unit is None
    assert reason == "Sleep must be between 0 and 16 hours."


def test_unanchored_or_negated_items_are_rejected() -> None:
    ungrounded = ExtractedItem(
        type="SYMPTOM",
        label="headache",
        evidence="headache",
    )
    negated = ExtractedItem(
        type="SYMPTOM",
        label="headache",
        evidence="sar dard nahi",
        negated=True,
    )

    assert validate_item(ungrounded, "hello")[2] == (
        "The extracted item could not be grounded in the message."
    )
    assert validate_item(negated, "sar dard nahi hai")[2] == (
        "The message describes a negated item."
    )


def test_summary_guard_requires_two_or_three_sentences_and_known_numbers() -> None:
    facts = {
        "days_with_logs": 3,
        "total_water_glasses": 8,
        "days_with_sleep": 2,
        "average_sleep_hours": 7,
    }

    assert summary_is_safe(
        "This week had 8 glasses of water. Average sleep was 7 hours.", facts
    )
    assert not summary_is_safe("This week had 8 glasses of water.", facts)
    assert not summary_is_safe(
        "This week had 9 glasses of water. Average sleep was 7 hours.", facts
    )
    assert not summary_is_safe(
        "This week had 8 glasses of water. You should rest.", facts
    )
