import asyncio

from fastapi import APIRouter, Depends, Query

from app.routers.auth import utilisateur_courant
from app.schemas.auth import MeResponse
from app.schemas.parcelle import ParcelleCreate, ParcelleOut, ParcelleUpdate
from app.services import parcelle_service
from app.websocket.manager import manager

router = APIRouter(prefix="/api/v1/parcelles", tags=["Parcelles"])


@router.get("", response_model=list[ParcelleOut], summary="Mes parcelles (ou toutes pour l'admin)")
def lister(
    id_agriculteur: int | None = Query(None, description="Filtre admin : parcelles d'un agriculteur"),
    user: MeResponse = Depends(utilisateur_courant),
) -> list[ParcelleOut]:
    return parcelle_service.lister(user, id_agriculteur=id_agriculteur)


@router.post("", response_model=ParcelleOut, status_code=201, summary="Créer une parcelle (admin)")
async def creer(corps: ParcelleCreate, user: MeResponse = Depends(utilisateur_courant)) -> ParcelleOut:
    # Service synchrone (Supabase bloquant) → to_thread pour ne pas geler la boucle asyncio
    parcelle = await asyncio.to_thread(parcelle_service.creer, user, corps)
    await manager.broadcast({"type": "parcelle_update", "data": parcelle.model_dump(mode="json")})
    return parcelle


@router.get("/{id_parcelle}", response_model=ParcelleOut, summary="Détail d'une parcelle")
def obtenir(id_parcelle: int, user: MeResponse = Depends(utilisateur_courant)) -> ParcelleOut:
    return parcelle_service.obtenir(user, id_parcelle)


@router.patch("/{id_parcelle}", response_model=ParcelleOut, summary="Modifier une parcelle")
async def modifier(
    id_parcelle: int, corps: ParcelleUpdate, user: MeResponse = Depends(utilisateur_courant)
) -> ParcelleOut:
    parcelle = await asyncio.to_thread(parcelle_service.modifier, user, id_parcelle, corps)
    await manager.broadcast({"type": "parcelle_update", "data": parcelle.model_dump(mode="json")})
    return parcelle


@router.delete("/{id_parcelle}", status_code=204, summary="Supprimer une parcelle (admin)")
async def supprimer(id_parcelle: int, user: MeResponse = Depends(utilisateur_courant)) -> None:
    await asyncio.to_thread(parcelle_service.supprimer, user, id_parcelle)
    await manager.broadcast({"type": "parcelle_delete", "data": {"id": id_parcelle}})
