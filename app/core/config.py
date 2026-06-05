from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = "postgresql+asyncpg://postgres:password@localhost:5432/court_system"
    DATABASE_URL_SYNC: str = "postgresql+psycopg2://postgres:password@localhost:5432/court_system"
    REDIS_URL: str = "redis://localhost:6379/0"

    SECRET_KEY: str = "your-secret-key-here-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"

    UPLOAD_DIR: str = "./uploads"
    MAX_FILE_SIZE: int = 52428800
    ALLOWED_EXTENSIONS: str = ".pdf,.doc,.docx,.jpg,.jpeg,.png,.mp3,.mp4,.wav"

    SMTP_HOST: str = "smtp.example.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = "notification@court.gov.cn"
    SMTP_PASSWORD: str = "your-smtp-password"

    WEBSOCKET_PORT: int = 8001
    API_PORT: int = 8000
    API_V1_PREFIX: str = "/api/v1"

    CASE_COMPLEXITY_THRESHOLD: int = 60
    CASE_URGENCY_THRESHOLD: int = 70
    HIGH_RISK_SCORE: int = 80

    MAX_DIFFERENCES_FOR_REVIEW: int = 5
    JUDGMENT_DEVIATION_THRESHOLD: float = 0.3
    OVERDUE_EXECUTION_DAYS: int = 30
    CASE_BACKLOG_RATIO_THRESHOLD: float = 1.5

    DAILY_REPORT_HOUR: int = 1
    DAILY_REPORT_MINUTE: int = 0

    @property
    def allowed_extensions_list(self) -> List[str]:
        return [ext.strip().lower() for ext in self.ALLOWED_EXTENSIONS.split(",")]


settings = Settings()
