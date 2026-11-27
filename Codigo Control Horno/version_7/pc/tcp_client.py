"""Cliente persistente para el servicio NiceGUI."""
import asyncio
from collections import Counter, deque
from urllib.parse import urlsplit
import wire


class Rejected(ValueError):
    pass


class Link:
    def __init__(self, service, address):
        self.s = service
        url = urlsplit(address if '://' in address else 'tcp://' + address)
        self.host = url.hostname
        self.port = url.port or wire.PORT
        self.out = None
        self.sid = ''
        self.sample = 0
        self.pending = {}
        self.rtts = deque(maxlen=256)
        self.stats = Counter()
        self.reason = ''
        self.down_since = None

    def count(self, name, n=1):
        if wire.DIAGNOSTICS:
            self.stats[name] += n

    async def connect(self, port):
        reader, writer = await wire.bounded(asyncio.open_connection(self.host, port), wire.ACK_TIMEOUT)
        try:
            frames, out = wire.Frames(reader), wire.Output(writer)
            await out.send('hello', '')
            msg = await wire.bounded(frames.read(), wire.ACK_TIMEOUT)
            if msg['type'] != 'hello_ack' or not msg['session'] or not msg.get('boot'):
                raise ValueError('Negociacion rechazada')
            return frames, out, msg['session'], msg['boot']
        except BaseException:
            await wire.close(writer)
            raise

    async def heartbeat(self):
        echo = 0
        self.pings = {}
        while True:
            echo += 1
            if len(self.pings) >= 8:
                self.pings.pop(next(iter(self.pings)))
            self.pings[echo] = self.s.clock()
            self.count("heartbeats_sent")
            await self.out.send('heartbeat', self.sid, sample=self.sample, ready=(self.s.fresh(self.s.last_pico, wire.SAFE_MS/1000)
                                      and self.s.storage_ready and not self.s.stop_pending),
                                storage_ready=self.s.storage_ready, sensor_ready=self.s.sensor_ready,
                                echo=echo)
            await asyncio.sleep(wire.PERIOD)

    def result(self, msg, cid, boot):
        if msg['type'] != 'ack' or msg.get('id') != cid or msg.get('state', {}).get('session') != boot:
            raise ValueError('ACK invalido')
        if msg.get('accepted') is not True:
            raise Rejected(msg.get('reason', 'Orden rechazada'))
        self.count('confirmed')
        return msg['state']

    async def stop(self, action, payload):
        frames, out, sid, boot = await self.connect(wire.STOP_PORT)
        try:
            cid = payload['command_id']
            await out.send('command', sid, action=action, id=cid, payload=payload)
            msg = await wire.bounded(frames.read(), wire.ACK_TIMEOUT)
            if msg['session'] != sid:
                raise ValueError('Sesion STOP invalida')
            return self.result(msg, cid, boot)
        finally:
            await wire.close(out.writer)

    async def command(self, action, payload, epoch):
        out, sid = self.out, self.sid
        if not out or not self.s.pico_ready:
            raise OSError('Telemetria no disponible')
        cid = payload['command_id']
        future = asyncio.get_running_loop().create_future()
        self.pending[cid] = future
        try:
            for attempt in range(2):
                if self.out is not out or epoch != self.s.epoch:
                    raise InterruptedError('Orden caducada')
                self.count('retries' if attempt else 'commands')
                await out.send('command', sid, id=cid, action=action, payload=payload)
                try:
                    msg = await asyncio.wait_for(asyncio.shield(future), wire.ACK_TIMEOUT)
                    return self.result(msg, cid, self.boot)
                except TimeoutError:
                    self.count('timeouts')
                    if attempt:
                        raise
        finally:
            self.pending.pop(cid, None)
            future.cancel()

    async def receive(self, frames):
        last = self.s.clock()
        while True:
            msg = await wire.bounded(frames.read(), max(.001, wire.SAFE_MS/1000 - (self.s.clock()-last)))
            if msg['session'] != self.sid:
                raise ValueError('Sesion incorrecta')
            kind = msg['type']
            if kind == 'telemetry':
                n, state = msg['sample'], msg['state']
                if type(n) is not int or n <= self.sample or state['session'] != self.boot:
                    raise ValueError('Telemetria invalida')
                if self.s.accept_state(state):
                    self.s.on_telemetry()
                self.count('sample_gaps', n-self.sample-1)
                self.sample = n
                last = self.s.last_pico = self.s.clock()
            elif kind == 'ack':
                future = self.pending.get(msg.get('id'))
                if future and not future.done():
                    future.set_result(msg)
            elif kind == 'event' and msg.get('event') == 'heartbeat_ack':
                self.count("heartbeats_confirmed")
                began = self.pings.pop(msg['echo'], None)
                if began is None:
                    continue
                rtt = (self.s.clock()-began)*1000
                if wire.DIAGNOSTICS and msg['echo'] % 120 == 0:
                    print('[TCP V7]', self.diagnostics(), flush=True)
                self.s.metrics['heartbeat']['latency_ms'] = round(rtt, 1)
                if wire.DIAGNOSTICS:
                    self.rtts.append(rtt)
            else:
                raise ValueError(msg.get('reason', 'Respuesta inesperada'))

    async def run(self):
        attempt = 0
        while True:
            tasks = []
            try:
                frames, self.out, self.sid, self.boot = await self.connect(self.port)
                self.sample = 0
                if self.down_since is not None:
                    self.count('reconnections')
                    self.s.metrics['heartbeat']['reconnects'] += 1
                    self.stats['last_outage_s'] = self.s.clock() - self.down_since
                    self.down_since = None
                tasks = [asyncio.create_task(self.receive(frames)), asyncio.create_task(self.heartbeat())]
                await asyncio.gather(*tasks)
            except (OSError, ValueError, KeyError, TypeError, TimeoutError) as exc:
                self.reason = str(exc) or type(exc).__name__
                self.s.metrics['heartbeat']['error'] = self.reason
                self.s.metrics['heartbeat']['failures'] += 1
                if isinstance(exc, (ValueError, KeyError, TypeError)):
                    self.count('invalid')
            finally:
                if self.out:
                    self.s.epoch += 1
                if self.sample:
                    attempt = 0
                self.s.last_pico = None
                self.sample = 0
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                for future in self.pending.values():
                    if not future.done():
                        future.set_exception(ConnectionError('Canal cerrado'))
                if self.out:
                    await wire.close(self.out.writer)
                self.out = None
                self.sid = ''
                if self.down_since is None:
                    self.down_since = self.s.clock()
            await asyncio.sleep(wire.BACKOFF[attempt])
            attempt = min(attempt+1, len(wire.BACKOFF)-1)

    def diagnostics(self):
        values = sorted(self.rtts)
        result = dict(self.stats)
        result["unconfirmed_heartbeats"] = self.stats["heartbeats_sent"] - self.stats["heartbeats_confirmed"]
        result["disconnect_reason"] = self.reason
        if values:
            for p in (50, 95, 99):
                result['p%d_ms' % p] = values[(len(values)*p+99)//100-1]
            result.update(mean_ms=sum(values)/len(values), max_ms=values[-1])
        return result
