
from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class AgriculteurCreate(BaseModel):
    """Corps de POST /agriculteurs — les identifiants que l'admin
    communiquera ensuite à l'agriculteur."""

    nom: str = Field(..., min_length=2, description="Nom affiché dans l'interface")
    email: str = Field(..., description="Email de connexion (compte Supabase Auth)")
    mot_de_passe: str = Field(..., min_length=6, description="Mot de passe initial (min. 6 caractères)")

    @field_validator("email")
    @classmethod
    def email_valide(cls, v: str) -> str:
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("Adresse email invalide.")
        return v.strip().lower()


class AgriculteurUpdate(BaseModel):
    nom: str | None = None
    mot_de_passe: str | None = Field(None, min_length=6, description="Nouveau mot de passe (réinitialisation)")


class AgriculteurOut(BaseModel):

    id: int
    id_uuid: str
    nom: str
    email: str | None = None       # colonne ajoutée par db/terra_tables.sql
    cree_le: datetime | None = None
