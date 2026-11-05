import math
import unicodedata
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import LogEntry, User
from app.schemas import ExtractedItem, RejectedItem

ALLOWED_LABELS = {
    "SYMPTOM": {
        "headache", "nausea", "vomiting", "fatigue", "dizziness", "cramps",
        "back pain", "swelling", "heartburn",
    },
    "MOOD": {"good", "okay", "low", "anxious", "sad", "stressed", "neutral"},
}


def normalize_message(message: str) -> str:
    return unicodedata.normalize("NFC", message).strip()


def validate_item(item: ExtractedItem, message: str) -> tuple[float | str | None, str | None, str | None]:
    if item.negated:
        return None, None, "The message describes a negated item."
    if not item.evidence or item.evidence.casefold() not in message.casefold():
        return None, None, "The extracted item could not be grounded in the message."

    if item.type in {"WATER", "SLEEP"}:
        low, high = item.value_low, item.value_high
        if low is None or high is None or not math.isfinite(low) or not math.isfinite(high):
            return None, None, "A valid numeric value was not provided."
        if low < 0 or high < low:
            return None, None, "The numeric range is invalid."
        if item.type == "WATER":
            if item.unit is None or item.unit.casefold() not in {"glass", "glasses"}:
                return None, None, "Water must be measured in glasses."
            if high > 20:
                return None, None, "Water must be between 0 and 20 glasses."
            return high, "glasses", None
        if item.unit is None or item.unit.casefold() not in {"hour", "hours", "h"}:
            return None, None, "Sleep must be measured in hours."
        if high > 16:
            return None, None, "Sleep must be between 0 and 16 hours."
        return high, "hours", None

    label = (item.label or "").strip().casefold()
    if label not in ALLOWED_LABELS[item.type]:
        return None, None, f"Unsupported {item.type.lower()} label."
    return label, None, None


def persist_items(
    db: Session,
    user: User,
    items: list[ExtractedItem],
    original_message: str,
    today: date,
) -> tuple[list[LogEntry], list[RejectedItem]]:
    saved: list[LogEntry] = []
    rejected: list[RejectedItem] = []
    for item in items:
        value, unit, reason = validate_item(item, original_message)
        if reason:
            rejected.append(RejectedItem(type=item.type, evidence=item.evidence, reason=reason))
            continue

        entry_date = today if item.day == "today" else today - timedelta(days=1)
        if item.type == "SLEEP":
            existing = db.scalar(
                select(LogEntry).where(
                    LogEntry.user_id == user.id,
                    LogEntry.date == entry_date,
                    LogEntry.type == "SLEEP",
                )
            )
            if existing:
                existing.value = str(value)
                existing.unit = unit
                existing.original_message = original_message
                saved.append(existing)
                continue

        entry = LogEntry(
            user_id=user.id,
            date=entry_date,
            type=item.type,
            value=str(value),
            unit=unit,
            original_message=original_message,
        )
        db.add(entry)
        db.flush()
        saved.append(entry)
    return saved, rejected
