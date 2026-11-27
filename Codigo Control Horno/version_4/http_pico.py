"""HTTP/1.1 pequeno para asyncio, con limites y sin dependencias externas."""
import asyncio


class HTTPError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message
        super().__init__(message)


async def read_head(reader, limit=4096):
    data = bytearray()
    while True:
        split = data.find(b"\r\n\r\n")
        if split >= 0:
            if split + 4 > limit:
                raise HTTPError(431, "Cabeceras demasiado grandes")
            head = bytes(data[:split]).decode("utf-8")
            lines = head.split("\r\n")
            headers = {}
            for line in lines[1:]:
                if ":" not in line:
                    raise HTTPError(400, "Cabecera invalida")
                key, value = line.split(":", 1)
                key = key.strip().lower()
                if key in headers and key in ("content-length", "transfer-encoding", "host"):
                    raise HTTPError(400, "Cabecera duplicada")
                headers[key] = value.strip()
            return lines[0], headers, bytes(data[split + 4:])
        if len(data) >= limit:
            raise HTTPError(431, "Cabeceras demasiado grandes")
        chunk = await reader.read(min(256, limit + 4 - len(data)))
        if not chunk:
            raise HTTPError(400, "Conexion incompleta")
        data.extend(chunk)


class _BufferedBody:
    def __init__(self, reader, initial):
        self.reader = reader
        self.buffer = bytearray(initial)

    async def exact(self, size):
        while len(self.buffer) < size:
            chunk = await self.reader.read(min(512, size - len(self.buffer)))
            if not chunk:
                raise HTTPError(400, "Cuerpo HTTP incompleto")
            self.buffer.extend(chunk)
        result = bytes(self.buffer[:size])
        # MicroPython bytearray no admite del buffer[:n].
        self.buffer = self.buffer[size:]
        return result

    async def line(self, limit=1024):
        while True:
            split = self.buffer.find(b"\r\n")
            if split >= 0:
                if split > limit:
                    raise HTTPError(400, "Linea HTTP demasiado grande")
                result = bytes(self.buffer[:split])
                self.buffer = self.buffer[split + 2:]
                return result
            if len(self.buffer) > limit:
                raise HTTPError(400, "Linea HTTP demasiado grande")
            chunk = await self.reader.read(128)
            if not chunk:
                raise HTTPError(400, "Linea HTTP incompleta")
            self.buffer.extend(chunk)


async def read_body(reader, headers, initial=b"", limit=16384,
                    allow_eof=True, allow_chunked=True):
    transfer = headers.get("transfer-encoding", "").lower()
    if transfer:
        if not allow_chunked or transfer != "chunked" or "content-length" in headers:
            raise HTTPError(400, "Transferencia HTTP no admitida")
        stream = _BufferedBody(reader, initial)
        result = bytearray()
        while True:
            line = await stream.line()
            try:
                size = int(line.split(b";", 1)[0], 16)
            except ValueError:
                raise HTTPError(400, "Tamano de bloque invalido")
            if size < 0 or size + len(result) > limit:
                raise HTTPError(413, "Respuesta demasiado grande")
            if size == 0:
                trailer_size = 0
                while True:
                    trailer = await stream.line()
                    trailer_size += len(trailer) + 2
                    if trailer_size > 2048:
                        raise HTTPError(431, "Trailers demasiado grandes")
                    if not trailer:
                        return bytes(result)
            result.extend(await stream.exact(size))
            if await stream.exact(2) != b"\r\n":
                raise HTTPError(400, "Bloque HTTP invalido")
    if "content-length" in headers:
        raw_size = headers["content-length"]
        if not raw_size.isdigit():
            raise HTTPError(400, "Content-Length invalido")
        size = int(raw_size)
        if size > limit:
            raise HTTPError(413, "Cuerpo demasiado grande")
        return await _BufferedBody(reader, initial).exact(size)
    if not allow_eof:
        if initial:
            raise HTTPError(411, "Falta Content-Length")
        return b""
    result = bytearray(initial)
    while len(result) <= limit:
        chunk = await reader.read(min(512, limit + 1 - len(result)))
        if not chunk:
            return bytes(result)
        result.extend(chunk)
    raise HTTPError(413, "Respuesta demasiado grande")


async def close_stream(writer):
    if writer is None:
        return
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), 0.3)
    except (OSError, asyncio.TimeoutError):
        pass


async def send_response(writer, status, content_type, body):
    if isinstance(body, str):
        body = body.encode("utf-8")
    names = {200: "OK", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
             405: "Method Not Allowed", 409: "Conflict", 411: "Length Required",
             413: "Payload Too Large", 415: "Unsupported Media Type",
             431: "Request Header Fields Too Large", 500: "Internal Server Error",
             503: "Service Unavailable"}
    head = ("HTTP/1.1 {} {}\r\nContent-Type: {}\r\nContent-Length: {}\r\n"
            "Cache-Control: no-store\r\nConnection: close\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            "Content-Security-Policy: default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'\r\n\r\n"
            ).format(status, names.get(status, "Error"), content_type, len(body))
    writer.write(head.encode("utf-8"))
    for offset in range(0, len(body), 1024):
        writer.write(body[offset:offset + 1024])
        await writer.drain()
