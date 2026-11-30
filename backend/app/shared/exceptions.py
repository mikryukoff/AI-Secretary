"""Базовая прикладная ошибка без привязки к HTTP-фреймворку."""


class ApplicationError(Exception):
    """Прикладная ошибка с публичным кодом, HTTP-статусом и деталями."""

    status_code = 400
    error_code = "application_error"

    def __init__(
        self, message: str, *, details: dict[str, object] | None = None
    ) -> None:
        """Сохраняет публичное сообщение ошибки и словарь деталей."""

        super().__init__(message)
        self.message = message
        self.details = details or {}
