from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Формат успешного ответа проверки состояния или готовности сервиса."""

    status: str
