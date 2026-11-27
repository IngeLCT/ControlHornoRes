"""HTTP/1.1 pequeno para asyncio, con limites y sin dependencias externas."""
import asyncio


class HTTPError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message
        super().__init__(message)
