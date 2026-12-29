
from functools import lru_cache # permet de mémoriser le résultat d'une fonction
from pydantic_settings import BaseSettings, SettingsConfigDict #Il permet de configurer le comportement de BaseSettings.


class Settings(BaseSettings):

    # ---------- Supabase ----------
    supabase_url: str = ""          
    supabase_anon_key: str = ""     
    supabase_service_key: str = ""  

    # ---------- OpenWeather ----------
    openweather_api_key: str = ""   
    openweather_base_url: str = "https://api.openweathermap.org/data/2.5"

    # ---------- Localisation par défaut ----------
    default_lat: float = 6.8276
    default_lon: float = -5.2893

    # ---------- Synchronisation météo automatique ----------
    meteo_sync_minutes: int = 15

    # ---------- Moteur expert (aide à la décision d'irrigation) ----------
    moteur_expert_minutes: int = 5

    # ---------- Serveur ----------
    cors_origins: str = "http://localhost:5178,http://127.0.0.1:5178"

    # ---------- Ingestion IoT (passerelle ESP32 → backend) ----------
    iot_device_keys: str = ""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    @property #sert à transformer une méthode d'une classe en attribut
    def cors_origins_list(self) -> list[str]:
        """Transforme la chaîne CORS_ORIGINS en liste exploitable par FastAPI."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def iot_device_keys_set(self) -> set[str]:
        """Ensemble des clés device autorisées (comparaison O(1))."""
        return {k.strip() for k in self.iot_device_keys.split(",") if k.strip()}


@lru_cache # permet de mémoriser le résultat d'une fonction
def get_settings() -> Settings:
    return Settings()
