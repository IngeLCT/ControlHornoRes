"""Servidor de control y canal independiente de apagado."""
import asyncio
import binascii
import gc
import os
import wire
from web_horno import HTTPError, ticks_diff


def token():
    return binascii.hexlify(os.urandom(12)).decode()


class Server:
    def __init__(self, state):
        self.state = state
        self.session = ''
        self.stop_busy = False
        self.trip_reason = 'arranque'
        self.previous_tick = state.clock()
        self.uptime = 0
        self.progress = self.previous_tick
        self.sent = self.confirmed = 0

    def safe(self, reason):
        self.state.recording_ready = False
        self.state.host_at = None
        self.state.stop()
        self.trip_reason = reason

    def supervise(self):
        now = self.state.clock()
        self.uptime += ticks_diff(now, self.previous_tick)
        self.previous_tick = now
        if self.session and (ticks_diff(now, self.progress) >= wire.SAFE_MS
                or (self.state.host_at is not None and
                    ticks_diff(now, self.state.host_at) >= wire.SAFE_MS)):
            self.safe('timeout')
            self.session = ''

    def snapshot(self):
        result = self.state.snapshot()
        result.update(uptime_ms=self.uptime, safety=self.trip_reason,
                      comm_degraded=ticks_diff(self.state.clock(), self.progress) >= wire.WARN_MS)
        if wire.DIAGNOSTICS and hasattr(gc, 'mem_free'):
            result['free_bytes'] = gc.mem_free()
        return result

    async def telemetry(self, out, sid):
        try:
            while self.session == sid:
                began = self.state.clock()
                self.sent += 1
                await out.send('telemetry', sid, sample=self.sent, state=self.snapshot())
                await asyncio.sleep(max(0, wire.PERIOD - ticks_diff(self.state.clock(), began)/1000))
        except (OSError, asyncio.TimeoutError, ValueError):
            pass
        finally:
            if self.session == sid:
                self.session = ''
                self.safe('fin de telemetria')
            out.writer.close()

    async def ack(self, out, msg, sid, stop_only):
        data = msg.get('payload')
        cid = msg.get('id')
        action = msg.get('action')
        try:
            if (not isinstance(data, dict) or not isinstance(action, str)
                    or not isinstance(cid, str) or not 1 <= len(cid) <= 64):
                raise ValueError('Orden invalida')
            stopping = action in ('stop', 'pid_stop') or (action == 'power' and data.get('percent') == 0)
            if (stop_only and not stopping) or action == 'heartbeat':
                raise ValueError('Operacion no permitida')
            allowed = {
                'mode': ('mode',), 'power': ('percent',), 'pid_target': ('target_c',),
                'pid_gains': ('kp', 'ki', 'kd'), 'cvd_factor': ('factor',)
            }
            keys = ('revision',) + allowed.get(action, ())
            data = {key: data[key] for key in keys if key in data}
            data.update(session=self.state.boot_id, command_id=cid)
            result = self.state.command(action, data)
            if stopping:
                self.trip_reason = 'parada solicitada'
            elif action in ('start', 'pid_start'):
                self.trip_reason = ''
        except (HTTPError, ValueError, TypeError) as exc:
            await out.send('ack', sid, id=cid, accepted=False, reason=str(exc), state=self.snapshot())
            return
        await out.send('ack', sid, id=cid, accepted=True, state=result)

    async def serve(self, reader, writer, stop_only):
        frames = wire.Frames(reader)
        out = wire.Output(writer)
        sid = token()
        task = None
        try:
            msg = await wire.bounded(frames.read(), wire.ACK_TIMEOUT)
            if msg['type'] != 'hello' or msg['session'] != '':
                raise ValueError('Se requiere hello')
            if not stop_only:
                if self.session:
                    raise ValueError('Control ocupado')
                self.session = sid
                self.progress = self.state.clock()
                self.sent = self.confirmed = 0
                self.state.command_cache.clear()
            await out.send('hello_ack', sid, boot=self.state.boot_id)
            if not stop_only:
                task = asyncio.create_task(self.telemetry(out, sid))
            while stop_only or self.session == sid:
                msg = await wire.bounded(frames.read(), wire.SAFE_MS / 1000)
                if msg['session'] != sid or (not stop_only and self.session != sid):
                    raise ValueError('Sesion caducada')
                if msg['type'] == 'command':
                    await self.ack(out, msg, sid, stop_only)
                    if stop_only:
                        return
                elif msg['type'] == 'heartbeat' and not stop_only:
                    n = msg.get('sample')
                    if type(n) is not int or not self.confirmed <= n <= self.sent:
                        raise ValueError('Confirmacion de telemetria invalida')
                    if n > self.confirmed:
                        self.progress = self.state.clock()
                        self.confirmed = n
                    self.state.sensor_ready = msg.get('sensor_ready') is True
                    self.state.storage_ready = msg.get('storage_ready') is True
                    self.state.recording_ready = bool(n and self.state.storage_ready and msg.get('ready') is True)
                    self.state.host_at = self.state.clock()
                    self.state.supervise()
                    await out.send('event', sid, event='heartbeat_ack', echo=msg.get('echo'))
                else:
                    raise ValueError('Tipo inesperado')
        except (ValueError, TypeError, OSError, asyncio.TimeoutError) as exc:
            if self.session == sid:
                self.session = ''
                self.safe('fallo del canal')
            try:
                await out.send('error', sid, reason=str(exc))
            except Exception:
                pass
        finally:
            if self.session == sid:
                self.session = ''
                self.safe('fin de sesion')
            if task:
                task.cancel()
            await wire.close(writer)

    async def client(self, reader, writer):
        if getattr(self, 'busy', False):
            await wire.close(writer)
            return
        self.busy = True
        try:
            await self.serve(reader, writer, False)
        finally:
            self.busy = False

    async def stop_client(self, reader, writer):
        if self.stop_busy:
            await wire.close(writer)
            return
        self.stop_busy = True
        try:
            await self.serve(reader, writer, True)
        finally:
            self.stop_busy = False
