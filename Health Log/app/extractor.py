import json
import re
import time
import unicodedata

from google import genai
from google.genai import errors as genai_errors, types
import httpx
from openai import APIError as OpenAIAPIError
from openai import APIConnectionError, APITimeoutError, OpenAI
from pydantic import ValidationError

from app.config import settings
from app.schemas import ExtractedItem, ExtractionResult


class ExtractorError(RuntimeError):
    pass


def _provider_error_detail(error: Exception, api_key: str) -> str:
    if isinstance(error, genai_errors.APIError):
        message = getattr(error, "message", None) or str(error)
        code = getattr(error, "code", None)
        detail = f"Gemini returned HTTP {code}: {message}" if code else f"Gemini error: {message}"
    else:
        detail = f"Gemini request failed ({type(error).__name__}): {error}"
    return detail.replace(api_key, "[REDACTED]") if api_key else detail


def _generate_content(client: genai.Client, **kwargs) -> types.GenerateContentResponse:
    for attempt in range(2):
        try:
            return client.models.generate_content(**kwargs)
        except genai_errors.APIError as error:
            if getattr(error, "code", None) != 503 or attempt == 1:
                raise
            time.sleep(1)
    raise RuntimeError("Gemini request retry loop exited unexpectedly.")


EXTRACTION_INSTRUCTIONS = (
    "Extract only health facts explicitly present in the user's message. "
    "The message may be English, Hindi, Romanized Hindi, or mixed. "
    "Return an empty items list for greetings or unrelated text. "
    "Do not infer a symptom or mood. Keep the original evidence substring. "
    "Use type WATER with unit glasses, SLEEP with unit hours, SYMPTOM or "
    "MOOD with a short canonical English label. For numeric ranges, return "
    "both endpoints. Mark negation and whether the fact is for today or "
    "yesterday. Never provide advice. Supported symptom labels are "
    "headache, nausea, vomiting, fatigue, dizziness, cramps, back pain, "
    "swelling, and heartburn. Supported mood labels are good, okay, low, "
    "anxious, sad, stressed, and neutral.\n"
    "Examples: '4-5 glass paani' -> WATER, low 4, high 5, glasses; "
    "'sar dard nahi hai' -> SYMPTOM headache, negated true; "
    "'hello didi' -> no items."
)
SUMMARY_INSTRUCTIONS = (
    "Write exactly 2 short, friendly sentences summarizing these weekly log "
    "numbers. Use only the supplied numbers, do not add any number, make no "
    "medical claims, and give no advice. If there are no logs, say so plainly."
)
WATER_MEASURE_PATTERN = re.compile(
    r"(?P<low>\d+(?:\.\d+)?)"
    r"(?:\s*-\s*(?P<high>\d+(?:\.\d+)?))?\s*"
    r"(?P<unit>glass(?:es)?|गिलास)",
    re.IGNORECASE,
)
SLEEP_MEASURE_PATTERN = re.compile(
    r"(?P<low>\d+(?:\.\d+)?)"
    r"(?:\s*-\s*(?P<high>\d+(?:\.\d+)?))?\s*"
    r"(?P<unit>hours?|h|घंटे|घंटा|घंटों|ghante|ghanta|ghanton)",
    re.IGNORECASE,
)
SLEEP_CONTEXT_PATTERN = re.compile(
    r"\b(?:sleep|slept|sleeping|soyi|soya|soye|sota|soti|neend)\b|सो|नींद",
    re.IGNORECASE,
)
MOOD_TERMS = {
    "good": ("happy", "energetic", "good", "accha", "acchi", "अच्छा", "अच्छी", "खुश"),
    "okay": ("okay", "fine", "theek", "ठीक"),
    "low": ("low",),
    "anxious": ("anxious", "worried", "चिंतित", "घबराया"),
    "sad": ("sad", "udaas", "उदास"),
    "stressed": ("stressed", "तनाव"),
    "neutral": ("neutral",),
}
MOOD_NEGATION_PATTERN = re.compile(
    r"(?:\b(?:not|never|no|nahi|nahin)\b|नहीं|मत)"
    r"(?:\W+\w+){0,2}\W*$",
    re.IGNORECASE,
)
TRAILING_WATER_COUNT_PATTERN = re.compile(
    r"(?:\band\b|,)\s*(?P<low>\d+(?:\.\d+)?)\s+"
    r"(?P<high>later|afterwards?)\b",
    re.IGNORECASE,
)


def _number_value(value: str) -> float:
    ascii_digits = "".join(
        str(unicodedata.digit(char)) if char.isdigit() else char for char in value
    )
    return float(ascii_digits)


def _deterministic_items(message: str) -> tuple[list[ExtractedItem], set[str]]:
    items: list[ExtractedItem] = []
    handled_types: set[str] = set()
    lowered = message.casefold()
    day = (
        "yesterday"
        if re.search(r"\b(?:yesterday|kal|last night)\b|कल", lowered, re.IGNORECASE)
        else "today"
    )

    water_matches = list(WATER_MEASURE_PATTERN.finditer(message))
    for match in water_matches:
        low = _number_value(match["low"])
        high = _number_value(match["high"] or match["low"])
        items.append(
            ExtractedItem(
                type="WATER",
                value_low=low,
                value_high=high,
                unit="glasses",
                day=day,
                evidence=match.group(),
            )
        )
    if water_matches:
        handled_types.add("WATER")
        for match in TRAILING_WATER_COUNT_PATTERN.finditer(message, water_matches[-1].end()):
            value = _number_value(match["low"])
            items.append(
                ExtractedItem(
                    type="WATER",
                    value_low=value,
                    value_high=value,
                    unit="glasses",
                    day=day,
                    evidence=match.group(),
                )
            )

    if SLEEP_CONTEXT_PATTERN.search(message):
        sleep_matches = list(SLEEP_MEASURE_PATTERN.finditer(message))
        for match in sleep_matches:
            low = _number_value(match["low"])
            high = _number_value(match["high"] or match["low"])
            items.append(
                ExtractedItem(
                    type="SLEEP",
                    value_low=low,
                    value_high=high,
                    unit="hours",
                    day=day,
                    evidence=match.group(),
                )
            )
        if sleep_matches:
            handled_types.add("SLEEP")

    mood_matches: list[tuple[int, int, str]] = []
    for label, terms in MOOD_TERMS.items():
        for term in terms:
            pattern = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.IGNORECASE)
            for match in pattern.finditer(message):
                prefix = message[max(0, match.start() - 32) : match.start()]
                suffix = message[match.end() : match.end() + 24]
                negated = bool(
                    MOOD_NEGATION_PATTERN.search(prefix)
                    or re.match(r"\s*(?:is\s+)?(?:not|nahi|nahin|नहीं)\b", suffix, re.IGNORECASE)
                )
                mood_matches.append((match.start(), match.end(), "" if negated else label))
    if mood_matches:
        handled_types.add("MOOD")
        positive_matches = [match for match in mood_matches if match[2]]
        if positive_matches:
            start = min(match[0] for match in positive_matches)
            end = max(match[1] for match in positive_matches)
            items.append(
                ExtractedItem(
                    type="MOOD",
                    label=max(positive_matches, key=lambda match: match[0])[2],
                    day=day,
                    evidence=message[start:end],
                )
            )

    return items, handled_types


class HealthLogExtractor:
    def __init__(self) -> None:
        self.google_api_key = settings.google_api_key
        self.gemini_model = settings.gemini_model
        self.openai_api_key = settings.openai_api_key
        self.openai_model = settings.openai_model

    def extract(self, message: str) -> ExtractionResult:
        deterministic_items, handled_types = _deterministic_items(message)
        errors: list[str] = []
        providers = {
            "gemini": lambda: self._extract_with_gemini(message),
            "openai": lambda: self._extract_with_openai(message),
            "ollama": lambda: self._extract_with_ollama(message),
        }
        for provider in self._provider_order():
            if provider == "openai" and not self.openai_api_key:
                errors.append("OpenAI skipped because OPENAI_API_KEY is not configured.")
                continue
            try:
                extraction = providers[provider]()
                if handled_types:
                    extraction = ExtractionResult(
                        interpretation=extraction.interpretation,
                        items=[
                            item
                            for item in extraction.items
                            if item.type not in handled_types
                        ]
                        + deterministic_items,
                    )
                return extraction
            except ExtractorError as error:
                errors.append(f"{self._provider_label(provider)}: {error}")

        if deterministic_items:
            return ExtractionResult(items=deterministic_items)
        raise ExtractorError("All extraction providers failed. " + " ".join(errors))

    @staticmethod
    def _provider_order() -> list[str]:
        supported = {"gemini", "openai", "ollama"}
        order = [
            provider.strip().casefold()
            for provider in settings.llm_provider_order.split(",")
            if provider.strip()
        ]
        unknown = set(order) - supported
        if not order or unknown:
            raise ExtractorError(
                "LLM_PROVIDER_ORDER must be a comma-separated list containing only "
                "gemini, openai, and ollama."
            )
        return list(dict.fromkeys(order))

    @staticmethod
    def _provider_label(provider: str) -> str:
        return {"gemini": "Gemini", "openai": "OpenAI", "ollama": "Ollama"}[provider]

    def _gemini_client(self) -> genai.Client:
        if not self.google_api_key:
            raise ExtractorError("GOOGLE_API_KEY is not configured.")
        client = genai.Client(
            api_key=self.google_api_key,
            http_options=types.HttpOptions(
                timeout=15_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        return client

    def _extract_with_gemini(self, message: str) -> ExtractionResult:
        client = self._gemini_client()
        schema = ExtractionResult.model_json_schema()
        retry_note = ""
        for attempt in range(2):
            prompt = (
                f"{EXTRACTION_INSTRUCTIONS}\n"
                f"{retry_note}\nUser message: {message}"
            )
            try:
                response = _generate_content(
                    client,
                    model=self.gemini_model,
                    contents=prompt,
                    config={
                        "response_mime_type": "application/json",
                        "response_schema": schema,
                        "temperature": 0,
                    },
                )
            except (genai_errors.APIError, httpx.HTTPError) as error:
                raise ExtractorError(
                    _provider_error_detail(error, self.google_api_key or "")
                ) from error
            try:
                raw = response.text
                if not raw:
                    raise ValueError("The model returned an empty response.")
                payload = json.loads(raw)
                return ExtractionResult.model_validate(payload)
            except (json.JSONDecodeError, ValidationError, ValueError) as error:
                retry_note = f"Your previous response was invalid: {error}. Return valid JSON."
                if attempt == 1:
                    raise ExtractorError("The model returned invalid extraction data twice.") from error
        raise ExtractorError("Extraction failed after retry.")

    def _openai_client(self) -> OpenAI:
        if not self.openai_api_key:
            raise ExtractorError("OPENAI_API_KEY is not configured.")
        return OpenAI(api_key=self.openai_api_key, timeout=30, max_retries=0)

    def _extract_with_openai(self, message: str) -> ExtractionResult:
        client = self._openai_client()
        try:
            response = client.chat.completions.parse(
                model=self.openai_model,
                messages=[
                    {"role": "system", "content": EXTRACTION_INSTRUCTIONS},
                    {"role": "user", "content": message},
                ],
                response_format=ExtractionResult,
                temperature=0,
            )
        except (OpenAIAPIError, APIConnectionError, APITimeoutError) as error:
            raise ExtractorError(
                f"OpenAI request failed ({type(error).__name__}): {error}"
            ) from error
        result = response.choices[0].message.parsed
        if result is None:
            raise ExtractorError("OpenAI returned no structured extraction result.")
        return result

    def _extract_with_ollama(self, message: str) -> ExtractionResult:
        try:
            response = httpx.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/chat",
                json={
                    "model": settings.ollama_model,
                    "messages": [
                        {"role": "system", "content": EXTRACTION_INSTRUCTIONS},
                        {"role": "user", "content": message},
                    ],
                    "format": ExtractionResult.model_json_schema(),
                    "stream": False,
                    "think": False,
                    "options": {"temperature": 0},
                },
                timeout=90,
                trust_env=False,
            )
            response.raise_for_status()
            content = response.json().get("message", {}).get("content")
            if not isinstance(content, str) or not content:
                raise ExtractorError("Ollama returned no structured extraction content.")
            return ExtractionResult.model_validate_json(content)
        except ExtractorError:
            raise
        except (httpx.HTTPError, json.JSONDecodeError, ValidationError, ValueError) as error:
            raise ExtractorError(
                f"Local Ollama request failed ({type(error).__name__}): {error}. "
                f"Check that Ollama is running and model '{settings.ollama_model}' is installed."
            ) from error

    def summarize(self, facts: dict[str, int | float]) -> str:
        errors: list[str] = []
        providers = {
            "gemini": lambda: self._summarize_with_gemini(facts),
            "openai": lambda: self._summarize_with_openai(facts),
            "ollama": lambda: self._summarize_with_ollama(facts),
        }
        for provider in self._provider_order():
            if provider == "openai" and not self.openai_api_key:
                errors.append("OpenAI skipped because OPENAI_API_KEY is not configured.")
                continue
            try:
                return providers[provider]()
            except ExtractorError as error:
                errors.append(f"{self._provider_label(provider)}: {error}")

        raise ExtractorError("All summary providers failed. " + " ".join(errors))

    def _summarize_with_gemini(self, facts: dict[str, int | float]) -> str:
        client = self._gemini_client()
        prompt = f"{SUMMARY_INSTRUCTIONS}\nDatabase facts: {json.dumps(facts, sort_keys=True)}"
        try:
            response = _generate_content(
                client,
                model=self.gemini_model,
                contents=prompt,
                config={"temperature": 0},
            )
        except (genai_errors.APIError, httpx.HTTPError) as error:
            raise ExtractorError(
                _provider_error_detail(error, self.google_api_key or "")
            ) from error
        return (response.text or "").strip()

    def _summarize_with_openai(self, facts: dict[str, int | float]) -> str:
        client = self._openai_client()
        try:
            response = client.chat.completions.create(
                model=self.openai_model,
                messages=[
                    {"role": "system", "content": SUMMARY_INSTRUCTIONS},
                    {
                        "role": "user",
                        "content": f"Database facts: {json.dumps(facts, sort_keys=True)}",
                    },
                ],
                temperature=0,
            )
        except (OpenAIAPIError, APIConnectionError, APITimeoutError) as error:
            raise ExtractorError(
                f"OpenAI request failed ({type(error).__name__}): {error}"
            ) from error
        return (response.choices[0].message.content or "").strip()

    def _summarize_with_ollama(self, facts: dict[str, int | float]) -> str:
        try:
            response = httpx.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/chat",
                json={
                    "model": settings.ollama_model,
                    "messages": [
                        {"role": "system", "content": SUMMARY_INSTRUCTIONS},
                        {
                            "role": "user",
                            "content": f"Database facts: {json.dumps(facts, sort_keys=True)}",
                        },
                    ],
                    "stream": False,
                    "think": False,
                    "options": {"temperature": 0},
                },
                timeout=90,
                trust_env=False,
            )
            response.raise_for_status()
            content = response.json().get("message", {}).get("content")
            if not isinstance(content, str) or not content.strip():
                raise ExtractorError("Ollama returned an empty summary.")
            return content.strip()
        except ExtractorError:
            raise
        except (httpx.HTTPError, json.JSONDecodeError, ValueError) as error:
            raise ExtractorError(
                f"Local Ollama request failed ({type(error).__name__}): {error}. "
                f"Check that Ollama is running and model '{settings.ollama_model}' is installed."
            ) from error


def summary_is_safe(summary: str, facts: dict[str, int | float]) -> bool:
    sentences = re.split(r"(?<=[.!?])\s+", summary.strip())
    if not 2 <= len(sentences) <= 3:
        return False
    numbers_in_facts = {str(value) for value in facts.values()}
    for token in re.findall(r"(?<!\w)\d+(?:\.\d+)?", summary):
        if token not in numbers_in_facts:
            return False
    advice_terms = (
        "should", "must", "consult", "doctor", "medical advice", "चाहिए", "डॉक्टर", "सलाह"
    )
    return not any(term in summary.casefold() for term in advice_terms)


def fallback_summary(facts: dict[str, int | float]) -> str:
    if facts["days_with_logs"] == 0:
        return "There are no health logs for this week. Add a log whenever you want to track a day."
    return (
        f"This week includes {facts['days_with_logs']} logged days and "
        f"{facts['total_water_glasses']} glasses of water. "
        f"Average sleep was {facts['average_sleep_hours']} hours across "
        f"{facts['days_with_sleep']} logged nights."
    )
