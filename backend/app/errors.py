class Problem(Exception):
    """A public domain error that REST and MCP can translate independently."""

    def __init__(self, code, message, status=409, *, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details


def missing():
    return Problem("NOT_FOUND", "Resource not found", 404)


def unauthorized():
    return Problem("UNAUTHORIZED", "Invalid or missing credentials", 401)
