"""API-Endpunkt für die Campus-Gebäude-Flur-Raum-Hierarchie."""

from typing import Optional
from fastapi import APIRouter, Depends, Query

from app.auth.basic_auth import verify_basic_auth
from app.config import settings
from app.models.hierarchy import BuildingHierarchyResponse
from app.services.hierarchy_service import get_building_hierarchy

router = APIRouter(prefix=settings.API_PREFIX, tags=["Building Hierarchy"])


@router.get(
    "/BuildingHierarchy",
    response_model=BuildingHierarchyResponse,
    response_model_exclude_none=True,
    summary="Campus-, Gebäude-, Etagen- und Raumhierarchie abrufen",
)
async def read_building_hierarchy(
    filter_expr: Optional[str] = Query(
        default=None,
        alias="$filter",
        description="OData-Filter, z. B. RoomID eq 'A203', BuildingID eq 'A' oder contains(RoomID, 'C1')",
    ),
    campus_id: Optional[str] = Query(default=None, description="Optionaler Filter nach CampusID (z. B. 1001)"),
    building_id: Optional[str] = Query(default=None, description="Optionaler Filter nach BuildingID (z. B. A)"),
    floor_id: Optional[str] = Query(default=None, description="Optionaler Filter nach FloorID (z. B. A2)"),
    room_id: Optional[str] = Query(default=None, description="Optionaler Filter nach RoomID (z. B. A203)"),
    count: bool = Query(default=False, alias="$count", description="Gesamtanzahl der Campus-Knoten zurückgeben"),
    _user: str = Depends(verify_basic_auth),
) -> BuildingHierarchyResponse:
    """
    Liefert die vollständige Standort-Hierarchie (`Campus -> Buildings -> Floors -> Rooms`).
    Wird ein Raum gefiltert (z. B. `?$filter=RoomID eq 'A203'`), wird ausschließlich der zugehörige Pfad zurückgegeben.
    """
    return await get_building_hierarchy(
        filter_expr=filter_expr,
        campus_id=campus_id,
        building_id=building_id,
        floor_id=floor_id,
        room_id=room_id,
        include_count=count,
    )