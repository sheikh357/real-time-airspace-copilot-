from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pathlib import Path
import json
from typing import List, Dict, Any

# Import from your existing opensky_client
from opensky_client import REGIONS, fetch_flights, save_snapshot, SNAPSHOT_DIR

app = FastAPI(title="Flight Snapshot + MCP Server")


# ---------- Utilities to load stored snapshots ----------

def load_snapshot_file(region_name: str) -> Dict[str, Any]:
    path = SNAPSHOT_DIR / f"{region_name}.json"
    if not path.exists():
        raise FileNotFoundError(f"No snapshot found for region {region_name}")
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


# ---------- Simple anomaly detection rules ----------

def compute_anomalies_for_snapshot(snapshot: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Given a snapshot dict with "flights" list, return a list of anomaly dicts.

    Rules (you can tweak thresholds):
      - LOW_SPEED_HIGH_ALT: speed < 80 m/s AND geo_altitude > 8000 m
      - VERY_SLOW_IN_AIR: speed < 30 m/s AND on_ground == False
      - RAPID_DESCENT: vertical_rate_mps < -15 m/s
    """
    flights = snapshot.get("flights", [])
    region = snapshot.get("region", "unknown")
    anomalies: List[Dict[str, Any]] = []

    for f in flights:
        icao24 = f.get("icao24")
        callsign = f.get("callsign") or ""
        altitude = f.get("geo_altitude") or f.get("baro_altitude") or 0
        speed = f.get("velocity_mps") or 0
        vertical_rate = f.get("vertical_rate_mps") or 0
        on_ground = f.get("on_ground", False)

        # Rule 1: low speed at high altitude
        if speed < 80 and altitude > 8000:
            anomalies.append({
                "type": "LOW_SPEED_HIGH_ALT",
                "region": region,
                "icao24": icao24,
                "callsign": callsign,
                "reason": f"Low speed {speed:.1f} m/s at high altitude {altitude:.0f} m",
                "severity": "medium",
            })

        # Rule 2: very slow in air
        if (not on_ground) and speed < 30:
            anomalies.append({
                "type": "VERY_SLOW_IN_AIR",
                "region": region,
                "icao24": icao24,
                "callsign": callsign,
                "reason": f"Very low speed {speed:.1f} m/s while airborne",
                "severity": "low",
            })

        # Rule 3: rapid descent
        if vertical_rate < -15:
            anomalies.append({
                "type": "RAPID_DESCENT",
                "region": region,
                "icao24": icao24,
                "callsign": callsign,
                "reason": f"Rapid descent rate {vertical_rate:.1f} m/s",
                "severity": "high",
            })

    return anomalies


# ---------- Original endpoints ----------

@app.post("/update_region/{region_name}")
def update_region(region_name: str):
    """
    Trigger a fresh fetch from OpenSky for the given region,
    save snapshot JSON to disk, and return basic info.
    """
    if region_name not in REGIONS:
        raise HTTPException(status_code=400, detail="Unknown region name")

    cfg = REGIONS[region_name]

    flights = fetch_flights(
        cfg["min_lat"],
        cfg["max_lat"],
        cfg["min_lon"],
        cfg["max_lon"],
    )

    snapshot_path = save_snapshot(region_name, flights)

    return {
        "region": region_name,
        "saved_path": str(snapshot_path),
        "flight_count": len(flights),
    }


@app.get("/snapshot/{region_name}")
def get_snapshot(region_name: str):
    """
    Return the latest snapshot JSON (from file) for this region.
    """
    if region_name not in REGIONS:
        raise HTTPException(status_code=400, detail="Unknown region name")

    try:
        snapshot = load_snapshot_file(region_name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="No snapshot available yet")

    return JSONResponse(snapshot)


# ---------- MCP-style tool endpoints ----------

@app.get("/mcp/flights/list_region_snapshot")
def mcp_flights_list_region_snapshot(region: str = "region_turkiye"):
    """
    MCP tool: flights.list_region_snapshot(region)

    Returns the latest snapshot for the given region.
    """
    if region not in REGIONS:
        raise HTTPException(status_code=400, detail=f"Unknown region '{region}'")

    try:
        snapshot = load_snapshot_file(region)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"No snapshot available yet for {region}")

    return JSONResponse(snapshot)


@app.get("/mcp/flights/get_by_callsign")
def mcp_flights_get_by_callsign(region: str = "region_turkiye", callsign: str = ""):
    """
    MCP tool: flights.get_by_callsign(region, callsign)

    Returns the latest flight record that matches the given callsign (case-insensitive, trimmed).
    """
    if region not in REGIONS:
        raise HTTPException(status_code=400, detail=f"Unknown region '{region}'")
    if not callsign:
        raise HTTPException(status_code=400, detail="callsign parameter is required")

    callsign_norm = callsign.strip().upper()

    try:
        snapshot = load_snapshot_file(region)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"No snapshot available yet for {region}")

    flights = snapshot.get("flights", [])
    for f in flights:
        cs = (f.get("callsign") or "").strip().upper()
        if cs == callsign_norm:
            return JSONResponse({
                "region": region,
                "snapshot_timestamp_unix": snapshot.get("timestamp_unix"),
                "snapshot_timestamp_readable": snapshot.get("timestamp_readable"),
                "flight": f,
            })

    raise HTTPException(status_code=404, detail=f"No flight found with callsign '{callsign}' in region '{region}'")


@app.get("/mcp/alerts/list_active")
def mcp_alerts_list_active(region: str = "region_turkiye"):
    """
    MCP tool: alerts.list_active(region)

    Computes anomalies for the latest snapshot in the given region and returns them.
    """
    if region not in REGIONS:
        raise HTTPException(status_code=400, detail=f"Unknown region '{region}'")

    try:
        snapshot = load_snapshot_file(region)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"No snapshot available yet for {region}")

    anomalies = compute_anomalies_for_snapshot(snapshot)

    return {
        "region": region,
        "snapshot_timestamp_unix": snapshot.get("timestamp_unix"),
        "snapshot_timestamp_readable": snapshot.get("timestamp_readable"),
        "anomaly_count": len(anomalies),
        "anomalies": anomalies,
    }
# ---------- End of file ----------