from backend.app.shared.exceptions import ApplicationError


class InvalidInputError(ApplicationError):
    """Сообщает о нарушении контракта входных данных сценария."""

    status_code = 422
    error_code = "invalid_input"


class RecordNotFoundError(ApplicationError):
    """Сообщает, что запись отсутствует в доступной области."""

    status_code = 404
    error_code = "record_not_found"


class RecordConflictError(ApplicationError):
    """Сообщает о конфликтующей записи или изменившейся связи при вставке."""

    status_code = 409
    error_code = "record_conflict"


class ServiceNotReadyError(ApplicationError):
    """Публичная ошибка 503 при недоступной БД или отсутствии vector."""

    status_code = 503
    error_code = "service_not_ready"

    def __init__(self) -> None:
        """Задаёт фиксированное сообщение без внутренних подробностей."""

        super().__init__("Service is not ready")
