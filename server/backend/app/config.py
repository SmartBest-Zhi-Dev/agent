from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = "mysql+pymysql://knowledge:knowledge@127.0.0.1/knowledge_chat"
    admin_password: str = "admin"
    data_dir: Path = ROOT / "data"
    ollama_url: str = "http://localhost:11434/v1"
    ollama_model: str = "qwen3.5:0.8b"


settings = Settings()
