from typing import Optional
from pydantic import BaseModel

class SolBase(BaseModel):
    type_sol: str
    texture: str
    capacite_champ: float
    point_fletrissement: float
    densite_apparente: float
    porosite: float
    conductivite_hydraulique: float
    coefficient_infiltration: float
    coefficient_ruissellement: float
    profondeur_racinaire_effective: float

class SolOut(SolBase):
    id: int
