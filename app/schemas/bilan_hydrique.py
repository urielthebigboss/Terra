from datetime import date
from typing import Optional
from pydantic import BaseModel

class BilanHydriqueBase(BaseModel):
    id_parcelle: int
    date: date
    reserve_utile_sol: float
    etc: float
    pluie_effective: float
    irrigation: float
    stress_hydrique_cumule: float
    niveau_stress: str

class BilanHydriqueOut(BilanHydriqueBase):
    id: int
