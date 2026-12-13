from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./freedium_intelligence.db"
    openai_api_key: str = ""
    openai_model: str = "gpt-4.1-mini"
    wechat_webhook: str = ""
    intelligence_admin_token: str = ""
    mcp_bearer_token: str = ""
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    poll_interval_seconds: int = 300
    demo_mode: bool = True
    # A missing setting preserves existing installations with operator-supplied feeds.
    # In new configurations an explicitly empty list means manual reading only.
    feed_collection_sources: str | None = None
    rss_medium: str = ""
    rss_nyt: str = ""
    rss_washington_post: str = ""
    rss_bloomberg: str = ""
    rss_reuters: str = ""
    rss_economist: str = ""
    rss_ft: str = ""
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
