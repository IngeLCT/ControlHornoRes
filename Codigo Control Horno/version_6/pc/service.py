"""Adquisicion independiente, ordenes confirmadas y parada prioritaria V6."""
import asyncio
import copy
import math
import random
import time
import uuid

import httpx
from storage import Storage


class Service:
    PICO_PERIOD = .5
    SENSOR_PERIOD = 1.0
    PICO_STALE = 3.5
    SENSOR_STALE = 3.5
    STORAGE_STALE = 3.5
    QUEUE_LIMIT = 32
    REQUEST_DEADLINE = 1.2

    def __init__(self, pico_url, sensor_url, database, *, transports=None, clock=None):
        self.pico_url, self.sensor_url = pico_url.rstrip('/'), sensor_url
        self.clock = clock or time.monotonic
        self.store = Storage(database)
        # Cada canal tiene recursos propios. La parada nunca espera al pool normal.
        timeout = httpx.Timeout(connect=.5, read=.7, write=.4, pool=.1)
        transports = transports or {}
        self.clients = {name: httpx.AsyncClient(
            timeout=timeout, limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
            transport=transports.get(name), trust_env=False,
            headers={'Connection': 'close'}) for name in ('pico', 'sensor', 'heartbeat', 'stop')}
        self.metrics = {name: dict(requests=0, failures=0, reconnects=0, consecutive=0,
                                  latency_ms=None, last_success=None, error='') for name in self.clients}
        self.command_lock = asyncio.Lock()
        self.start_lock = asyncio.Lock()
        self.stop_lock = asyncio.Lock()
        self.queue = asyncio.Queue(maxsize=self.QUEUE_LIMIT)
        self.pending = {}
        self.stop_event = asyncio.Event()
        self.state = {}
        self.retired_sessions = []
        self.last_pico = self.last_new = self.last_storage = None
        self.storage_ok = False
        self.storage_error = 'Esperando comprobacion SQLite'
        self.sw = None
        self.last_time = None
        self.sensor_frozen_logged = False
        self.run_id = self.kind = None
        self.active_run = False
        self.pid_recording = False
        self.sequence = self.enqueued = 0
        self.started = self.clock()
        self.reference_reading = lambda: (None, None)
        self.test = None
        self.points = []
        self.tasks = []
        self.epoch = 0
        self.stop_pending = False
        self.last_stop_reason = ''
        self.last_command = None
        self.running = False

    def fresh(self, at, limit):
        return at is not None and 0 <= self.clock() - at <= limit

    @property
    def pico_ready(self):
        return self.fresh(self.last_pico, self.PICO_STALE)

    @property
    def sensor_ready(self):
        return self.fresh(self.last_new, self.SENSOR_STALE)

    @property
    def storage_ready(self):
        return (self.storage_ok and self.fresh(self.last_storage, self.STORAGE_STALE)
                and all(self.fresh(at, self.STORAGE_STALE) for at in self.pending.values()))

    @property
    def ready(self):
        return self.pico_ready and self.storage_ready and not self.stop_pending

    @property
    def error(self):
        faults = []
        if not self.pico_ready: faults.append('Pico sin estado reciente')
        if not self.storage_ready: faults.append(self.storage_error or 'SQLite sin confirmacion reciente')
        if self.stop_pending: faults.append('Parada pendiente de confirmacion')
        return ' · '.join(faults)

    def trip(self, reason):
        if not self.stop_pending:
            print(f'[{time.strftime("%H:%M:%S")}] [Parada] {reason}', flush=True)
        self.last_stop_reason = reason
        self.active_run = False
        self.test = None
        if not self.stop_pending:
            self.epoch += 1  # Invalida tambien ordenes que esperan el lock normal.
        self.stop_pending = True
        self.stop_event.set()

    async def request(self, lane, path, payload=None, *, attempts=1, epoch=None):
        metric = self.metrics[lane]
        url = self.sensor_url if lane == 'sensor' else self.pico_url + path
        for attempt in range(attempts):
            if epoch is not None and epoch != self.epoch:
                raise InterruptedError('Orden cancelada por una parada')
            began = self.clock()
            metric['requests'] += 1
            try:
                # Limite TOTAL ademas de los limites connect/read/write/pool.
                async with asyncio.timeout(self.REQUEST_DEADLINE):
                    if payload is None:
                        response = await self.clients[lane].get(url)
                    else:
                        response = await self.clients[lane].post(url, json=payload)
                    response.raise_for_status()
                    result = response.json()
                    if not isinstance(result, dict):
                        raise ValueError('Se esperaba un objeto JSON')
                metric['latency_ms'] = round((self.clock()-began)*1000, 1)
                metric['last_success'] = self.clock()
                if metric['consecutive']:
                    metric['reconnects'] += 1
                metric['consecutive'] = 0
                metric['error'] = ''
                return result
            except (httpx.HTTPError, TimeoutError, ValueError) as error:
                metric['failures'] += 1
                metric['consecutive'] += 1
                metric['error'] = str(error) or type(error).__name__
                print(f'[{time.strftime("%H:%M:%S")}] [{lane}] HTTP {url} '
                      f'intento {attempt + 1}/{attempts}: {type(error).__name__}: {error}',
                      flush=True)
                # Conflictos de revision y errores de validacion requieren decision nueva.
                retryable = not isinstance(error, httpx.HTTPStatusError) or error.response.status_code in (408, 429, 500, 502, 503, 504)
                if not retryable or attempt + 1 == attempts:
                    raise
                await asyncio.sleep(.05 * (attempt+1))

    def accept_state(self, result):
        if (result.get('ok') is not True or result.get('protocol_version') != 2
                or not isinstance(result.get('session'), str)
                or type(result.get('snapshot_sequence')) is not int
                or any(not isinstance(result.get(k), dict) for k in ('control', 'temperature', 'pid', 'network'))):
            raise ValueError('API incompatible o estado invalido; actualizar firmware V6')
        session = result['session']
        previous = self.state.get('session')
        if session in self.retired_sessions:
            return False  # Respuesta tardia de una Pico que ya reinicio.
        if previous == session and result['snapshot_sequence'] <= self.state['snapshot_sequence']:
            return False
        if previous and session != previous:
            self.retired_sessions = (self.retired_sessions + [previous])[-8:]
            self.trip('Pico reiniciada; se requiere nuevo inicio manual')
            if not self.pid_recording:
                self.run_id = None
        self.state = result
        self.last_pico = self.clock()
        return True

    async def poll_pico(self):
        if not self.state:
            await self.refresh_pico_session()
        else:
            try:
                await self.heartbeat()
            except httpx.HTTPStatusError as error:
                if error.response.status_code != 409:
                    raise
                # Una Pico reiniciada rechaza el heartbeat de la sesión anterior.
                await self.refresh_pico_session()
        if self.test:
            self.observe_test()
        t = self.state.get('temperature', {})
        if self.state and (self.kind != 'pid' or self.pid_recording):
            self.add_chart_point(t.get('cvd_filtered_c') if t.get('valid') else None)
            if self.kind != 'pid':
                self.points = self.points[-1800:]

    async def refresh_pico_session(self):
        async with self.command_lock:
            result = await self.request('pico', '/api/status', attempts=2)
            self.accept_state(result)

    def add_chart_point(self, temperature):
        self.points.append([time.time()*1000, temperature, self.state['pid']['target_c']])

    async def command(self, action, **values):
        priority = action in ('stop', 'pid/stop') or (action == 'power' and values.get('percent') == 0)
        if priority:
            self.pid_recording = False
            self.trip('Parada solicitada por el usuario')
            return await self.send_stop(zero=action == 'power')
        epoch = self.epoch
        async with self.command_lock:
            if epoch != self.epoch or self.stop_pending:
                raise InterruptedError('Parada en curso; revisar estado antes de otra orden')
            result = await self.request('pico', '/api/status', attempts=2, epoch=epoch)
            self.accept_state(result)
            if epoch != self.epoch:
                raise InterruptedError('Sesion cambiada o parada solicitada')
            payload = dict(session=self.state['session'], revision=self.state['control_revision'],
                           command_id=uuid.uuid4().hex, **values)
            try:
                result = await self.request('pico', '/api/' + action, payload, attempts=2, epoch=epoch)
                ack = result.get('command', {})
                if ack.get('id') != payload['command_id'] or ack.get('accepted') is not True:
                    raise ValueError('Orden sin confirmacion valida')
                self.accept_state(result)
                self.last_command = ack
                if epoch != self.epoch:
                    raise InterruptedError('Orden interrumpida por una parada')
                return result
            except (httpx.HTTPError, TimeoutError, ValueError) as error:
                # Puede haberse aplicado sin que llegara el ACK. No inventar un nuevo inicio.
                if not isinstance(error, httpx.HTTPStatusError) or error.response.status_code >= 500 or error.response.status_code in (408, 429):
                    self.trip('No se pudo confirmar la orden; parada preventiva')
                raise

    async def send_stop(self, *, zero=False):
        # Sin command_lock ni start_lock. Pool y conexion independientes.
        async with self.stop_lock:
            if not self.stop_pending and not zero:
                return self.state  # Otra tarea ya confirmo esta misma parada.
            payload = dict(command_id=uuid.uuid4().hex)
            if zero:
                payload['percent'] = 0
            result = await self.request('stop', '/api/power' if zero else '/api/stop', payload, attempts=3)
            ack = result.get('command', {})
            if ack.get('id') != payload['command_id'] or ack.get('accepted') is not True:
                raise ValueError('Parada sin confirmacion valida')
            self.accept_state(result)
            if result['session'] != self.state['session'] or result['control']['enabled']:
                raise ValueError('Parada sin estado detenido de la sesion actual')
            self.last_command = ack
            self.stop_pending = False
            self.stop_event.clear()
            return result

    async def start(self, kind):
        if kind not in ('manual', 'test', 'pid'):
            raise ValueError('Tipo de experimento invalido')
        epoch = self.epoch
        async with self.start_lock:
            if self.pid_recording:
                raise ValueError('Pulsa Detener para cerrar el registro PID anterior')
            if not self.ready or epoch != self.epoch:
                raise ValueError('Esperar Pico, SQLite y confirmacion de parada')
            if self.test or self.state.get('control', {}).get('enabled'):
                raise ValueError('Detener antes de iniciar otro experimento')
            run = uuid.uuid4().hex
            await asyncio.to_thread(self.store.new_run, run, kind)
            if epoch != self.epoch:
                raise InterruptedError('Inicio cancelado por parada')
            self.run_id, self.kind = run, kind
            self.sequence = self.enqueued = 0
            self.started = self.clock()
            self.points = []
            self.active_run = True
            try:
                if kind == 'test':
                    self.test = dict(percent=10, samples=0, queued=0, applied=None)
                    await self.command('power', percent=10)
                    if epoch != self.epoch: raise InterruptedError('Inicio cancelado')
                    await self.command('start')
                else:
                    await self.command('pid/start' if kind == 'pid' else 'start')
                if epoch != self.epoch: raise InterruptedError('Inicio cancelado')
                self.pid_recording = kind == 'pid'
            except Exception:
                self.trip('Inicio no confirmado; salida detenida')
                raise

    @staticmethod
    def parse_sensor(raw):
        reading = {}
        for key, source in [('time_s','Tiempo'), ('voltage_v','voltaje'), ('current_a','corriente'), ('power_w','potencia')]:
            value = raw.get(source)
            if isinstance(value, bool) or value is None:
                raise ValueError('SensorWatts: campo invalido ' + source)
            value = float(value)
            if not math.isfinite(value) or abs(value) > 1e12:
                raise ValueError('SensorWatts: numero invalido')
            if key == 'time_s' and (value < 0 or value != int(value)):
                raise ValueError('SensorWatts: Tiempo invalido')
            reading[key] = value
        return reading

    async def poll_sensor(self):
        try:
            raw = await self.request('sensor', '', attempts=1)
            reading = self.parse_sensor(raw)
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError):
            self.record_sensor(self.sw, reused=True)
            raise
        if reading['time_s'] == self.last_time:
            if not self.sensor_ready and not self.sensor_frozen_logged:
                age = self.clock() - self.last_new
                print(f'[{time.strftime("%H:%M:%S")}] [SensorWatts] Responde, pero Tiempo '
                      f'sigue en {self.last_time} tras {age:.2f} s sin medición nueva.',
                      flush=True)
                self.sensor_frozen_logged = True
            if not self.sensor_ready:
                self.record_sensor(self.sw, reused=True)
            return
        if self.last_time is not None and reading['time_s'] < self.last_time:
            print('[SensorWatts] Tiempo reiniciado; continúa el registro.', flush=True)
        self.sw = reading
        self.last_time = reading['time_s']
        self.last_new = self.clock()
        if self.sensor_frozen_logged:
            print(f'[{time.strftime("%H:%M:%S")}] [SensorWatts] Tiempo volvió a avanzar '
                  f'({self.last_time}).', flush=True)
            self.sensor_frozen_logged = False
        self.record_sensor(reading, reused=False)

    def record_sensor(self, reading, *, reused):
        if self.pid_recording or (self.active_run and self.pico_ready and self.state['control']['enabled']):
            if reading is None:
                reading = dict.fromkeys(('time_s', 'voltage_v', 'current_a', 'power_w'))
            if self.pid_recording and not self.pico_ready:
                self.add_chart_point(None)
            self.enqueue(reading, reused=reused, pico_fresh=self.pico_ready)

    def observe_test(self):
        t = self.test
        if not t or not self.state['control']['enabled']:
            return
        c = self.state['control']
        matches = (c['synchronized'] and c['active_cycles'] == t['percent']*60//100
                   and c['active_mode'] == c['requested_mode'])
        if matches and t['applied'] is None:
            t['applied'] = self.clock()

    def enqueue(self, reading, *, reused=False, pico_fresh=True):
        s = copy.deepcopy(self.state)  # Captura inmutable antes de esperar al disco.
        c, temp, pid = (s[k] for k in ('control', 'temperature', 'pid'))
        t = self.test
        if t and (t['applied'] is None or t['samples'] + t['queued'] >= 30
                  or not c['synchronized'] or c['active_cycles'] != t['percent']*60//100
                  or c['active_mode'] != c['requested_mode']):
            return
        sequence = self.enqueued + 1
        now = self.clock()
        reference_c, reference_age = self.reference_reading()
        row = dict(sequence=sequence, captured_unix_s=time.time(), session=s['session'],
                   gdx_tc_k_c=reference_c, gdx_tc_age_s=reference_age,
                   elapsed_s=now-self.started, sensorwatts_reused=reused, **reading,
                   cvd_filtered_c=temp.get('cvd_filtered_c'), cvd_temperature_c=temp.get('cvd_temperature_c'),
                   temperature_valid=temp.get('valid'), target_c=pid['target_c'], error_c=pid['error_c'],
                   output_percent=pid['output_percent'], requested_percent=c['requested_percent'],
                   active_percent=c['active_percent'], cycles=c['active_cycles'], mode=c['active_mode'],
                   kp=pid['kp'], ki=pid['ki'], kd=pid['kd'])
        row['pico_fresh'] = pico_fresh
        if not pico_fresh:
            for field in ('cvd_filtered_c', 'cvd_temperature_c', 'error_c', 'output_percent',
                          'requested_percent', 'active_percent', 'cycles', 'mode'):
                row[field] = None
            row['temperature_valid'] = False
        key = (self.run_id, sequence)
        try:
            self.queue.put_nowait((key, row, None if reused else t))
        except asyncio.QueueFull:
            self.trip('Cola SQLite llena; se conserva el registro parcial')
            raise ValueError('Cola SQLite llena')
        self.pending[key] = now
        self.enqueued = sequence
        if t and not reused: t['queued'] += 1

    async def write_once(self, item):
        key, row, test = item
        try:
            await asyncio.to_thread(self.store.write, key[0], row)
            self.last_storage = self.clock()
            self.storage_ok = True
            self.storage_error = ''
            if self.run_id == key[0]: self.sequence += 1
            if test is not None:
                test['queued'] -= 1
                test['samples'] += 1
        except Exception as error:
            self.storage_ok = False
            self.storage_error = 'Error SQLite: ' + str(error)
            self.trip(self.storage_error)
            # No se avanza el barrido ni se confirma una fila no guardada.
        finally:
            self.pending.pop(key, None)
            self.queue.task_done()

    async def probe_storage(self):
        try:
            await asyncio.to_thread(self.store.probe)
            self.last_storage = self.clock()
            self.storage_ok = True
            self.storage_error = ''
        except Exception as error:
            self.storage_ok = False
            self.storage_error = 'Error SQLite: ' + str(error)
            self.trip(self.storage_error)

    async def heartbeat(self):
        if not self.state:
            return
        payload = dict(session=self.state['session'], ready=self.ready,
                       sensor_ready=self.sensor_ready, storage_ready=self.storage_ready)
        result = await self.request('heartbeat', '/api/heartbeat', payload)
        self.accept_state(result)

    async def step_test(self):
        t = self.test
        if not t: return
        if not self.state.get('control', {}).get('enabled'):
            self.trip('Prueba detenida por la Pico')
            return
        self.observe_test()
        if t['applied'] is None or t['samples'] < 30 or self.clock()-t['applied'] < 30:
            return
        if t['percent'] == 100:
            await self.command('stop')
        else:
            epoch = self.epoch
            percent = t['percent'] + 10
            await self.command('power', percent=percent)
            if self.test is t and epoch == self.epoch:
                t.update(percent=percent, samples=0, queued=0, applied=None)

    async def worker(self, lane, callback, period):
        failures = 0
        while True:
            began = self.clock()
            try:
                await callback()
                failures = 0
            except Exception as error:
                failures = min(failures+1, 4)
                self.metrics[lane]['error'] = str(error) or type(error).__name__
            delay = period if not failures else min(2.0, period*2**failures)*random.uniform(.9,1.1)
            await asyncio.sleep(max(.05, delay-(self.clock()-began)))

    async def storage_loop(self):
        while True:
            try:
                item = await asyncio.wait_for(self.queue.get(), timeout=1)
            except TimeoutError:
                await self.probe_storage()
            else:
                await self.write_once(item)

    async def supervise_loop(self):
        while True:
            active = self.active_run or self.state.get('control', {}).get('enabled', False)
            if active and (not self.pico_ready or not self.storage_ready):
                self.trip(self.error)
            elif active and not self.stop_pending:
                try:
                    await self.step_test()
                except Exception as error:
                    self.trip('Error del barrido: ' + str(error))
            await asyncio.sleep(.1)

    async def stop_loop(self):
        while True:
            await self.stop_event.wait()
            try:
                await self.send_stop()
            except Exception:
                await asyncio.sleep(.25)

    async def startup(self):
        if self.running: return
        self.running = True
        self.trip('Arranque de la app: confirmar salida detenida')
        self.tasks = [asyncio.create_task(coro, name='horno-'+name) for name,coro in (
            ('pico', self.worker('heartbeat', self.poll_pico, self.PICO_PERIOD)),
            ('sensor', self.worker('sensor', self.poll_sensor, self.SENSOR_PERIOD)),
            ('storage', self.storage_loop()), ('supervisor', self.supervise_loop()), ('stop', self.stop_loop()))]

    async def shutdown(self):
        self.trip('Cierre de la app')
        # Detener antes de esperar a SQLite o de cancelar sus tareas.
        try:
            await self.send_stop()
        except Exception:
            pass  # La Pico conserva su supervisor local del heartbeat.
        # Intentar vaciar los registros pendientes mientras el escritor sigue vivo.
        try:
            await asyncio.wait_for(self.queue.join(), 2)
        except TimeoutError:
            pass
        for task in self.tasks: task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await asyncio.gather(*(client.aclose() for client in self.clients.values()))
        await asyncio.to_thread(self.store.close)
        self.running = False

    async def export(self, kind):
        return await asyncio.to_thread(self.store.export, kind)

    def diagnostics(self):
        age = lambda at: None if at is None else round(max(0,self.clock()-at),2)
        return dict(pico_age_s=age(self.last_pico), sensor_age_s=age(self.last_new),
                    storage_age_s=age(self.last_storage), pending=len(self.pending),
                    stop_pending=self.stop_pending, last_stop_reason=self.last_stop_reason,
                    channels=copy.deepcopy(self.metrics))
