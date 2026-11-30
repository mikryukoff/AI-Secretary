from backend.app.shared.exceptions import ApplicationError


class ServiceNotReadyError(ApplicationError):
    """Публичная ошибка 503 при недоступной БД или отсутствии vector."""

    status_code = 503
    error_code = "service_not_ready"

    def __init__(self) -> None:
        """Задаёт фиксированное сообщение без внутренних подробностей."""

        super().__init__("Service is not ready")
