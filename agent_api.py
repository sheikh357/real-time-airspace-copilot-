from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import requests

from agent_layer import run_traveler_query_text, run_ops_query_text

MCP_BASE_URL = "http://127.0.0.1:8002"  # snapshot_server.py


app = FastAPI(title="Airspace Copilot Agent API")

# Allow calls from browser (file:// or http://localhost)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class TravelerChatRequest(BaseModel):
    region: str
    callsign: str
    question: str


class OpsSummaryRequest(BaseModel):
    region: str


class TravelerStatusRequest(BaseModel):
    region: str
    callsign: str


@app.post("/api/traveler_chat")
def traveler_chat(req: TravelerChatRequest):
    """
    Traveler mode: answer question about a specific flight.
    Uses the multi-agent graph under the hood.
    """
    user_text = f"My flight {req.callsign.strip()} is in {req.region}. {req.question.strip()}"
    try:
        answer = run_traveler_query_text(user_text)
    except Exception as e:
        # Avoid 500, always return JSON so frontend doesn't see "Failed to fetch"
        answer = f"Backend error while answering traveler question: {e}"
    return {"answer": answer}


@app.post("/api/traveler_status")
def traveler_status(req: TravelerStatusRequest):
    """
    Traveler mode: return structured numeric status for a single flight
    (lat, lon, altitude, speed, heading), based on the latest region snapshot.

    Implementation:
    - Call MCP tool flights.list_region_snapshot via /mcp/flights/list_region_snapshot
    - Search for the flight by callsign locally (case-insensitive, trimmed)
    """
    # 1) Get latest snapshot for the region from MCP server
    try:
        resp = requests.get(
            f"{MCP_BASE_URL}/mcp/flights/list_region_snapshot",
            params={"region": req.region},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Error contacting MCP server for snapshot: {e}",
        )

    flights = data.get("flights", [])
    if not flights:
        raise HTTPException(
            status_code=404,
            detail="No flights found in latest snapshot for this region.",
        )

    target = req.callsign.strip().upper()
    found = None
    for f in flights:
        cs = (f.get("callsign") or "").strip().upper()
        if cs == target:
            found = f
            break

    if not found:
        raise HTTPException(
            status_code=404,
            detail=f"Flight {req.callsign} not found in latest snapshot.",
        )

    return {"flight": found}


@app.post("/api/ops_summary")
def ops_summary(req: OpsSummaryRequest):
    """
    Ops mode: ask for a region-wide summary.
    Uses the Ops Analyst Agent directly.
    """
    try:
        answer = run_ops_query_text(req.region)
    except Exception as e:
        answer = f"Backend error while generating ops summary: {e}"
    return {"answer": answer}


@app.get("/api/ops_snapshot")
def ops_snapshot(region: str = "region_turkiye"):
    """
    Ops mode: get raw region snapshot (for simple table in frontend).
    Proxies the MCP server.
    """
    try:
        resp = requests.get(
            f"{MCP_BASE_URL}/mcp/flights/list_region_snapshot",
            params={"region": region},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Error fetching snapshot from MCP server: {e}",
        )

