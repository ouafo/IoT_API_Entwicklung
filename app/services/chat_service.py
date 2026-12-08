"""Ollama Chat-Service mit abgesichertem Tool-Routing für KICAGEM IoT-Daten."""

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from app.services.hierarchy_service import get_building_hierarchy

import httpx

from app.services.measurement_service import (
    get_all_rooms,
    get_measurements,
    get_room_measurement_bounds,
)
from app.services.weather_service import get_weather_measurements

logger = logging.getLogger("app")

OLLAMA_URL = "http://iwilki-2.campus.fh-ludwigshafen.de:11434/api/chat"
OLLAMA_MODEL = "gemma4:e2b"
CORE_SENSORS = ("temperature", "co2", "humidity", "power")


def normalize_building_id(raw_id: str | None) -> str | None:
    """Normalisiert Eingaben wie 'Gebäude A', 'ALL' oder '' auf 'A' bzw. None."""
    if not raw_id:
        return None
    cleaned = re.sub(r"^(gebäude|gebaeude|building)\s*", "", raw_id.strip(), flags=re.IGNORECASE)
    cleaned = cleaned.strip().upper()
    if not cleaned or cleaned in ("ALL", "ALLE", "NONE", "NULL"):
        return None
    return cleaned


def detect_anomalies(sensor_type: str, latest: float) -> str | None:
    """Kennzeichnet offensichtliche Mess- oder Komfortauffälligkeiten deterministisch."""
    if sensor_type == "temperature" and latest == 0.0:
        return "Auffälligkeit: 0.0 °C deutet auf Sensordefekt oder Verbindungsabbruch hin"
    if sensor_type == "temperature" and latest > 26.0:
        return "Erhöhte Raumtemperatur (> 26 °C)"
    if sensor_type == "co2" and latest > 1000.0:
        return "Erhöhte CO2-Konzentration (> 1000 ppm, Lüftungsbedarf)"
    if sensor_type == "humidity" and (latest < 30.0 or latest > 70.0):
        return "Luftfeuchtigkeit außerhalb des Komfortbereichs (30–70 %)"
    return None


def parse_router_decision(raw_content: str, user_msg: str) -> Dict[str, Any]:
    """Parst die Router-JSON-Antwort robust mit Fallback bei leerer/unvollständiger Ausgabe."""
    text = (raw_content or "").strip()
    if text:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                logger.warning(f"Router-JSON konnte nicht geparst werden: {text!r}")

    # Deterministisches Fallback anhand der Nutzerfrage
    q = user_msg.lower()
    building_match = re.search(r"gebäude\s*([abcm])\b", q)
    b_id = building_match.group(1).upper() if building_match else "ALL"

    room_match = re.search(r"\b([abcm]\d(?:\.\d{3}|\d{2})|mml\d)\b", user_msg, re.IGNORECASE)
    if room_match:
        return {
            "tool": "tool_get_room_summary",
            "room_id": room_match.group(1).upper(),
            "building_id": b_id,
            "sensor_type": "ALL",
            "hours_back": 24,
        }

    if any(w in q for w in ("bericht", "tagesbericht", "optimierung", "auffällig", "übersicht")):
        return {
            "tool": "tool_building_report",
            "room_id": "",
            "building_id": "A" if b_id == "ALL" else b_id,
            "sensor_type": "ALL",
            "hours_back": 24,
        }

    if "wetter" in q or "außen" in q:
        return {
            "tool": "tool_get_weather",
            "room_id": "",
            "building_id": "A" if b_id == "ALL" else b_id,
            "sensor_type": "ALL",
            "hours_back": 24,
        }

    sensor = "co2" if "co2" in q or "co₂" in q else "temperature"
    return {
        "tool": "tool_compare_rooms",
        "room_id": "",
        "building_id": b_id,
        "sensor_type": sensor,
        "hours_back": 24,
    }


async def _fetch_single_sensor_stats(
    room_id: str,
    building_id: str,
    sensor_type: str,
    hours_back: int,
) -> Dict[str, Any] | None:
    """Liest Kennzahlen für genau einen Raum und einen Sensortyp sicher aus."""
    try:
        _, latest = await get_room_measurement_bounds(
            room_id=room_id,
            building_id=building_id,
            sensor_type=sensor_type,
        )
        if not latest:
            return None

        start_dt = latest - timedelta(hours=hours_back)
        sample_limit = max(200, hours_back * 15)
        data = await get_measurements(
            room_id=room_id,
            building_id=building_id,
            sensor_type=sensor_type,
            start_time=start_dt,
            end_time=latest,
            limit=sample_limit,
            include_count=False,
        )
        if not data.value:
            return None

        vals = [m.MeasureContent for m in data.value]
        lat_v = round(vals[-1], 2)
        avg_v = round(sum(vals) / len(vals), 2)
        entry: Dict[str, Any] = {
            "latest": lat_v,
            "avg": avg_v,
            "min": round(min(vals), 2),
            "max": round(max(vals), 2),
            "unit": data.value[-1].MeasureUnitCode,
            "last_timestamp": data.value[-1].EndDateTime,
        }
        flag = detect_anomalies(sensor_type, lat_v)
        if flag:
            entry["warning"] = flag
        return entry
    except Exception as exc:
        logger.debug(f"Sensor {sensor_type} in Raum {room_id} übersprungen: {exc}")
        return None


# ------------------------------------------------------------
# 1. Abgesicherte Tool-Funktionen
# ------------------------------------------------------------

async def tool_list_rooms(building_id: str | None = None) -> Dict[str, Any]:
    """Listet verfügbare Räume inklusive Metadaten auf."""
    b_id = normalize_building_id(building_id)
    res = await get_all_rooms(building_id=b_id, limit=200, include_count=True)
    return {
        "building_filter": b_id,
        "total_rooms": len(res.value),
        "rooms": [r.model_dump() for r in res.value],
    }


async def tool_get_room_summary(
    room_id: str,
    sensor_type: str | None = None,
    hours_back: int = 24,
) -> Dict[str, Any]:
    """Liefert aktuelle und aggregierte Kennzahlen für einen einzelnen Raum."""
    rooms = await get_all_rooms(limit=500, include_count=False)
    room = next((r for r in rooms.value if r.RoomID.lower() == room_id.strip().lower()), None)
    if not room:
        return {"error": f"Raum '{room_id}' wurde nicht gefunden."}

    sensors_to_query = (
        (sensor_type,) if sensor_type and sensor_type != "ALL" else CORE_SENSORS
    )
    summary: Dict[str, Any] = {}
    for s_type in sensors_to_query:
        stats = await _fetch_single_sensor_stats(room.RoomID, room.BuildingID, s_type, hours_back)
        if stats:
            summary[s_type] = stats

    return {
        "room": room.model_dump(),
        "hours_back": hours_back,
        "metrics": summary,
    }

async def tool_get_building_hierarchy(
    building_id: str | None = None,
    room_id: str | None = None,
) -> Dict[str, Any]:
    """Liefert den Standortbaum Campus -> Gebäude -> Etagen -> Räume."""
    b_id = normalize_building_id(building_id)
    r_id = (room_id or "").strip() or None
    res = await get_building_hierarchy(building_id=b_id, room_id=r_id)
    return res.model_dump(by_alias=True, exclude_none=True)


async def tool_compare_rooms(
    sensor_type: str = "temperature",
    building_id: str | None = None,
    hours_back: int = 24,
) -> Dict[str, Any]:
    """Vergleicht alle Räume anhand eines Sensortyps."""
    b_id = normalize_building_id(building_id)
    s_type = sensor_type if sensor_type and sensor_type != "ALL" else "temperature"
    rooms = await get_all_rooms(building_id=b_id, limit=200, include_count=False)
    semaphore = asyncio.Semaphore(1)

    async def fetch_room(r: Any) -> Dict[str, Any] | None:
        async with semaphore:
            stats = await _fetch_single_sensor_stats(r.RoomID, r.BuildingID, s_type, hours_back)
            if not stats:
                return None
            return {"RoomID": r.RoomID, "BuildingID": r.BuildingID, **stats}

    results = await asyncio.gather(*(fetch_room(r) for r in rooms.value))
    comparison = [item for item in results if item is not None]
    comparison.sort(key=lambda x: x["latest"], reverse=True)

    return {
        "building_filter": b_id,
        "sensor_type": s_type,
        "hours_back": hours_back,
        "rooms_with_data": len(comparison),
        "ranking": comparison,
    }


async def tool_building_report(
    building_id: str | None = "A",
    hours_back: int = 24,
) -> Dict[str, Any]:
    """Erstellt eine vollständige Datenbasis (alle Kernsensoren + Wetter) für ein Gebäude."""
    b_id = normalize_building_id(building_id) or "A"
    rooms = await get_all_rooms(building_id=b_id, limit=200, include_count=False)
    semaphore = asyncio.Semaphore(1)

    async def fetch_full_room(r: Any) -> Dict[str, Any]:
        async with semaphore:
            sensors_summary: Dict[str, Any] = {}
            for s_type in CORE_SENSORS:
                stats = await _fetch_single_sensor_stats(r.RoomID, r.BuildingID, s_type, hours_back)
                if stats:
                    sensors_summary[s_type] = stats
            return {
                "RoomID": r.RoomID,
                "sensors": sensors_summary if sensors_summary else "keine Messdaten",
            }

    room_reports = await asyncio.gather(*(fetch_full_room(r) for r in rooms.value))
    w_res = await tool_get_weather(building_id=b_id, hours_back=hours_back)

    return {
        "building_id": b_id,
        "hours_back": hours_back,
        "total_rooms": len(rooms.value),
        "rooms": room_reports,
        "weather": w_res.get("weather_summary", {}),
    }


async def tool_get_weather(building_id: str = "A", hours_back: int = 24) -> Dict[str, Any]:
    """Liefert aktuelle Wetterdaten für ein Gebäude."""
    b_id = normalize_building_id(building_id) or "A"
    try:
        end_dt = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(hours=hours_back)
        res = await get_weather_measurements(
            building_id=b_id,
            start_time=start_dt,
            end_time=end_dt,
            limit=500,
            include_count=False,
        )
        by_sensor: Dict[str, List[float]] = {}
        for w in res.value:
            if w.MeasureContent is not None:
                by_sensor.setdefault(w.SensorTypeCode, []).append(w.MeasureContent)

        return {
            "building_id": b_id,
            "weather_summary": {
                k: {
                    "latest": round(v[-1], 2),
                    "min": round(min(v), 2),
                    "max": round(max(v), 2),
                }
                for k, v in by_sensor.items()
            },
        }
    except Exception as exc:
        logger.warning(f"Wetterdaten für Gebäude {b_id} nicht abrufbar: {exc}")
        return {"building_id": b_id, "weather_summary": {}, "note": str(exc)}


# ------------------------------------------------------------
# 2. Standardkonformes JSON-Schema (ohne null in enum)
# ------------------------------------------------------------

ROUTER_SCHEMA = {
    "type": "object",
    "properties": {
        "tool": {
            "type": "string",
            "enum": [
                "tool_building_report",
                "tool_compare_rooms",
                "tool_get_room_summary",
                "tool_list_rooms",
                "tool_get_weather",
                "tool_get_building_hierarchy",
                "none",
            ],
        },
        "room_id": {"type": "string"},
        "building_id": {
            "type": "string",
            "enum": ["A", "B", "C", "M", "OAI", "ALL"],
        },
        "sensor_type": {
            "type": "string",
            "enum": ["temperature", "co2", "humidity", "light", "motion", "power", "ALL"],
        },
        "hours_back": {"type": "integer"},
    },
    "required": ["tool", "room_id", "building_id", "sensor_type", "hours_back"],
}


async def ask_kicagem_assistant(history: List[Dict[str, Any]]) -> str:
    """Wählt das passende Tool, lädt reale DB-Daten und formuliert eine überprüfbare Antwort."""
    latest_user_msg = next(
        (m["content"] for m in reversed(history) if m.get("role") == "user"),
        "",
    )

    router_prompt = (
        "Tool-Router für IoT-Gebäudedaten der HWG Ludwigshafen. Wähle genau ein Tool:\n"
        "- 'tool_building_report': Tagesbericht, Gesamtübersicht eines Gebäudes (z. B. Gebäude A) "
        "oder Fragen nach Optimierungspotenzial und Auffälligkeiten.\n"
        "- 'tool_compare_rooms': Vergleich aller Räume nach genau einem Sensor (z. B. CO2 oder Temperatur).\n"
        "- 'tool_get_room_summary': Konkreter einzelner Raum (z. B. 'C1.003', 'A305').\n"
        "- 'tool_list_rooms': Liste vorhandener Räume/Gebäude.\n"
        "- 'tool_get_weather': Außentemperatur, Wind, Wetter.\n"
        "- 'none': Nur Begrüßung ohne Datenbezug.\n"
        "- 'tool_get_building_hierarchy': Campus-Aufbau, Gebäude, Etagen/Flure oder Suche, auf welcher Etage/in welchem Gebäude ein Raum liegt.\n"
        "Setze 'building_id' auf 'A', 'B', 'C', 'M' oder 'ALL'. "
        "Setze 'room_id' auf '' wenn kein einzelner Raum genannt ist. "
        "Setze 'sensor_type' auf 'ALL' bei Berichten, sonst auf den passenden Sensor. "
        "Standard für 'hours_back': 24."
    )

    async with httpx.AsyncClient(timeout=90.0) as client:
        route_resp = await client.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "messages": [
                    {"role": "system", "content": router_prompt},
                    {"role": "user", "content": latest_user_msg},
                ],
                "format": ROUTER_SCHEMA,
                "think": False,
                "stream": False,
                "keep_alive": "15m",
                "options": {"temperature": 0.0, "num_predict": 512},
            },
        )
        route_resp.raise_for_status()
        raw_decision = route_resp.json().get("message", {}).get("content", "")
        decision = parse_router_decision(raw_decision, latest_user_msg)
        logger.info(f"Chat-Router Entscheidung: {decision}")

        tool_name = decision.get("tool", "none")
        room_id = (decision.get("room_id") or "").strip()
        building_id = normalize_building_id(decision.get("building_id"))
        sensor_type = decision.get("sensor_type") or "ALL"
        hours_back = decision.get("hours_back") or 24

        tool_result: Dict[str, Any] = {}
        if tool_name == "tool_building_report":
            tool_result = await tool_building_report(
                building_id=building_id or "A",
                hours_back=hours_back,
            )
        elif tool_name == "tool_compare_rooms":
            tool_result = await tool_compare_rooms(
                sensor_type=sensor_type,
                building_id=building_id,
                hours_back=hours_back,
            )
        elif tool_name == "tool_get_room_summary" and room_id:
            tool_result = await tool_get_room_summary(
                room_id=room_id,
                sensor_type=sensor_type,
                hours_back=hours_back,
            )
        elif tool_name == "tool_list_rooms":
            tool_result = await tool_list_rooms(building_id=building_id)
        elif tool_name == "tool_get_weather":
            tool_result = await tool_get_weather(
                building_id=building_id or "A",
                hours_back=hours_back,
            )
        elif tool_name == "tool_get_building_hierarchy":
            tool_result = await tool_get_building_hierarchy(
            building_id=building_id,
            room_id=room_id,
             )

        answer_system_prompt = (
            "Du bist der KICAGEM IoT-Gebäudeassistent der HWG Ludwigshafen. "
            f"Aktuelles Datum/Uhrzeit (UTC): {datetime.now(timezone.utc).isoformat()}. "
            "Beantworte die Frage präzise, strukturiert und vollständig auf Deutsch auf Basis der Datenbankwerte. "
            "Weise auf enthaltene 'warning'-Hinweise (z. B. 0.0 °C Sensorfehler oder hohe CO2-Werte) explizit hin. "
            "Wiederhole Tabellenwerte danach nicht doppelt im Fließtext."
        )

        recent_history = history[-5:-1] if len(history) > 1 else []
        final_messages: List[Dict[str, Any]] = [
            {"role": "system", "content": answer_system_prompt},
            *recent_history,
        ]

        if tool_result:
            final_messages.append({
                "role": "user",
                "content": (
                    f"Frage: {latest_user_msg}\n\n"
                    f"Daten ({tool_name}):\n"
                    f"{json.dumps(tool_result, ensure_ascii=False, default=str)}"
                ),
            })
        else:
            final_messages.append({"role": "user", "content": latest_user_msg})

        final_resp = await client.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "messages": final_messages,
                "think": False,
                "stream": False,
                "keep_alive": "15m",
                "options": {"temperature": 0.2, "num_predict": 1200},
            },
        )
        final_resp.raise_for_status()
        answer_text = final_resp.json().get("message", {}).get("content", "")

        source_footer = (
            f"\n\n---\n*Datenbasis: `{tool_name}` | "
            f"Gebäude: `{building_id or 'Alle'}` | "
            f"Raum: `{room_id or 'Alle'}` | "
            f"Zeitraum: `{hours_back}h`*"
        )
        return answer_text + source_footer