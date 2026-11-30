"""Базовая прикладная ошибка без привязки к HTTP-фреймворку."""


class ApplicationError(Exception):
    status_code = 400
    error_code = "application_error"

    def __init__(
        self, message: str, *, details: dict[str, object] | None = None
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}
