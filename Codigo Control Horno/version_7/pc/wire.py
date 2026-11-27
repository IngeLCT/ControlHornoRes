"""Configuracion de transporte V7. Copiar la misma version a PC y Pico."""
import asyncio
import json

HOST = '192.168.1.81'
PORT = 8765
STOP_PORT = 8766
VERSION = 7
PERIOD = 0.5
ACK_TIMEOUT = 1
WARN_MS = 1500
SAFE_MS = 3000
MAX_FRAME = 8192
BACKOFF = (.25, .5, 1, 2, 5)
DIAGNOSTICS = True


async def bounded(awaitable, seconds):
    if hasattr(asyncio, 'wait_for_ms'):
        return await asyncio.wait_for_ms(awaitable, int(seconds * 1000))
    return await asyncio.wait_for(awaitable, seconds)


class Frames:
    def __init__(self, reader):
        self.reader = reader
        self.buf = bytearray()
        self.seq = 0

    async def read(self):
        while True:
            end = self.buf.find(b'\n')
            if end >= 0:
                if end > MAX_FRAME:
                    raise ValueError('Mensaje demasiado largo')
                raw = bytes(self.buf[:end])
                self.buf = self.buf[end+1:]
                msg = json.loads(raw.decode('utf-8'))
                if (not isinstance(msg, dict) or msg.get('v') != VERSION
                        or type(msg.get('seq')) is not int or msg['seq'] <= self.seq
                        or not isinstance(msg.get('session'), str)
                        or not isinstance(msg.get('type'), str)):
                    raise ValueError('Cabecera NDJSON invalida')
                self.seq = msg['seq']
                return msg
            if len(self.buf) > MAX_FRAME:
                raise ValueError('Mensaje demasiado largo')
            chunk = await self.reader.read(512)
            if not chunk:
                raise OSError('Fin del flujo TCP')
            self.buf.extend(chunk)


class Output:
    def __init__(self, writer):
        self.writer = writer
        self.lock = asyncio.Lock()
        self.seq = 0
        try:
            import socket
            sock = writer.get_extra_info('socket')
            for level, option in [('IPPROTO_TCP', 'TCP_NODELAY'), ('SOL_SOCKET', 'SO_KEEPALIVE')]:
                try:
                    sock.setsockopt(getattr(socket, level), getattr(socket, option), 1)
                except (AttributeError, OSError, ValueError):
                    pass
        except (AttributeError, KeyError, OSError):
            pass

    async def send(self, kind, session, **fields):
        async with self.lock:
            self.seq += 1
            fields.update(type=kind, session=session, seq=self.seq, v=VERSION)
            data = (json.dumps(fields) + '\n').encode()
            if len(data) > MAX_FRAME + 1:
                raise ValueError('Mensaje demasiado largo')
            self.writer.write(data)
            await bounded(self.writer.drain(), ACK_TIMEOUT)


async def close(writer):
    writer.close()
    try:
        await bounded(writer.wait_closed(), ACK_TIMEOUT)
    except (AttributeError, OSError, asyncio.TimeoutError):
        pass
