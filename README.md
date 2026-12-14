# TravelAI – Agentic AI Travel Planner

A full-stack travel planning starter built with React + Vite and FastAPI. It has **no database**: trip inputs and results are handled in memory/request state. External APIs are optional; the app runs in demo mode without API keys.

## Features
- Travel dashboard and trip creation
- Multi-agent orchestration: coordinator, itinerary, budget, hotel, food and local guide agents
- Budget breakdown with over-budget feedback and cost-saving suggestions
- Hotel, restaurant and attraction discovery pages
- Day-by-day itinerary
- FastAPI REST API with interactive docs
- Demo data fallback so you can run it immediately

## Requirements
- Node.js 18+
- Python 3.10+

## 1. Run the backend (Windows PowerShell)
```powershell
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload
```
Backend: http://127.0.0.1:8000  
API docs: http://127.0.0.1:8000/docs

If PowerShell blocks activation, run:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## 2. Run the frontend (new terminal)
```powershell
cd frontend
npm install
copy .env.example .env
npm run dev
```
Open the URL printed by Vite (usually http://localhost:5173).

## API keys (optional)
The project runs with built-in demo data. To connect live services, add keys to `backend/.env`:
- `OPENAI_API_KEY` – enables LLM-assisted itinerary text (optional)
- `OPENAI_MODEL` – defaults to `gpt-4o-mini`
- `OPENWEATHER_API_KEY` – optional weather integration placeholder
- `GOOGLE_MAPS_API_KEY` – optional maps integration placeholder

For live flights/hotels/places, choose a provider and implement its API in `backend/app/services/providers.py`. APIs such as Amadeus, Booking.com affiliate solutions, Google Places, Foursquare or Yelp have different access rules and may require approval. Do not expose provider secrets in React; keep them in the backend `.env`.

## Main API endpoints
- `GET /api/health`
- `POST /api/plan` – run all agents and return a complete plan
- `POST /api/agents/{agent_name}` – run one agent
- `GET /api/destinations/{city}/discover` – demo hotels, food and attractions

## Project structure
```text
travel-agentic-ai/
├── backend/
│   ├── app/
│   │   ├── agents/          # specialized travel agents
│   │   ├── services/        # providers and orchestration
│   │   ├── models.py
│   │   └── main.py
│   ├── requirements.txt
│   └── .env.example
└── frontend/
    ├── src/
    │   ├── components/
    │   ├── pages/
    │   ├── services/
    │   ├── App.jsx
    │   └── styles.css
    ├── package.json
    └── .env.example
```

## Important
This is a runnable starter, not a live booking engine. Demo listings and prices are illustrative. Verify live availability, taxes, cancellation terms and visa requirements with the provider before booking. No bookings or payments are made by this app.


## Detailed itinerary and discovery update

The Planner now renders a day-by-day itinerary with suggested stops, timing,
descriptions, duration, cost notes and practical tips. Hotels, Food Explorer and
Local Guides show expanded recommendation cards, checklists and practical guidance.

**Important:** The included provider data is illustrative demo content. It is not
live hotel inventory, verified restaurant listings, current prices, opening hours,
ratings, ticket availability or route data. Use the Google Maps search links to
research real venues, and confirm details with official providers. The app still
does not use a database.

Restart the FastAPI backend after replacing the project files:
`uvicorn app.main:app --reload`

The Vite frontend will normally hot-reload. If it does not, restart with:
`npm run dev`
