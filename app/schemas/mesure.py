
from datetime import datetime

from pydantic import BaseModel, Field


class MesureCreate(BaseModel):
    id_capteur: int = Field(..., description="Capteur émetteur")
    donnees: dict = Field(
        ...,
        description='Grandeurs numériques : {"humidite": 27.6} ou {"temperature": 27.6, "humidite": 30}',
    )
    date: datetime | None = Field(None, description="Horodatage (défaut : maintenant)")


class MesureOut(BaseModel):

    id: int
    id_capteur: int
    date: datetime
    donnees: dict
