"""
Step 1: Minimal OpenSky client that:
- Fetches flights for one or more regions (bounding boxes)
- Saves the latest snapshot to JSON files in data/snapshots/
"""

import json
import time
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests

# ========= 1) DEFINE REGIONS (you can change these later) =========
REGIONS: Dict[str, Dict[str, float]] = {
    # Example: around Türkiye (rough box)
    "region_turkiye": {
        "min_lat": 35.0,
        "max_lat": 45.0,
        "min_lon": 25.0,
        "max_lon": 45.0,
    },
    # You can add more boxes if you want
    "region_example2": {
        "min_lat": 45.0,
        "max_lat": 55.0,
        "min_lon": 5.0,
        "max_lon": 20.0,
    },
}

# Where snapshots will be stored
SNAPSHOT_DIR = Path("data/snapshots")
SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)


# ========= 2) OPEN SKY FETCH FUNC (based on your code) =========
def fetch_flights(min_lat: float, max_lat: float, min_lon: float, max_lon: float) -> List[Dict[str, Any]]:
    """
    Call OpenSky anonymous API with a bounding box and return list of flights.

    Returns:
        list[dict]: each dict has keys like icao24, callsign, lat, lon, altitude, etc.
    """
    url = "https://opensky-network.org/api/states/all"
    params = {
        "lamin": min_lat,
        "lamax": max_lat,
        "lomin": min_lon,
        "lomax": max_lon,
    }

    try:
        resp = requests.get(url, params=params, timeout=10)
    except requests.exceptions.RequestException as e:
        print(f"[ERROR] Network error while calling OpenSky: {e}")
        return []

    # Handle common errors
    if resp.status_code == 429:
        print("[ERROR] OpenSky rate limit reached (HTTP 429). Try again later.")
        return []
    if resp.status_code != 200:
        print(f"[ERROR] OpenSky returned HTTP {resp.status_code}: {resp.text[:200]}")
        return []

    data = resp.json()

    if not data or "states" not in data or data["states"] is None:
        print("[INFO] No flights returned in this area.")
        return []

    states = data["states"]
    flights: List[Dict[str, Any]] = []

    for s in states:
        # Be defensive: some elements can be None
        flight = {
            "icao24": s[0],
            "callsign": (s[1] or "").strip(),
            "origin_country": s[2],
            "time_position": s[3],
            "last_contact": s[4],
            "longitude": s[5],
            "latitude": s[6],
            "baro_altitude": s[7],
            "on_ground": s[8],
            "velocity_mps": s[9],
            "true_track_deg": s[10],
            "vertical_rate_mps": s[11],
            "geo_altitude": s[13],
            "squawk": s[14],
            "spi": s[15],
            "position_source": s[16],
        }
        flights.append(flight)

    return flights


def pretty_time(unix_ts: Optional[int]) -> str:
    """Convert Unix timestamp to readable string."""
    if unix_ts is None:
        return "N/A"
    return datetime.utcfromtimestamp(unix_ts).strftime("%Y-%m-%d %H:%M:%S UTC")


# ========= 3) SAVE SNAPSHOT TO JSON =========
def save_snapshot(region_name: str, flights: List[Dict[str, Any]]) -> Path:
    """
    Save latest snapshot for a region to data/snapshots/<region_name>.json
    """
    ts = int(time.time())
    snapshot = {
        "region": region_name,
        "timestamp_unix": ts,
        "timestamp_readable": pretty_time(ts),
        "flight_count": len(flights),
        "flights": flights,
    }

    out_path = SNAPSHOT_DIR / f"{region_name}.json"
    out_path.write_text(json.dumps(snapshot, indent=2))
    print(f"[INFO] Saved snapshot for {region_name} -> {out_path}")
    return out_path


# ========= 4) MAIN: FETCH + SAVE FOR ALL REGIONS =========
if __name__ == "__main__":
    print("=== OpenSky Snapshot Fetch ===")
    for region_name, cfg in REGIONS.items():
        print(f"\n[REGION] {region_name}")
        flights = fetch_flights(
            cfg["min_lat"], cfg["max_lat"],
            cfg["min_lon"], cfg["max_lon"],
        )
        print(f"  -> Flights found: {len(flights)}")

        # Optional: print a small preview
        for f in flights[:3]:
            print("    -----------------------------")
            print(f"    Callsign      : {f['callsign'] or '(unknown)'}")
            print(f"    ICAO24        : {f['icao24']}")
            print(f"    Country       : {f['origin_country']}")
            print(f"    Location      : lat={f['latitude']} lon={f['longitude']}")
            print(f"    Altitude (m)  : {f['geo_altitude']}")
            print(f"    On ground?    : {f['on_ground']}")
            print(f"    Speed (m/s)   : {f['velocity_mps']}")
            print(f"    Heading (deg) : {f['true_track_deg']}")
            print(f"    Vertical rate : {f['vertical_rate_mps']} m/s")

        # Save snapshot JSON (even if 0 flights, that’s fine)
        save_snapshot(region_name, flights)

    print("\nDone. Snapshots saved in data/snapshots/")
