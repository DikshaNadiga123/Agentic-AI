# Daily Health Log Assistant

FastAPI + SQLite service that turns English, Hindi and Hinglish messages into validated daily health logs. Gemini is tried first, then optional OpenAI, then a local Ollama model. Application code validates all candidates before saving. This is a logging tool, not a medical advice or triage service.

## Architecture

`HTTP API -> local Ollama -> Gemini -> OpenAI (optional) -> Pydantic parsing -> deterministic validation -> SQLite`

- Provider-specific LLM access is kept behind an extractor boundary. Tests replace it with a fake, so rule and API tests need no API key.
- Configure `OPENAI_API_KEY` in `.env` to enable hosted fallback for both extraction and summaries when Gemini fails. This requires an OpenAI API key with available credits.
- Ollama is tried first by default and sends no log text to another provider when it succeeds. Its default model is `qwen3:4b`; install Ollama and download the model once with `ollama pull qwen3:4b`. You can change `OLLAMA_MODEL` in `.env`. The first inference may be slow on CPU or limited-memory machines.
- `LLM_PROVIDER_ORDER` controls provider order. The default is `ollama,gemini,openai`; set it to `gemini,openai,ollama` to make Gemini primary.
- Explicit water and sleep amounts and supported mood terms are extracted locally from message evidence and take precedence over model output for those types. Models remain responsible for other facts such as symptoms.
- Every extracted item must have message evidence. Numeric values and units are checked in code; ranges use the higher endpoint.
- Water is stored as individual entries and summed by day. Sleep is updated in place for the same user and date.
- Weekly summaries use database aggregates only. Generated summaries are checked for unsupported numbers and advice language; unsafe output falls back to a deterministic summary.
- One retry is made if the provider returns malformed or schema-invalid extraction data. If providers fail, explicit water, sleep, and mood facts can still be saved from the local extraction; no model-derived partial results are saved.
- Gemini requests have a 15-second timeout and HTTP 503 overload responses are retried once. The optional OpenAI fallback has a 30-second timeout. If cloud providers fail, the local Ollama model is tried; if all configured providers fail, the API reports their errors instead of pretending the request succeeded.

## Run

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
# Add API keys if using cloud providers; local Ollama needs no API key.
python -m uvicorn app.main:app --reload --reload-dir app
```

Create a user with `POST /users` and `{"name":"Demo"}`. Then send a message to `POST /users/{id}/messages` with `{"message":"aaj 6 glass paani piya"}`. Interactive API docs are at `/docs`.

The API also provides `GET /users/{id}/logs?date=YYYY-MM-DD` and `GET /users/{id}/summary?week=YYYY-MM-DD`, where `week` is the first day of the seven-day period.

## Tests and evaluation

```powershell
pytest
```

Install and start Ollama, download its model with `ollama pull qwen3:4b`, and keep the API running. Then run the evaluation. Cloud keys are optional when Ollama is available. If you have an existing model instead, set `OLLAMA_MODEL` to its exact name from `ollama list`.

```powershell
.\.venv\Scripts\Activate.ps1
python scripts/evaluate.py
```

The evaluator reports fully correct cases, wrong values, missed items, and items that should not have been saved. Defaults are local `qwen3:4b`, then `gemini-3.8-flash`, then optional `gpt-4o-mini`.

## Evaluation results

Before deterministic extraction was added, a live run with `qwen3:4b` reported 10 fully correct, 9 missed items, and 1 item that should not have been saved. Re-run the evaluator to measure the updated results.

## Limitations and next steps

The controlled symptom and mood vocabulary and the date interpretation are deliberately narrow; model extraction of negation, code-mixed language and temporal references must be measured against the evaluation set. This prototype does not provide diagnosis, triage, or personalized medical guidance. Before real-world use, I would expand and validate the labelled test set with domain experts, improve language coverage, add privacy/security controls, and design a separately reviewed escalation process rather than using an LLM for medical advice.

## AI tools used

Ollama/Qwen3 is the default local model; Gemini and OpenAI are optional fallbacks. Copilot assisted with implementation. Business rules, persistence, and output validation are implemented in application code rather than delegated to a model.
