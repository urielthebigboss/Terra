
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    email: str = Field(..., description="Email du compte Supabase")
    mot_de_passe: str = Field(..., min_length=1, description="Mot de passe")


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1, description="Refresh token de la session")


class ProfilUtilisateur(BaseModel):

    id: int                # Clé primaire de la table métier (int4)
    id_uuid: str           # UUID du compte Supabase Auth (auth.users.id)
    nom: str               # Nom affiché dans l'interface
    email: str | None = None  # Email de connexion — vit dans auth.users
                              # (pas dans nos tables métier) ; injecté par
                              # auth_service depuis la session Supabase.


class LoginResponse(BaseModel):
    access_token: str      # JWT signé par Supabase (prouve l'identité)
    refresh_token: str     # Permet de renouveler l'access_token expiré
    token_type: str = "bearer"
    role: str              # "administrateur" ou "agriculteur"
    profil: ProfilUtilisateur


class MeResponse(BaseModel):

    role: str
    profil: ProfilUtilisateur
