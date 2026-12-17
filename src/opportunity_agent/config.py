from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    database_url: str = "sqlite:///./data/opportunities.db"
    llm_provider: str = "none"  # none, groq, gemini, openrouter, huggingface, openai-compatible
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""
    request_timeout_seconds: int = 20
    max_description_chars: int = 12_000
    max_response_bytes: int = 2_000_000
    http_max_retries: int = 2
    min_match_score: float = 0.25
    allowed_source_domains: str = ""
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
