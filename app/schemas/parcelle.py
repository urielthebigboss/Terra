
from datetime import date, datetime

from pydantic import BaseModel, Field


class ParcelleCreate(BaseModel):

    nom: str = Field(..., min_length=1, description="Nom de la parcelle (ex. « Parcelle A »)")
    culture: str = Field("Tomate", description="Culture pratiquée")
    date_plantation: date = Field(..., description="Jour de plantation (suivi du cycle)")
    superficie: float | None = Field(None, gt=0, description="Superficie en hectares")
    nombre_plant: int | None = Field(None, ge=0, description="Nombre de plants sur la parcelle")
    lat: float | None = Field(None, description="Latitude (météo localisée)")
    lon: float | None = Field(None, description="Longitude")
    id_agriculteur: int = Field(..., description="Agriculteur propriétaire (attribution par l'admin)")


class ParcelleUpdate(BaseModel):

    nom: str | None = None
    culture: str | None = None
    date_plantation: date | None = None
    superficie: float | None = Field(None, gt=0)
    nombre_plant: int | None = Field(None, ge=0)
    lat: float | None = None
    lon: float | None = None
    etat: str | None = Field(None, description="active | archivee")
    id_agriculteur: int | None = Field(None, description="Réattribution (admin uniquement)")
    id_sol: int | None = None
    rendement_cible: float | None = None
    densite_plantation: int | None = None
    espacement_plants: float | None = None
    espacement_lignes: float | None = None
    type_irrigation: str | None = None
    debit_goutteur: float | None = None


class ParcelleOut(BaseModel):

    id: int
    id_agriculteur: int
    nom: str
    culture: str
    date_plantation: date
    superficie: float | None = None
    nombre_plant: int | None = None
    lat: float | None = None
    lon: float | None = None
    etat: str = "active"
    cree_le: datetime | None = None
    jour_actuel: int = Field(0, description="Jours écoulés depuis la plantation (calculé)")
    eau_utilisee: float | None = Field(
        None, description="Consommation d'eau totale (litres) — cumulée à chaque mission validée"
    )
    evaporation_mm: float | None = Field(
        None, description="Dernière évapotranspiration ETc calculée par le moteur expert (mm/jour)"
    )
    id_sol: int | None = None
    rendement_cible: float | None = None
    densite_plantation: int | None = None
    espacement_plants: float | None = None
    espacement_lignes: float | None = None
    type_irrigation: str | None = None
    debit_goutteur: float | None = None
    
    # Cycles d'irrigation et Chronomètre
    irrigation_cycle_actuel: int | None = Field(0, description="Cycle actuel de l'irrigation fractionnée")
    irrigation_cycles_total: int | None = Field(0, description="Nombre total de cycles prévus")
    date_seuil_critique: datetime | None = Field(None, description="Date estimée de la prochaine assec critique")
