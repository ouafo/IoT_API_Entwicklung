"""Pydantic-Modelle für die Campus-Gebäude-Flur-Raum-Hierarchie (OData-kompatibel)."""

from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field


class HierarchyRoomNode(BaseModel):
    """Raum-Knoten innerhalb einer Etage."""

    RoomID: str
    FloorID: Optional[str] = None
    BuildingID: Optional[str] = None
    RoomType: Optional[str] = None
    Capacity: Optional[int] = None
    Description: Optional[str] = None
    Area: Optional[float] = None
    WindowCount: Optional[int] = None
    Orientation: Optional[str] = None


class HierarchyFloorNode(BaseModel):
    """Etagen-/Flur-Knoten innerhalb eines Gebäudes."""

    FloorID: str
    BuildingID: str
    FloorNumber: Optional[int] = None
    Name: Optional[str] = None
    Description: Optional[str] = None
    Rooms: List[HierarchyRoomNode] = Field(default_factory=list)


class HierarchyBuildingNode(BaseModel):
    """Gebäude-Knoten innerhalb eines Campus."""

    BuildingID: str
    CampusID: str
    Address: Optional[str] = None
    ConstructionYear: Optional[int] = None
    FloorCount: Optional[int] = None
    Floors: List[HierarchyFloorNode] = Field(default_factory=list)


class HierarchyCampusNode(BaseModel):
    """Wurzelknoten Campus (z. B. 1001 / Ernst-Boehe-Straße)."""

    CampusID: str
    Name: Optional[str] = None
    Address: Optional[str] = None
    Buildings: List[HierarchyBuildingNode] = Field(default_factory=list)


class BuildingHierarchyResponse(BaseModel):
    """OData-Antwortstruktur für GET /api/BuildingHierarchy."""

    model_config = ConfigDict(populate_by_name=True)

    odata_context: str = Field(alias="@odata.context")
    odata_count: Optional[int] = Field(default=None, alias="@odata.count")
    value: List[HierarchyCampusNode] = Field(default_factory=list)