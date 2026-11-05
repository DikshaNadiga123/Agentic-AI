from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import Base, engine, get_db
from app.extractor import (
    ExtractorError,
    HealthLogExtractor,
    fallback_summary,
    summary_is_safe,
)
from app.models import LogEntry, User
from app.schemas import (
    DayLogsResponse,
    ExtractionResult,
    LogTotals,
    MessageCreate,
    MessageResponse,
    SummaryResponse,
    UserCreate,
    UserRead,
)
from app.service import normalize_message, persist_items


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="Daily Health Log Assistant",
    version="0.1.0",
    lifespan=lifespan,
)


def get_extractor() -> HealthLogExtractor:
    return HealthLogExtractor()


ExtractorDependency = Annotated[HealthLogExtractor, Depends(get_extractor)]
DatabaseDependency = Annotated[Session, Depends(get_db)]


@app.post("/users", response_model=UserRead, status_code=201)
def create_user(payload: UserCreate, db: DatabaseDependency) -> User:
    user = User(name=payload.name.strip())
    if not user.name:
        raise HTTPException(status_code=422, detail="Name cannot be blank.")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@app.post("/users/{user_id}/messages", response_model=MessageResponse)
def add_message(
    user_id: int,
    payload: MessageCreate,
    db: DatabaseDependency,
    extractor: ExtractorDependency,
) -> MessageResponse:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    message = normalize_message(payload.message)
    if not message:
        raise HTTPException(status_code=422, detail="Message cannot be blank.")
    try:
        extraction: ExtractionResult = extractor.extract(message)
    except ExtractorError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    today = date.today()
    saved, rejected = persist_items(db, user, extraction.items, message, today)
    db.commit()
    for entry in saved:
        db.refresh(entry)

    if not saved and not rejected:
        reply = "No health information found to log."
    elif saved and rejected:
        reply = f"Saved {len(saved)} log(s); {len(rejected)} item(s) were not saved."
    elif rejected:
        reply = f"No items were saved: {rejected[0].reason}"
    else:
        reply = f"Saved {len(saved)} log(s)."
    return MessageResponse(saved=saved, rejected=rejected, reply_text=reply)


@app.get("/users/{user_id}/logs", response_model=DayLogsResponse)
def get_logs(
    user_id: int,
    db: DatabaseDependency,
    log_date: Annotated[date | None, Query(alias="date")] = None,
) -> DayLogsResponse:
    log_date = log_date or date.today()
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=404, detail="User not found.")
    entries = list(
        db.scalars(
            select(LogEntry)
            .where(LogEntry.user_id == user_id, LogEntry.date == log_date)
            .order_by(LogEntry.created_at, LogEntry.id)
        )
    )
    water = sum(float(entry.value) for entry in entries if entry.type == "WATER")
    sleep_values = [float(entry.value) for entry in entries if entry.type == "SLEEP"]
    return DayLogsResponse(
        date=log_date,
        entries=entries,
        totals=LogTotals(water_glasses=water, sleep_hours=sleep_values[-1] if sleep_values else None),
    )


@app.get("/users/{user_id}/summary", response_model=SummaryResponse)
def get_weekly_summary(
    user_id: int,
    db: DatabaseDependency,
    week_start: Annotated[date, Query(alias="week")],
    extractor: ExtractorDependency,
) -> SummaryResponse:
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=404, detail="User not found.")
    week_end = week_start + timedelta(days=7)
    entries = list(
        db.scalars(
            select(LogEntry).where(
                LogEntry.user_id == user_id,
                LogEntry.date >= week_start,
                LogEntry.date < week_end,
            )
        )
    )
    daily_water: dict[date, float] = {}
    daily_sleep: dict[date, float] = {}
    for entry in entries:
        if entry.type == "WATER":
            daily_water[entry.date] = daily_water.get(entry.date, 0) + float(entry.value)
        elif entry.type == "SLEEP":
            daily_sleep[entry.date] = float(entry.value)

    facts: dict[str, int | float] = {
        "days_with_logs": len(set(daily_water) | set(daily_sleep)),
        "total_water_glasses": round(sum(daily_water.values()), 1),
        "days_with_sleep": len(daily_sleep),
        "average_sleep_hours": round(sum(daily_sleep.values()) / len(daily_sleep), 1)
        if daily_sleep
        else 0,
    }
    if facts["days_with_logs"] == 0:
        summary = fallback_summary(facts)
    else:
        try:
            generated = extractor.summarize(facts)
        except ExtractorError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error
        summary = generated if generated and summary_is_safe(generated, facts) else fallback_summary(facts)
    return SummaryResponse(week_start=week_start, summary=summary)
