
import time

import httpx
from fastapi import HTTPException
from supabase import create_client

from app.config.config import get_settings
from app.config.database import get_supabase
from app.schemas.auth import LoginResponse, MeResponse, ProfilUtilisateur

# Noms des tables de profil — un seul endroit à modifier si besoin
TABLE_ADMIN = "administrateur"
TABLE_AGRICULTEUR = "agriculteur"

_CACHE_TOKENS: dict[str, tuple[float, MeResponse]] = {}
_CACHE_TTL_S = 300
_CACHE_TAILLE_MAX = 500  # borne mémoire : purge complète au-delà


def invalider_cache_token(access_token: str | None = None) -> None:

    if access_token:
        _CACHE_TOKENS.pop(access_token, None)
    else:
        _CACHE_TOKENS.clear()


# ---------------------------------------------------------
# Recherche du profil métier à partir de l'UUID Supabase
# ---------------------------------------------------------
def _trouver_profil(id_uuid: str) -> tuple[str, ProfilUtilisateur]:

    supabase = get_supabase()

    for role, table in ((("administrateur"), TABLE_ADMIN), (("agriculteur"), TABLE_AGRICULTEUR)):
        result = supabase.table(table).select("*").eq("id_uuid", id_uuid).limit(1).execute()
        if result.data:
            return role, ProfilUtilisateur(**result.data[0])

    # Le compte existe dans auth.users mais n'est relié à aucun rôle
    raise HTTPException(
        status_code=403,
        detail="Ce compte n'est associé à aucun profil TERRA (ni administrateur, ni agriculteur).",
    )


# ---------------------------------------------------------
# 1) LOGIN : email + mot de passe → tokens + rôle + profil
# ---------------------------------------------------------
def login(email: str, mot_de_passe: str) -> LoginResponse:
 
    settings = get_settings()
    client_jetable = create_client(
        settings.supabase_url,
        # La clé anon suffit pour l'authentification (c'est son rôle)
        settings.supabase_anon_key or settings.supabase_service_key,
    )

    try:
        resultat = client_jetable.auth.sign_in_with_password(
            {"email": email, "password": mot_de_passe}
        )
    except Exception:
        # Supabase renvoie une erreur pour tout échec (mauvais mot de
        # passe, email inconnu…). On ne précise pas lequel : dire
        # « cet email existe » à un inconnu serait une fuite d'information.
        raise HTTPException(status_code=401, detail="Email ou mot de passe incorrect.")

    if resultat.session is None or resultat.user is None:
        raise HTTPException(status_code=401, detail="Email ou mot de passe incorrect.")

    # Authentifié ✔ — reste à savoir QUI il est pour TERRA
    role, profil = _trouver_profil(resultat.user.id)
    profil.email = resultat.user.email  # l'email vit dans auth.users

    return LoginResponse(
        access_token=resultat.session.access_token,
        refresh_token=resultat.session.refresh_token,
        role=role,
        profil=profil,
    )


# ---------------------------------------------------------
# 2) VÉRIFICATION : token Bearer → rôle + profil (avec cache)
# ---------------------------------------------------------
def verifier_token(access_token: str) -> MeResponse:

    # --- Chemin rapide : cache ---
    entree = _CACHE_TOKENS.get(access_token)
    if entree and entree[0] > time.monotonic():
        return entree[1]

    # --- Chemin lent : vérification Supabase ---
    try:
        # get_user(jwt) interroge Supabase sans modifier la session
        # du client partagé — pas besoin de client jetable ici.
        utilisateur = get_supabase().auth.get_user(access_token)
    except httpx.HTTPError:
        # Erreur RÉSEAU vers Supabase (timeout, coupure…) : la session
        # n'est pas en cause → 503 « réessayez », surtout pas 401 qui
        # déconnecterait l'utilisateur à tort.
        raise HTTPException(status_code=503, detail="Service d'authentification momentanément indisponible — réessayez.")
    except Exception as exc:
        # Les erreurs réseau enveloppées par gotrue (AuthRetryableError)
        # doivent aussi rester des 503, pas des 401.
        if "retryable" in exc.__class__.__name__.lower():
            raise HTTPException(status_code=503, detail="Service d'authentification momentanément indisponible — réessayez.")
        raise HTTPException(status_code=401, detail="Session invalide ou expirée — reconnectez-vous.")

    if utilisateur is None or utilisateur.user is None:
        raise HTTPException(status_code=401, detail="Session invalide ou expirée — reconnectez-vous.")

    role, profil = _trouver_profil(utilisateur.user.id)
    profil.email = utilisateur.user.email  # l'email vit dans auth.users
    reponse = MeResponse(role=role, profil=profil)

    # --- Mise en cache (avec borne mémoire) ---
    if len(_CACHE_TOKENS) >= _CACHE_TAILLE_MAX:
        _CACHE_TOKENS.clear()
    _CACHE_TOKENS[access_token] = (time.monotonic() + _CACHE_TTL_S, reponse)
    return reponse


# ---------------------------------------------------------
# 3) REFRESH : renouveler la session sans re-saisir le mot de passe
# ---------------------------------------------------------
def rafraichir(refresh_token: str) -> LoginResponse:

    settings = get_settings()
    client_jetable = create_client(
        settings.supabase_url,
        settings.supabase_anon_key or settings.supabase_service_key,
    )
    try:
        resultat = client_jetable.auth.refresh_session(refresh_token)
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="Service d'authentification momentanément indisponible — réessayez.")
    except Exception:
        raise HTTPException(status_code=401, detail="Session expirée — reconnectez-vous.")

    if resultat.session is None or resultat.user is None:
        raise HTTPException(status_code=401, detail="Session expirée — reconnectez-vous.")

    role, profil = _trouver_profil(resultat.user.id)
    profil.email = resultat.user.email  # l'email vit dans auth.users
    return LoginResponse(
        access_token=resultat.session.access_token,
        refresh_token=resultat.session.refresh_token,
        role=role,
        profil=profil,
    )
