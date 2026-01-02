# ✈️ Real-Time Airspace Copilot (Agentic AI – Assignment 3)

This project implements a small but realistic **Agentic AI system** that monitors live flight traffic using the **OpenSky Network** and provides an intelligent **Airspace Copilot** with two modes:

- **Traveler Mode (Personal Flight Watchdog)** – lets a traveler enter a flight callsign and ask natural-language questions (e.g. *"Where is my flight now, is it climbing or descending?"*).
- **Ops Mode (Airspace Operations Copilot)** – gives an operations-style overview of a region: number of flights, simple anomalies, and a natural-language summary.

The system is fully local and uses:
- **n8n** (Docker) for data fetching and preprocessing  
- **FastAPI** as an **MCP-style server**  
- **LangGraph + Groq LLMs** for multi-agent reasoning  
- **HTML/JavaScript** frontend for the UI

---

## 🧱 Main Components

### 1. n8n Workflows (Data Layer)

- **Workflow A – Snapshot Fetcher**
  - Trigger: **Cron / Scheduler** (runs every 5 minutes).
  - Steps:
    1. HTTP GET to OpenSky `/api/states/all` with bounding box for `region_turkiye`
    2. Transform and clean the `states` array (keep ICAO24, callsign, lat, lon, altitude, speed, heading, vertical rate, etc.)
    3. Wrap into snapshot JSON:

       ```json
       {
         "region": "region_turkiye",
         "timestamp_unix": ...,
         "timestamp_readable": "... UTC",
         "flight_count": N,
         "flights": [ ... ]
       }
       ```

    4. Save to: `data/snapshots/region_turkiye.json`
    5. POST the same JSON to MCP server:

       `POST http://127.0.0.1:8002/update_region/region_turkiye`

- **Workflow B – Optional Webhook**
  - Trigger: Webhook (`/webhook/latest-region`)
  - Reads latest snapshot JSON from file
  - Returns for testing/debugging
  - Not used by the final UI, but handy for testing

Both workflow JSON exports are included in `n8n_workflows/`.

---

### 2. MCP Server (`snapshot_server.py`)

A **FastAPI** app that behaves like a simple MCP server exposing flight tools.

Runs on **port 8002** and does:

- `POST /update_region/{region_name}`
  - Body: full snapshot JSON
  - Updates an in-memory cache and writes snapshot to file

- `GET /snapshot/{region_name}`
  - Returns the raw snapshot (for manual inspection/testing)

- MCP-style tool endpoints:

  - `GET /mcp/flights/list_region_snapshot?region=region_turkiye`  
    → latest snapshot for that region

  - `GET /mcp/flights/get_by_callsign?region=R&callsign=C`  
    → find one flight in the snapshot

  - `GET /mcp/alerts/list_active?region=R`  
    → simple anomaly alerts, e.g.:
    - `RAPID_DESCENT` (vertical_rate < -15 m/s)
    - `LOW_SPEED_HIGH_ALT`
    - `VERY_SLOW_AIRBORNE`

These tools are what the agents use instead of reading files directly.

---

### 3. Agentic Layer (`agent_layer.py`)

Implemented using **LangGraph** and **Groq LLMs**.

- **Traveler Support Agent**
  - Uses `flights.get_by_callsign`
  - Answers questions like:
    - *"Where is my flight now?"*
    - *"Is it climbing or descending?"*
  - Returns a grounded answer based on snapshot data
  - When user asks about other flights/issues, it calls the Ops Agent (A2A)

- **Ops Analyst Agent**
  - Uses:
    - `flights.list_region_snapshot`
    - `alerts.list_active`
  - Produces a concise ops-style summary:
    - number of flights
    - anomalies and their severity
    - most important flights to watch

- **Agent-to-Agent Communication**
  - Example query:
    > "My flight PGT83JD is in region_turkiye. Are there any other flights nearby having issues?"
  - Traveler Agent:
    - fetches user flight
    - triggers Ops Agent to get region anomalies
    - combines into final answer

---

### 4. Backend API (`agent_api.py`)

A **FastAPI** app that wraps the agent layer for the frontend. Runs on **port 8003**.

Endpoints:

- `POST /api/traveler_chat`
  - Body: `{ "region": "...", "callsign": "...", "question": "..." }`
  - Calls LangGraph traveler pipeline
  - Returns: `{ "answer": "..." }`

- `POST /api/traveler_status`
  - Body: `{ "region": "...", "callsign": "..." }`
  - Proxies MCP → fetches snapshot → finds that flight
  - Returns numeric info:
    ```json
    {
      "found": true,
      "flight": {
        "callsign": "...",
        "latitude": ...,
        "longitude": ...,
        "geo_altitude": ...,
        "velocity_mps": ...,
        "true_track_deg": ...,
        "on_ground": false
      }
    }
    ```

- `POST /api/ops_summary`
  - Body: `{ "region": "region_turkiye" }`
  - Calls Ops Analyst Agent
  - Returns: `{ "answer": "..." }`

- `GET /api/ops_snapshot?region=region_turkiye`
  - Proxies MCP `flights.list_region_snapshot`
  - Used to build Ops Mode table in frontend

CORS is enabled to allow `http://localhost` and `file://` usage.

---

### 5. Frontend (`index.html`)

A static **HTML + vanilla JS** UI with two tabs:

#### Traveler Mode

- Inputs:
  - Region (currently `region_turkiye`)
  - Flight callsign (e.g. `SWR9EX`, `PGT430F`)
  - Question textbox (pre-filled with:
    > "Where is my flight now, and is it climbing or descending?"
    )

- On "Ask Airspace Copilot":
  - Calls `/api/traveler_chat` → shows answer
  - Calls `/api/traveler_status` → fills "Flight details" panel:
    - Callsign
    - Latitude / Longitude
    - Altitude
    - Speed
    - Heading
    - On ground: Yes/No

- Screenshot: `report/travel_mode.png`

#### Ops Mode

- Inputs:
  - Region dropdown (`region_turkiye`)

- Buttons:
  - **Fetch Latest Snapshot**
    - GET `/api/ops_snapshot`
    - Shows:
      - `Snapshot time: ...`
      - `flights in region: N`
      - Table of first ~20 flights:
        - callsign, icao24, altitude, speed, on_ground
  - **Get Ops Summary**
    - POST `/api/ops_summary`
    - Shows natural-language ops summary

- Screenshot: `report/ops_mode.png`

---

## 📁 Suggested Folder Structure

Your folder should look roughly like:

```text
assignment3/
├─ agent_layer.py
├─ agent_api.py
├─ snapshot_server.py
├─ opensky_client.py          # (if used)
├─ requirements.txt
├─ .env                       # contains GROQ_API_KEY=...
├─ index.html                 # frontend
├─ data/
│  └─ snapshots/
│     ├─ region_turkiye.json
│     └─ (other regions if any)
├─ n8n_workflows/
│  ├─ workflowA_snapshot_fetch.json
│  └─ workflowB_webhook.json
├─ report/
│  └─ AgenticAI_Real_Time_Airspace_Copilot_with_Agentic__Multi_Agent_System_Ass3.pdf
└─ demo/
   └─ demo_video.mp4 (or link in README)

   ⚙️ Setup and Running
1. Create and activate virtual environment

cd assignment3

python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux/macOS:
source .venv/bin/activate

2. Install dependencies

pip install -r requirements.txt

Set up environment variables
Create a .env in the project root:

GROQ_API_KEY=your_groq_api_key_here


4. Run n8n (Docker)
Pull and run n8n (basic example):

docker run -it --rm \
  -p 5678:5678 \
  -v ~/.n8n:/home/node/.n8n \
  n8nio/n8n

Then:

Open http://localhost:5678
Import Workflow A and Workflow B from n8n_workflows/
Configure OpenSky HTTP node and file paths if needed
Turn on the Cron/Scheduler trigger (e.g. every 5 mins)
Activate the workflow

5. Run MCP Server
In a terminal (with venv active):
uvicorn snapshot_server:app --reload --host 0.0.0.0 --port 8002

6. Run Agent API
In another terminal:
uvicorn agent_api:app --reload --host 0.0.0.0 --port 8003

7. Open Frontend
Simply open index.html in your browser
or serve via: python -m http.server 8080 and open http://localhost:8080/index.html.

🧪 Example Queries
Traveler Mode
Region: region_turkiye
Callsign: SWR9EX
Question: Where is my flight now, and is it climbing or descending?
You should see:

A detailed natural-language answer
A filled Flight details panel with exact numbers
Ops Mode
Region: region_turkiye
Click Fetch Latest Snapshot
Click Get Ops Summary
You should see:

Snapshot time and flight count
Table of flights
Ops summary including anomalies (if any)


⚠️ Limitations
Only one region (region_turkiye) configured (assignment allows 1–3).
Anomaly rules are simple thresholds, not real safety models.
Only latest snapshot is stored (no long-term history).
No map visualisation (lat/lon shown numerically).
Ops agent truncates flights if token budget would be exceeded.

