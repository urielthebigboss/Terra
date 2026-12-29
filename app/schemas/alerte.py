
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

ETATS_ALERTE = ("en_attente", "en_intervention", "repare", "cloture")


class AlerteOut(BaseModel):

    id: int
    date: datetime | None = None
    texte: str | None = None
    etat: str = "en_attente"
    id_capteur: int | None = None
    id_agriculteur: int | None = None
    id_administrateur: int | None = None   # admin qui a pris en charge


class AlerteUpdate(BaseModel):

    etat: str = Field(..., description=" | ".join(ETATS_ALERTE))

    @field_validator("etat")
    @classmethod
    def etat_valide(cls, v: str) -> str:
        if v not in ETATS_ALERTE:
            raise ValueError(f"État invalide — attendu : {', '.join(ETATS_ALERTE)}")
        return v
