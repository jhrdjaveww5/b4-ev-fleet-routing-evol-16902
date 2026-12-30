"""Shared error types and their HTTP mapping.

Domain modules raise small typed errors. The API layer converts them to
stable wire codes through this module so clients can rely on the code
string even when the human readable detail changes.
"""


class FleetError(ValueError):
    """Base class carrying a wire code and an HTTP status."""

    code = "fleet_error"
    status_code = 422

    def __init__(self, detail, code=None, status_code=None):
        super().__init__(detail)
        self.detail = str(detail)
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code

    def as_body(self):
        return {"error": self.code, "detail": self.detail}


class ValidationProblem(FleetError):
    code = "invalid_request"
    status_code = 422


class MissingFieldProblem(FleetError):
    code = "missing_field"
    status_code = 422

    def __init__(self, field_name):
        super().__init__("missing field: %s" % field_name)
        self.field_name = field_name


class UnknownResourceProblem(FleetError):
    code = "not_found"
    status_code = 404

    def __init__(self, resource, identifier):
        super().__init__("%s not found: %s" % (resource, identifier))
        self.resource = resource
        self.identifier = identifier


class ConflictProblem(FleetError):
    code = "conflict"
    status_code = 409


class CapacityProblem(FleetError):
    code = "capacity_exceeded"
    status_code = 422


class UpstreamProblem(FleetError):
    code = "upstream_unavailable"
    status_code = 503


_STATUS_BY_CODE = {
    "invalid_request": 422,
    "missing_field": 422,
    "not_found": 404,
    "conflict": 409,
    "bay_conflict": 409,
    "soc_floor_breach": 422,
    "no_feasible_route": 422,
    "capacity_exceeded": 422,
    "upstream_unavailable": 503,
}


def status_for_code(code, default=422):
    """Look up the HTTP status registered for a wire code."""
    return _STATUS_BY_CODE.get(code, default)


def error_body(exc):
    """Convert an exception into a (status, body) pair for the API."""
    if isinstance(exc, FleetError):
        return exc.status_code, exc.as_body()
    if isinstance(exc, KeyError):
        field_name = exc.args[0] if exc.args else "unknown"
        problem = MissingFieldProblem(field_name)
        return problem.status_code, problem.as_body()
    code = getattr(exc, "code", None)
    status = getattr(exc, "status_code", None)
    if code and status:
        return status, {"error": code, "detail": str(exc)}
    if isinstance(exc, ValueError):
        return 422, {"error": "invalid_request", "detail": str(exc)}
    return 500, {"error": "internal_error", "detail": "unexpected service error"}


def is_client_error(status):
    return 400 <= int(status) < 500


def is_retryable(status):
    return int(status) in (408, 429, 502, 503, 504)
