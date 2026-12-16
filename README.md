# SafeRoute — Phase 1

An intelligent, safety-aware navigation prototype built with **FastAPI**, **React + TypeScript**, and **MapLibre GL JS**.  
SafeRoute compares alternative routes using transparent, documented safety-related evidence (nearby hospitals, police stations, pharmacies, open businesses, road class, and detour limits) rather than optimizing solely for travel time.

> **Safety & Data Integrity Notice:** A route recommendation is not a guarantee of personal safety. Missing or outdated information is always marked **unknown** and is never treated as evidence that an area is safe or unsafe.

---

## Project Structure

```text
SafeRouteAi/
├── backend/
│   ├── app/
│   │   ├── config.py             # Environment settings & provider selection
│   │   ├── main.py               # FastAPI routes (/api/geocode, /api/routes/compare, etc.)
│   │   ├── models.py             # Pydantic schemas
│   │   ├── storage.py            # SQLite persistence for recents, favourites & preferences
│   │   └── services/
│   │       ├── geo.py            # Haversine, point-to-polyline distance, bounding boxes
│   │       ├── geocoding.py      # Nominatim forward & reverse geocoding
│   │       ├── places.py         # Overpass POI + opening_hours parser & corridor filtering
│   │       ├── rate_limiter.py   # Polite 1 req/s rate limiter & TTL cache
│   │       ├── routing.py        # OSRM / GraphHopper multi-route retrieval
│   │       └── scoring.py        # Transparent weighted scoring & detour limit model
│   ├── tests/                    # pytest unit & API tests
│   ├── .env.example
│   ├── pyproject.toml
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/client.ts
│   │   ├── components/
│   │   │   ├── MapCanvas.tsx           # MapLibre map, multi-route polylines, legend, POIs
│   │   │   ├── NavigationOverlay.tsx   # Turn-by-turn progress, off-route detection, GPS test sim
│   │   │   ├── RouteComparisonPanel.tsx# Cards, transparent factors, places, directions
│   │   │   └── SearchSheet.tsx         # Origin/dest search, GPS, map-pick, recents, favourites
│   │   ├── test/
│   │   ├── utils/navigation.ts
│   │   ├── App.tsx
│   │   └── styles.css
│   ├── index.html
│   ├── package.json
│   └── vite.config.ts
├── chatgpt.txt                   # Phase 1 handover & milestone log
└── README.md
```

---

## Local Setup & Running

### 1. Backend (Python 3.12 + FastAPI)

```bash
cd backend
cp .env.example .env   # optional: add GRAPHHOPPER_API_KEY, MAPTILER_API_KEY, GOOGLE_PLACES_API_KEY
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Run backend tests:

```bash
cd backend
.venv/bin/pytest -v
```

### 2. Frontend (React + Vite + MapLibre GL JS)

```bash
cd frontend
npm run dev
```

Open `http://localhost:5173`. Vite proxies `/api/*` requests to `http://127.0.0.1:8000`.

Run frontend tests & production build:

```bash
cd frontend
npm test
npm run build
```

---

## Services, Licensing & Attribution

- **MapLibre GL JS**: Open-source map renderer (BSD).
- **OpenFreeMap** (default tile style) or **MapTiler** (if `MAPTILER_API_KEY` is set): Vector base maps; OpenFreeMap requires visible attribution (`OpenFreeMap © OpenMapTiles Data from OpenStreetMap`).
- **OpenStreetMap Nominatim & Overpass API**: Licensed under ODbL (`© OpenStreetMap contributors`). Public instances are rate-limited (~1 req/s for Nominatim; lightweight cached queries for Overpass).
- **OSRM** (default zero-key routing) or **GraphHopper Directions API** (if `GRAPHHOPPER_API_KEY` is set): Supplies real road-network routes and turn-by-turn steps. Public OSRM demo server is strictly for prototyping (1 req/s, no SLA).
