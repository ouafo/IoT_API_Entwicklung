"""Service-Logik für den Aufbau und die Filterung der BuildingHierarchy."""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from app.database import connection
from app.exceptions import DatabaseException, FilterException
from app.models.hierarchy import (
    BuildingHierarchyResponse,
    HierarchyBuildingNode,
    HierarchyCampusNode,
    HierarchyFloorNode,
    HierarchyRoomNode,
)

logger = logging.getLogger("app")


def _clean_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def _to_int(val: Any) -> Optional[int]:
    if val is None or str(val).strip() == "":
        return None
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return None


def _to_float(val: Any) -> Optional[float]:
    if val is None or str(val).strip() == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _fetch_table_rows(cur: Any, table_name: str) -> List[Tuple[Dict[str, Any], Tuple[Any, ...]]]:
    """Lädt alle Zeilen einer Tabelle aus end_users samt Spalten-Dict und Positions-Tupel."""
    cur.execute(f"SELECT * FROM end_users.{table_name}")
    col_names = [desc[0].lower() for desc in cur.description]
    rows = cur.fetchall()
    return [(dict(zip(col_names, r)), r) for r in rows]


def _map_campus(col: Dict[str, Any], raw: Tuple[Any, ...]) -> HierarchyCampusNode:
    campus_id = _clean_str(col.get("campus_id") or col.get("id") or (raw[0] if len(raw) > 0 else None)) or "unknown"
    name = _clean_str(col.get("name") or col.get("campus_name") or (raw[2] if len(raw) > 2 else None))
    address = _clean_str(col.get("address") or col.get("street") or (raw[3] if len(raw) > 3 else None))
    return HierarchyCampusNode(CampusID=campus_id, Name=name, Address=address)


def _map_building(col: Dict[str, Any], raw: Tuple[Any, ...]) -> HierarchyBuildingNode:
    building_id = _clean_str(col.get("building_id") or col.get("id") or (raw[0] if len(raw) > 0 else None)) or "unknown"
    campus_id = _clean_str(col.get("campus_id") or (raw[1] if len(raw) > 1 else None)) or "1001"
    address = _clean_str(col.get("address") or (raw[2] if len(raw) > 2 else None))
    year = _to_int(col.get("construction_year") or col.get("build_year") or col.get("year") or (raw[3] if len(raw) > 3 else None))
    floors = _to_int(col.get("floor_count") or col.get("floors") or (raw[4] if len(raw) > 4 else None))
    return HierarchyBuildingNode(
        BuildingID=building_id,
        CampusID=campus_id,
        Address=address,
        ConstructionYear=year,
        FloorCount=floors,
    )


def _map_floor(col: Dict[str, Any], raw: Tuple[Any, ...]) -> HierarchyFloorNode:
    floor_id = _clean_str(col.get("floor_id") or col.get("id") or (raw[0] if len(raw) > 0 else None)) or "unknown"
    building_id = _clean_str(col.get("building_id") or (raw[1] if len(raw) > 1 else None)) or "unknown"
    floor_num = _to_int(col.get("floor_number") if "floor_number" in col else (col.get("level") if "level" in col else (raw[2] if len(raw) > 2 else None)))
    desc = _clean_str(col.get("description") or col.get("department") or (raw[3] if len(raw) > 3 else None))
    name = _clean_str(col.get("name") or col.get("floor_name") or (raw[5] if len(raw) > 5 else None))
    return HierarchyFloorNode(
        FloorID=floor_id,
        BuildingID=building_id,
        FloorNumber=floor_num,
        Name=name,
        Description=desc,
    )


def _map_room(col: Dict[str, Any], raw: Tuple[Any, ...]) -> HierarchyRoomNode:
    room_id = _clean_str(col.get("room_id") or col.get("id") or (raw[0] if len(raw) > 0 else None)) or "unknown"
    floor_id = _clean_str(col.get("floor_id") or (raw[1] if len(raw) > 1 else None))
    room_type = _clean_str(col.get("room_type") or col.get("type") or (raw[2] if len(raw) > 2 else None))
    capacity = _to_int(col.get("capacity") if "capacity" in col else (raw[3] if len(raw) > 3 else None))
    desc = _clean_str(col.get("description") or col.get("equipment") or (raw[4] if len(raw) > 4 else None))
    area = _to_float(col.get("area") if "area" in col else (raw[6] if len(raw) > 6 else None))
    windows = _to_int(col.get("window_count") if "window_count" in col else (raw[7] if len(raw) > 7 else None))
    orientation = _clean_str(col.get("orientation") or col.get("direction") or (raw[11] if len(raw) > 11 else None))
    return HierarchyRoomNode(
        RoomID=room_id,
        FloorID=floor_id,
        RoomType=room_type,
        Capacity=capacity,
        Description=desc,
        Area=area,
        WindowCount=windows,
        Orientation=orientation,
    )


def parse_hierarchy_odata_filter(filter_expr: Optional[str]) -> Dict[str, Tuple[str, str]]:
    """
    Parst einfache OData-$filter-Ausdrücke für BuildingHierarchy:
    - RoomID eq 'A203' / contains(RoomID, 'C1')
    - FloorID eq 'A2'
    - BuildingID eq 'A'
    - CampusID eq '1001' oder CampusID eq 1001
    """
    parsed: Dict[str, Tuple[str, str]] = {}
    if not filter_expr or not filter_expr.strip():
        return parsed

    parts = re.split(r"\s+and\s+", filter_expr.strip(), flags=re.IGNORECASE)
    allowed_fields = {
        "roomid": "RoomID",
        "floorid": "FloorID",
        "buildingid": "BuildingID",
        "campusid": "CampusID",
    }

    for part in parts:
        part = part.strip()
        eq_match = re.match(r"^([A-Za-z_]+)\s+eq\s+'?([^']+)'?$", part, flags=re.IGNORECASE)
        if eq_match:
            field_raw, val = eq_match.group(1).lower(), eq_match.group(2).strip()
            if field_raw not in allowed_fields:
                raise FilterException(f"Nicht unterstütztes Filterfeld in BuildingHierarchy: '{eq_match.group(1)}'")
            parsed[allowed_fields[field_raw]] = ("eq", val)
            continue

        contains_match = re.match(
            r"^contains\(\s*([A-Za-z_]+)\s*,\s*'([^']+)'\s*\)$",
            part,
            flags=re.IGNORECASE,
        )
        if contains_match:
            field_raw, val = contains_match.group(1).lower(), contains_match.group(2).strip()
            if field_raw not in allowed_fields:
                raise FilterException(f"Nicht unterstütztes Filterfeld in BuildingHierarchy: '{contains_match.group(1)}'")
            parsed[allowed_fields[field_raw]] = ("contains", val)
            continue

        raise FilterException(
            f"Ungültiger OData-$filter '{part}'. Beispiel: RoomID eq 'A203' oder BuildingID eq 'A'"
        )

    return parsed


def _matches(candidate: Optional[str], condition: Optional[Tuple[str, str]]) -> bool:
    if not condition:
        return True
    if not candidate:
        return False
    op, target = condition
    if op == "eq":
        return candidate.lower() == target.lower()
    if op == "contains":
        return target.lower() in candidate.lower()
    return False


async def get_building_hierarchy(
    filter_expr: Optional[str] = None,
    campus_id: Optional[str] = None,
    building_id: Optional[str] = None,
    floor_id: Optional[str] = None,
    room_id: Optional[str] = None,
    include_count: bool = False,
) -> BuildingHierarchyResponse:
    """Erstellt den verschachtelten Baum Campus -> Buildings -> Floors -> Rooms."""
    conditions = parse_hierarchy_odata_filter(filter_expr)
    if campus_id:
        conditions["CampusID"] = ("eq", campus_id.strip())
    if building_id:
        conditions["BuildingID"] = ("eq", building_id.strip())
    if floor_id:
        conditions["FloorID"] = ("eq", floor_id.strip())
    if room_id:
        conditions["RoomID"] = ("eq", room_id.strip())

    has_room_filter = "RoomID" in conditions
    has_floor_filter = "FloorID" in conditions
    has_building_filter = "BuildingID" in conditions

    conn = None
    try:
        conn = connection.get_conn()
        cur = conn.cursor()

        campuses = [_map_campus(c, r) for c, r in _fetch_table_rows(cur, "campus")]
        buildings = [_map_building(c, r) for c, r in _fetch_table_rows(cur, "building")]
        floors = [_map_floor(c, r) for c, r in _fetch_table_rows(cur, "floor")]
        rooms = [_map_room(c, r) for c, r in _fetch_table_rows(cur, "room")]
    except Exception as exc:
        logger.error("Fehler beim Laden der BuildingHierarchy", exc_info=exc)
        raise DatabaseException(
            message="Failed to query building hierarchy",
            detail=str(exc),
        ) from exc
    finally:
        if conn is not None:
            connection.put_conn(conn)

    # Sortierung für konsistente Darstellung
    campuses.sort(key=lambda c: c.CampusID)
    buildings.sort(key=lambda b: b.BuildingID)
    floors.sort(key=lambda f: (f.BuildingID, f.FloorNumber if f.FloorNumber is not None else 999, f.FloorID))
    rooms.sort(key=lambda r: r.RoomID)

    # Index für schnellen Lookup BuildingID pro FloorID
    floor_to_building: Dict[str, str] = {f.FloorID: f.BuildingID for f in floors}

    # 1. Räume nach FloorID gruppieren (inkl. RoomID-Filter)
    rooms_by_floor: Dict[str, List[HierarchyRoomNode]] = {}
    for rm in rooms:
        if not _matches(rm.RoomID, conditions.get("RoomID")):
            continue
        rm.BuildingID = floor_to_building.get(rm.FloorID or "")
        if rm.FloorID:
            rooms_by_floor.setdefault(rm.FloorID, []).append(rm)

    # 2. Floors nach BuildingID gruppieren
    floors_by_building: Dict[str, List[HierarchyFloorNode]] = {}
    for fl in floors:
        if not _matches(fl.FloorID, conditions.get("FloorID")):
            continue
        fl.Rooms = rooms_by_floor.get(fl.FloorID, [])
        # Wenn konkret nach einem Raum gesucht wird: nur Flure mit Treffern behalten
        if has_room_filter and not fl.Rooms:
            continue
        floors_by_building.setdefault(fl.BuildingID, []).append(fl)

    # 3. Buildings nach CampusID gruppieren
    buildings_by_campus: Dict[str, List[HierarchyBuildingNode]] = {}
    for bld in buildings:
        if not _matches(bld.BuildingID, conditions.get("BuildingID")):
            continue
        bld.Floors = floors_by_building.get(bld.BuildingID, [])
        # Bei Raum- oder Flurfilter nur Gebäude mit passenden Unterknoten behalten
        if (has_room_filter or has_floor_filter) and not bld.Floors:
            continue
        buildings_by_campus.setdefault(bld.CampusID, []).append(bld)

    # 4. Finale Campus-Liste zusammenstellen
    result_campuses: List[HierarchyCampusNode] = []
    for cmp in campuses:
        if not _matches(cmp.CampusID, conditions.get("CampusID")):
            continue
        cmp.Buildings = buildings_by_campus.get(cmp.CampusID, [])
        if (has_room_filter or has_floor_filter or has_building_filter) and not cmp.Buildings:
            continue
        result_campuses.append(cmp)

    return BuildingHierarchyResponse(
        **{
            "@odata.context": "/api/$metadata#BuildingHierarchy",
            "@odata.count": len(result_campuses) if include_count else None,
            "value": result_campuses,
        }
    )