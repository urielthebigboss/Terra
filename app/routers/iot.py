import asyncio
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Header, status

from app.config.database import get_supabase
from app.schemas.iot import IotIngestPayload, IotIngestResponse
from app.services import alerte_expert, iot_service, moteur_expert
from app.services.mesure_service import extraire_grandeurs
from app.websocket.manager import manager

logger = logging.getLogger("terra.iot")

router = APIRouter(prefix="/api/v1/iot", tags=["IoT"])

# ---------------------------------------------------------
# Dépendance : authentification par clé device
# ---------------------------------------------------------
def require_device_key(x_device_key: str | None = Header(None)) -> None:
    iot_service.verifier_cle_device(x_device_key)


async def _declencher_moteur(id_parcelle: int) -> None:
    try:
        await moteur_expert.executer(ids_parcelles=[id_parcelle])
    except Exception as exc:  # noqa: BLE001 — tâche de fond, on log et on continue
        logger.warning("Moteur expert (post-ingestion parcelle %s) échoué : %s", id_parcelle, exc)


@router.post(
    "/ingest",
    response_model=IotIngestResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingestion d'un paquet de nœud (passerelle ESP32)",
    dependencies=[Depends(require_device_key)],
)
async def ingest(payload: IotIngestPayload, taches: BackgroundTasks) -> IotIngestResponse:
    # Service synchrone (Supabase bloquant) → to_thread pour ne pas geler la boucle asyncio
    id_parcelle, creees, ignorees, invalides = await asyncio.to_thread(iot_service.ingerer, payload)

    for m in creees:
        await manager.broadcast({
            "type": "mesure_update",
            "data": {"id": m.id, "id_capteur": m.id_capteur, "date": m.date.isoformat(), "donnees": m.donnees},
        })

    if creees:
        sb = get_supabase()
        stade = await asyncio.to_thread(moteur_expert.stade_actuel, sb, id_parcelle)
        for m in creees:
            grandeurs = extraire_grandeurs(m.type, m.donnees)
            await alerte_expert.verifier_mesure(sb, id_parcelle, grandeurs, stade)
    for champ, valeur in invalides:
        await alerte_expert.verifier_donnee_invalide(id_parcelle, champ, valeur)

    moteur_declenche = False
    if creees:
        taches.add_task(_declencher_moteur, id_parcelle)
        moteur_declenche = True

    return IotIngestResponse(
        status="ok" if creees else "aucune_mesure",
        node_id=payload.sensor_node_id,
        id_parcelle=id_parcelle,
        mesures_creees=creees,
        ignorees=ignorees,
        moteur_declenche=moteur_declenche,
    )

@router.get(
    "/ping",
    summary="Test de connectivité pour la passerelle",
    dependencies=[Depends(require_device_key)],
)
def ping() -> dict:
    from datetime import datetime, timezone

    return {"ok": True, "service": "terra-iot", "time": datetime.now(timezone.utc).isoformat()}
