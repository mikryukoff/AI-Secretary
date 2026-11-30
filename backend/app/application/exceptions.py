from backend.app.shared.exceptions import ApplicationError


class ServiceNotReadyError(ApplicationError):
    status_code = 503
    error_code = "service_not_ready"

    def __init__(self) -> None:
        super().__init__("Service is not ready")
