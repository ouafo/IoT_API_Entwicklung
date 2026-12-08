"""Kaskadierende Standort- und Raumauswahl auf Basis von GET /api/BuildingHierarchy."""

from typing import Optional, Tuple
import streamlit as st
from api_client import APIClient


def render_hierarchy_selector(
    client: APIClient,
    key_prefix: str = "hier",
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Zeigt eine kaskadierende Auswahl (Campus -> Gebäude -> Etage -> Raum)
    plus optionale Direktsuche nach Raum-ID.
    Gibt (building_id, floor_id, room_id) zurück.
    """
    search_room = st.text_input(
        "Direkte Raumsuche (optional, z. B. A203 oder C1.003)",
        key=f"{key_prefix}_room_search",
    ).strip()

    odata_filter = f"RoomID eq '{search_room}'" if search_room else None
    response = client.get_building_hierarchy(odata_filter=odata_filter)
    campuses = response.get("value", [])

    if not campuses:
        st.warning(f"Kein passender Raum für '{search_room}' in der Hierarchie gefunden.")
        return None, None, None

    col1, col2, col3, col4 = st.columns(4)

    with col1:
        campus_map = {
            f"{c.get('Name') or c['CampusID']} ({c['CampusID']})": c
            for c in campuses
        }
        sel_campus_label = st.selectbox("Campus", list(campus_map.keys()), key=f"{key_prefix}_campus")
        campus = campus_map[sel_campus_label]

    buildings = campus.get("Buildings", [])
    if not buildings:
        return None, None, None

    with col2:
        bld_map = {f"Gebäude {b['BuildingID']}": b for b in buildings}
        sel_bld_label = st.selectbox("Gebäude", list(bld_map.keys()), key=f"{key_prefix}_bld")
        building = bld_map[sel_bld_label]

    floors = building.get("Floors", [])
    if not floors:
        return building["BuildingID"], None, None

    with col3:
        floor_map = {
            f"{f['FloorID']} – {f.get('Name') or f.get('Description') or ''}": f
            for f in floors
        }
        sel_floor_label = st.selectbox("Etage / Flur", list(floor_map.keys()), key=f"{key_prefix}_floor")
        floor = floor_map[sel_floor_label]

    rooms = floor.get("Rooms", [])
    if not rooms:
        st.info(f"Auf Etage {floor['FloorID']} sind aktuell keine Räume hinterlegt.")
        return building["BuildingID"], floor["FloorID"], None

    with col4:
        room_map = {
            f"{r['RoomID']} ({r.get('RoomType') or 'Raum'})": r
            for r in rooms
        }
        sel_room_label = st.selectbox("Raum", list(room_map.keys()), key=f"{key_prefix}_room")
        room = room_map[sel_room_label]

    return building["BuildingID"], floor["FloorID"], room["RoomID"]