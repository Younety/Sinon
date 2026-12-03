from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables prefixed SINON_ or from a local .env file."""

    model_config = SettingsConfigDict(env_prefix="SINON_", env_file=".env", extra="ignore")

    cdse_client_id: str = ""
    cdse_client_secret: str = ""
    hydroweb_api_key: str = ""  # hydroweb.next account > settings > API key
    db_path: str = ""  # empty: the user's data folder, see sinon.db.default_path
    llm_provider: str = "ollama"
    llm_api_key: str = ""
    llm_model: str = ""
    overpass_url: str = "https://overpass-api.de/api/interpreter"
    cache_dir: Path = Path("cache")


settings = Settings()
