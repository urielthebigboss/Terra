

from functools import lru_cache # permet de mémoriser le résultat d'une fonction

from supabase import Client, create_client

from app.config.config import get_settings


@lru_cache
def get_supabase() -> Client:
    settings = get_settings()

    # Garde-fou : message clair si le .env n'est pas rempli
    if not settings.supabase_url:
        raise RuntimeError(
            "SUPABASE_URL manquant dans le .env"
        )

    key = settings.supabase_service_key or settings.supabase_anon_key
    if not key:
        raise RuntimeError(
            "Aucune clé Supabase trouvée renseignez SUPABASE_SERVICE_KEY (ou SUPABASE_ANON_KEY) dans .env."
        )

    return create_client(settings.supabase_url, key)
