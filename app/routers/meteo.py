
from fastapi import APIRouter, HTTPException, Query

from app.config.config import get_settings
from app.schemas.meteo import MeteoMesure, MeteoPrevision, MeteoSyncResponse
from app.services import meteo_service

router = APIRouter(prefix="/api/v1/meteo", tags=["Météo"])


@router.post("/sync", response_model=MeteoSyncResponse, summary="Synchroniser depuis OpenWeather")
async def sync_meteo(
    # Coordonnées optionnelles : sans elles, on utilise la localisation
    # par défaut du .env (DEFAULT_LAT / DEFAULT_LON)
    lat: float | None = Query(None, description="Latitude (défaut : .env)"),
    lon: float | None = Query(None, description="Longitude (défaut : .env)"),
    parcelle_id: str | None = Query(None, description="Parcelle à associer à la mesure"),
) -> MeteoSyncResponse:
    settings = get_settings()
    return await meteo_service.sync_meteo(
        lat=lat if lat is not None else settings.default_lat,
        lon=lon if lon is not None else settings.default_lon,
        parcelle_id=parcelle_id,
    )


@router.get("/actuelle", response_model=MeteoMesure, summary="Dernière mesure stockée")
def meteo_actuelle() -> MeteoMesure:
    mesure = meteo_service.get_derniere_mesure()
    if mesure is None:
        # Base vide → il faut lancer une première synchronisation
        raise HTTPException(
            status_code=404,
            detail="Aucune mesure en base. Lancez d'abord POST /api/v1/meteo/sync.",
        )
    return mesure


@router.get("/historique", response_model=list[MeteoMesure], summary="Historique des mesures")
def meteo_historique(
    # ge/le = garde-fous : entre 1 et 500 lignes par appel
    limit: int = Query(50, ge=1, le=500, description="Nombre de mesures à retourner"),
) -> list[MeteoMesure]:
    return meteo_service.get_historique_mesures(limit=limit)


@router.get("/previsions", response_model=list[MeteoPrevision], summary="Prévisions stockées")
def meteo_previsions() -> list[MeteoPrevision]:
    return meteo_service.get_previsions()
