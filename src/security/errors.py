class SecurityError(Exception):
    def __init__(self, reason_code: str, message: str, *, status_code: int = 401, claim: str | None = None):
        super().__init__(message)
        # Name of the claim a denial is about (never a claim value); safe to log.
        self.claim = claim
        self.reason_code = reason_code
        self.status_code = status_code
