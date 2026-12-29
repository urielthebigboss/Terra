
import asyncio

from fastapi import APIRouter, Depends, Query

from app.routers.auth import utilisateur_courant
from app.schemas.auth import MeResponse
from app.schemas.prescription import PrescriptionCreate, PrescriptionOut
from app.services import alerte_expert, prescription_service
from app.services.acces import get_parcelle_ou_404
from app.websocket.manager import manager

router = APIRouter(prefix="/api/v1/prescriptions", tags=["Prescriptions"])


@router.get("", response_model=list[PrescriptionOut], summary="Lister les prescriptions visibles")
def lister(
    id_parcelle: int | None = Query(None, description="Filtrer par parcelle"),
    etat: str | None = Query(None, description="a_faire | faite | ignoree"),
    limit: int = Query(100, ge=1, le=500),
    user: MeResponse = Depends(utilisateur_courant),
) -> list[PrescriptionOut]:
    return prescription_service.lister(user, id_parcelle=id_parcelle, etat=etat, limit=limit)


@router.post("", response_model=PrescriptionOut, status_code=201, summary="Créer une prescription (manuelle)")
async def creer(corps: PrescriptionCreate, user: MeResponse = Depends(utilisateur_courant)) -> PrescriptionOut:

    # Service synchrone (Supabase bloquant) → to_thread pour ne pas geler la boucle asyncio
    prescription = await asyncio.to_thread(prescription_service.creer, user, corps)
    await manager.broadcast({"type": "prescription_update", "data": prescription.model_dump(mode="json")})
    return prescription


@router.post(
    "/{id_prescription}/faite",
    response_model=PrescriptionOut,
    summary="Valider une mission (irrigation effectuée)",
)
async def marquer_faite(id_prescription: int, user: MeResponse = Depends(utilisateur_courant)) -> PrescriptionOut:
    prescription = await asyncio.to_thread(prescription_service.marquer_faite, user, id_prescription)
    await manager.broadcast({"type": "prescription_update", "data": prescription.model_dump(mode="json")})
    # Le compteur d'eau de la parcelle a changé → on pousse la parcelle
    try:
        parcelle = await asyncio.to_thread(get_parcelle_ou_404, prescription.id_parcelle)
        await manager.broadcast({"type": "parcelle_update", "data": parcelle})
        await alerte_expert.verifier_consommation(
            prescription.id_parcelle, prescription.volume_eau, parcelle.get("superficie")
        )
    except Exception:
        pass  # la diffusion est un confort, jamais bloquante
    return prescription
