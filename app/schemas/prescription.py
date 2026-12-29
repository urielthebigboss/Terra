
from datetime import date, datetime

from pydantic import BaseModel, Field


class PrescriptionCreate(BaseModel):

    id_parcelle: int = Field(..., description="Parcelle concernée")
    action: str = Field(..., min_length=3, description="Ce qu'il faut faire")
    justification: str | None = Field(None, description="Pourquoi cette action")
    volume_eau: float = Field(0, ge=0, description="Volume d'eau en litres")
    priorite: str = Field("moyenne", description="haute | moyenne | basse")


class PrescriptionOut(BaseModel):

    id: int
    id_parcelle: int
    date: date
    action: str
    justification: str | None = None
    volume_eau: float = 0
    priorite: str = "moyenne"
    etat: str = "a_faire"
    date_faite: date | None = None
    cree_le: datetime | None = None
    duree_irrigation_minutes: float | None = Field(
        None, description="Durée d'arrosage recommandée (minutes) — calculée par le moteur"
    )


