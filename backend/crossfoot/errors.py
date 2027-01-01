class DocumentError(Exception):
    """A file we cannot process, for a reason worth showing to the person who uploaded it.

    These are permanent. The worker does not retry them, unlike any other exception.
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message
