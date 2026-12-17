# SafeRoute — Phase 1 (v4.0)

A safety-aware, multi-modal navigation application supporting **Car**, **Bike (Motorbike)**, and **Walking**, transparent **Night Score** comparison, and optional **“Want tea on the way?”** tea-shop discovery & waypoint routing.

> **Safety Statement:** The Night Score estimates the availability and distribution of selected facilities and infrastructure based on available data. It is not a crime probability, a guarantee of safety, or proof that a place is being monitored. Missing data is shown as **unknown**.

---

## Tech Stack & Architecture

- **Frontend:** React 19, TypeScript, Vite 6, MapLibre GL JS 5, Lucide icons, Vitest (`frontend/`)
- **Backend:** Python 3.12, FastAPI, Pydantic v2, httpx, pytest (`backend/`)
- **Local Store:** SQLite (`backend/saferoute_phase1.db`) + backend-only secret store (`backend/.saferoute_secrets.json`, `0600`, git-ignored)

---

## Multi-Modal Routing & Provider Adapters

| Travel Mode | Primary / Fallback Providers | Notes |
|---|---|---|
| **Car** | `openrouteservice` (`driving-car`) → `GraphHopper` (`car`) → `OSRM` (`driving`) | Respects motor road classes & restrictions |
| **Bike (Motorbike)** | `FOSSGIS Valhalla` (`costing: "motorcycle"`) or `GraphHopper` (`scooter`) | Never silently falls back to cycling or walking |
| **Walking** | `openrouteservice` (`foot-walking`) → `GraphHopper` (`foot`) → `FOSSGIS OSRM Foot` (`foot`) | Excludes motorways/restricted segments |

---

## Backend API Endpoints

- `GET /api/health` — Backend & active adapter summary
- `GET /api/search?q=...&bias_lat=...&bias_lng=...` — Kerala-biased multi-provider search with match-confidence filtering & honest misses
- `GET /api/geocode?q=...` / `GET /api/reverse-geocode?lat=...&lng=...`
- `POST /api/routes` (also `/api/routes/compare`, `/api/score`) — Multi-modal route alternatives, Night Score, confidence & optional tea stops
- `GET /api/routes/{id}/facilities` & `GET /api/routes/{id}/tea-stops`
- `POST /api/routes/{id}/add-stop` — Real waypoint recalculation through a selected tea shop + Night Score re-evaluation
- `POST /api/navigation/off-route` — Evaluate GPS deviation from route geometry
- `GET /api/setup/status`, `POST /api/setup/keys`, `DELETE /api/setup/keys/{key}`, `POST /api/setup/test/{provider}` — Backend-only API Setup wizard
- `POST /api/ai/explain` — Optional read-only Groq plain-language summary (never computes or alters scores)

---

## Running Locally & Testing

```bash
# Backend
cd backend
cp .env.example .env   # optional API keys; never commit .env
.venv/bin/uvicorn app.main:app --reload --port 8000

# Backend tests (24 tests)
.venv/bin/pytest -v

# Frontend
cd frontend
npm run dev

# Frontend tests & production build (7 tests)
npm test && npm run build
```

---

## Environment Variables (Names Only)

- `APP_ENV`, `DATABASE_URL`, `USER_AGENT`
- `ROUTING_PROVIDER`, `GEOCODING_PROVIDER`
- `MAPTILER_API_KEY`, `MAPTILER_STYLE_URL`
- `ORS_API_KEY`, `GRAPHHOPPER_API_KEY`, `GOOGLE_PLACES_API_KEY`
- `OVERPASS_ENDPOINTS`
- `GROQ_API_KEY`, `GROQ_MODEL_ID`
