"""Integracion V6 sin hardware: transporte, concurrencia, fallas y persistencia."""
import ast
import asyncio
import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'pico'))
sys.path.insert(0, str(ROOT/'pc'))
from web_horno import HornoState, HornoWebServer, HTTPError
from service import Service
import httpx


class Controller:
    def __init__(self):
        self.enabled = False
        self.cycles = 0
        self.mode = 'variable'
        self.starts = 0
    def get_status(self):
        return dict(enabled=self.enabled, fault='NONE' if self.enabled else 'STOP', synchronized=self.enabled,
                    requested_cycles=self.cycles, active_cycles=self.cycles if self.enabled else 0,
                    requested_mode=self.mode, active_mode=self.mode)
    def set_cycles(self, cycles, stop_on_zero=True, *, next_cycle=False):
        self.cycles = cycles
        if cycles == 0 and stop_on_zero: self.stop()
    def set_mode(self, mode): self.mode = mode
    def start(self): self.enabled = True; self.starts += 1
    def stop(self): self.enabled = False


class Clock:
    def __init__(self): self.value = 100.0
    def __call__(self): return self.value


class Integration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock = Clock()
        self.controller = Controller()
        self.state = HornoState(self.controller, clock=lambda: int(self.clock()*1000))
        self.state.wifi_connected = True
        self.temperature()
        self.tempdir = tempfile.TemporaryDirectory()
        self.sw_time = 0
        self.service = Service('http://pico', 'http://sensor/readings', Path(self.tempdir.name)/'data.sqlite3',
                               clock=self.clock, transports={name:httpx.MockTransport(self.handle) for name in ('pico','sensor','heartbeat','stop')})
    def temperature(self, value=25):
        self.state.update_temperature(dict(valid=True, cvd_valid=True, cvd_filtered_c=value, cvd_temperature_c=value))
    def handle(self, request):
        if request.url.host == 'sensor':
            return httpx.Response(200, json=dict(Tiempo=self.sw_time, voltaje=120, corriente=2, potencia=220))
        if request.method == 'GET': return httpx.Response(200, json=self.state.snapshot())
        action = request.url.path.removeprefix('/api/').replace('/', '_')
        try:
            return httpx.Response(200, json=self.state.command(action, json.loads(request.content)))
        except HTTPError as error:
            return httpx.Response(error.status, json={'error': error.message})
    async def asyncTearDown(self):
        if self.service.running:
            await self.service.shutdown()
        else:
            await asyncio.gather(*(c.aclose() for c in self.service.clients.values()))
            self.service.store.close()
        self.tempdir.cleanup()
    async def prime(self):
        await self.service.poll_pico()
        await self.service.poll_sensor()
        await self.service.probe_storage()
        await self.service.heartbeat()
        self.assertTrue(self.service.ready)
    async def drain(self):
        while not self.service.queue.empty():
            await self.service.write_once(self.service.queue.get_nowait())
    async def advance(self, seconds=1):
        self.clock.value += seconds
        self.sw_time += 1
        self.temperature()
        await self.service.poll_pico()
        await self.service.poll_sensor()
        await self.drain()
        await self.service.heartbeat()
        await self.service.step_test()
    async def replace_client(self, lane, handler):
        await self.service.clients[lane].aclose()
        self.service.clients[lane] = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def test_pid_remains_local_and_watchdog_stops(self):
        await self.prime()
        await self.service.start('pid')
        self.assertTrue(self.state.pid.active)
        self.clock.value += 0.1
        self.temperature(29)
        self.assertEqual(self.state.pid.input, 29)
        last_computation = self.state.pid.last_at
        self.clock.value += 0.1
        self.state.pid.tick()
        self.assertEqual(self.state.pid.last_at, last_computation)
        self.temperature(28)
        self.assertEqual(self.state.pid.input, 28)
        self.clock.value += 3.501
        self.state.supervise()
        self.assertTrue(self.controller.enabled)
        self.clock.value += 1.501
        self.state.supervise()
        self.assertFalse(self.controller.enabled)
        self.assertFalse(self.state.pid.active)

    async def test_current_temperature_without_sensorwatts(self):
        self.temperature(88)
        self.assertAlmostEqual(self.state.snapshot()['temperature']['cvd_filtered_c'], 88)
        self.assertEqual(self.state.snapshot()['temperature']['cvd_temperature_c'], 88)
        self.assertEqual(self.state.pid.temperature(), 88)
        self.assertNotIn('sensorwatts', self.state.snapshot())

    async def test_revision_and_priority_stop(self):
        with self.assertRaises(HTTPError):
            self.state.command('mode', {'session':'old','revision':0,'mode':'constant'})
        self.controller.start()
        self.state.command('stop', {})
        self.assertFalse(self.controller.enabled)

    async def test_manual_sqlite_csv_no_duplicate_and_snapshot_at_capture(self):
        await self.prime()
        await self.service.command('power', percent=20)
        await self.service.start('manual')
        self.service.reference_reading = lambda: (27.25, 0.4)
        self.sw_time += 1
        await self.service.poll_sensor()
        self.service.reference_reading = lambda: (None, None)
        # La fila conserva la temperatura al adquirir, aunque cambie antes del commit.
        self.service.state['temperature']['cvd_filtered_c'] = 99
        await self.drain()
        await self.service.poll_sensor()
        self.assertEqual(self.service.sequence,1)
        await self.service.command('stop')
        csv = (await self.service.export('manual')).decode('utf-8-sig')
        self.assertIn('cvd_filtered_c', csv)
        self.assertIn('gdx_tc_k_c', csv)
        row = json.loads(self.service.store.db.execute('SELECT payload FROM samples').fetchone()[0])
        self.assertAlmostEqual(row['cvd_filtered_c'], 25)
        self.assertEqual(row['gdx_tc_k_c'], 27.25)
        self.assertEqual(row['gdx_tc_age_s'], 0.4)
        self.assertEqual(self.service.store.db.execute('SELECT count(*) FROM samples').fetchone()[0],1)

    async def test_sweep_300_committed_samples_and_stop(self):
        await self.prime()
        await self.service.start('test')
        for _ in range(340):
            await self.advance()
            if not self.service.test: break
        rows = [json.loads(r[0]) for r in self.service.store.db.execute('SELECT payload FROM samples')]
        self.assertEqual(len(rows),300)
        for percent in range(10,101,10):
            self.assertEqual(sum(r['requested_percent']==percent for r in rows),30)
        self.assertFalse(self.controller.enabled)
        self.assertEqual(self.service.sequence,300)

    async def test_storage_failure_not_acknowledged_and_heartbeat_disables(self):
        await self.prime()
        await self.service.command('power', percent=10)
        await self.service.start('manual')
        self.service.store.db.execute('DROP TABLE samples'); self.service.store.db.commit()
        self.sw_time += 1
        await self.service.poll_sensor()
        await self.drain()
        self.assertEqual(self.service.sequence,0)
        self.assertFalse(self.service.storage_ready)
        await self.service.heartbeat()
        self.assertFalse(self.controller.enabled)
        self.assertTrue(self.state.snapshot()['host']['connected'])
        self.assertFalse(self.state.snapshot()['host']['storage_ready'])

    async def test_stale_temperature_stops_pid(self):
        await self.prime()
        await self.service.start('pid')
        self.clock.value += 1.001
        self.state.pid.tick()
        self.assertFalse(self.controller.enabled)

    async def test_lost_ack_retries_same_id_without_restarting_pid(self):
        await self.prime()
        ids = []
        def lose_first_ack(request):
            response = self.handle(request)
            if request.url.path == '/api/pid/start':
                ids.append(json.loads(request.content)['command_id'])
                if len(ids) == 1:
                    raise httpx.ReadTimeout('Respuesta perdida despues de aplicar', request=request)
            return response
        await self.replace_client('pico', lose_first_ack)
        await self.service.start('pid')
        self.assertEqual(len(ids),2)
        self.assertEqual(ids[0],ids[1])
        self.assertEqual(self.controller.starts,1)
        self.assertTrue(self.service.last_command['duplicate'])
        self.assertEqual(self.service.metrics['pico']['reconnects'],1)

    async def test_command_id_conflict_and_cache_bounded(self):
        payload = dict(session=self.state.boot_id, revision=0, command_id='one', mode='constant')
        self.state.command('mode', payload)
        with self.assertRaises(HTTPError):
            self.state.command('mode', dict(payload, mode='variable'))
        for index in range(50):
            self.state.command('stop', {'command_id':str(index)})
        self.assertEqual(len(self.state.command_cache),32)

    async def test_stop_preempts_inflight_start_and_no_late_reactivation(self):
        await self.prime()
        entered, release = asyncio.Event(), asyncio.Event()
        async def delayed_start(request):
            if request.url.path == '/api/pid/start':
                entered.set()
                await release.wait()  # Orden ya enviada pero todavia no procesada.
            return self.handle(request)
        await self.replace_client('pico', delayed_start)
        starting = asyncio.create_task(self.service.start('pid'))
        await asyncio.wait_for(entered.wait(),1)
        await asyncio.wait_for(self.service.command('stop'),.3)
        self.assertFalse(self.controller.enabled)
        release.set()
        with self.assertRaises(Exception): await starting
        self.assertFalse(self.controller.enabled)
        self.assertFalse(self.service.active_run)

    async def test_slow_sensor_does_not_block_pico_heartbeat_or_stop(self):
        await self.prime()
        await self.service.start('pid')
        entered, release = asyncio.Event(), asyncio.Event()
        async def slow_sensor(request):
            entered.set(); await release.wait()
            return self.handle(request)
        await self.replace_client('sensor', slow_sensor)
        polling = asyncio.create_task(self.service.poll_sensor())
        await entered.wait()
        await asyncio.wait_for(self.service.poll_pico(),.3)
        await asyncio.wait_for(self.service.heartbeat(),.3)
        await asyncio.wait_for(self.service.command('stop'),.3)
        self.assertFalse(self.controller.enabled)
        release.set(); await polling

    async def test_slow_disk_does_not_block_network(self):
        await self.prime()
        await self.service.start('pid')
        self.sw_time += 1
        await self.service.poll_sensor()
        entered, release = threading.Event(), threading.Event()
        original = self.service.store.write
        def blocked_write(*args):
            entered.set(); release.wait(3); original(*args)
        self.service.store.write = blocked_write
        writing = asyncio.create_task(self.drain())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,1))
            await asyncio.wait_for(self.service.poll_pico(),.3)
            await asyncio.wait_for(self.service.heartbeat(),.3)
            await asyncio.wait_for(self.service.command('stop'),.3)
            self.assertFalse(self.controller.enabled)
        finally:
            release.set(); await writing
        self.assertEqual(self.service.sequence,1)

    async def test_sensor_stale_reuses_reading_without_stopping_pid(self):
        await self.prime()
        await self.service.start('pid')
        for _ in range(4):
            self.clock.value += 1
            self.temperature()
            await self.service.probe_storage()
            await self.service.poll_pico()
        await self.service.probe_storage()
        await self.service.heartbeat()
        host = self.state.snapshot()['host']
        self.assertTrue(host['connected'])
        self.assertFalse(host['sensor_ready'])
        await self.service.poll_sensor()
        await self.drain()
        row = json.loads(self.service.store.db.execute('SELECT payload FROM samples').fetchone()[0])
        self.assertTrue(row['sensorwatts_reused'])
        self.assertEqual(row['power_w'], 220)
        self.assertTrue(self.controller.enabled)

    async def test_transient_sensor_failure_does_not_immediately_stop(self):
        await self.prime()
        await self.service.start('pid')
        def fail(request): raise httpx.ConnectError('corte breve', request=request)
        await self.replace_client('sensor', fail)
        with self.assertRaises(httpx.ConnectError): await self.service.poll_sensor()
        await self.service.heartbeat()
        self.assertTrue(self.controller.enabled)
        await self.replace_client('sensor', self.handle)
        self.sw_time += 1
        await self.service.poll_sensor()
        self.assertTrue(self.service.sensor_ready)
        self.assertEqual(self.service.metrics['sensor']['reconnects'],1)
        await self.drain()

    async def test_pid_recording_keeps_gap_through_network_stop(self):
        await self.prime()
        await self.service.start('pid')
        self.service.points = [[index, 25, 30] for index in range(1800)]
        await self.service.poll_pico()
        self.assertEqual(len(self.service.points), 1801)
        self.clock.value += self.service.PICO_STALE + 1
        self.service.trip('Pico sin estado reciente')
        self.sw_time += 1
        await self.service.poll_sensor()
        await self.drain()
        row = json.loads(self.service.store.db.execute('SELECT payload FROM samples').fetchone()[0])
        self.assertFalse(row['pico_fresh'])
        self.assertIsNone(row['cvd_filtered_c'])
        self.assertIsNone(self.service.points[-1][1])
        await self.service.command('stop')
        self.assertFalse(self.service.pid_recording)

    async def test_reboot_and_late_response_never_restore_old_session(self):
        await self.prime()
        await self.service.start('pid')
        old = copy.deepcopy(self.service.state)
        self.controller.stop()
        self.state = HornoState(self.controller, clock=lambda:int(self.clock()*1000))
        self.state.wifi_connected = True
        self.temperature()
        await self.service.poll_pico()
        self.assertTrue(self.service.stop_pending)
        self.assertFalse(self.service.active_run)
        current_session = self.service.state['session']
        self.assertFalse(self.service.accept_state(old))
        await self.service.send_stop()
        await self.service.heartbeat()
        self.assertEqual(self.service.state['session'],current_session)
        self.assertFalse(self.controller.enabled)

    async def test_out_of_order_status_ignored(self):
        await self.prime()
        old = copy.deepcopy(self.service.state)
        await self.service.command('power',percent=40)
        self.assertFalse(self.service.accept_state(old))
        self.assertEqual(self.service.state['control']['requested_percent'],40)

    async def test_manual_zero_resets_requested_cycles_and_requires_new_selection(self):
        await self.prime()
        await self.service.command('power',percent=40)
        await self.service.start('manual')
        await self.service.command('power',percent=0)
        self.assertFalse(self.controller.enabled)
        self.assertEqual(self.controller.cycles,0)
        with self.assertRaises(httpx.HTTPStatusError):
            await self.service.command('start')

    async def test_recovery_does_not_resume_heat(self):
        await self.prime()
        await self.service.start('pid')
        self.clock.value += 5.1
        self.state.supervise()
        self.temperature()
        await self.service.poll_pico()
        await self.service.heartbeat()
        self.assertFalse(self.controller.enabled)
        self.sw_time += 1
        await self.prime()
        self.assertFalse(self.controller.enabled)
        self.assertFalse(self.state.pid.active)

    async def test_one_hour_virtual_acquisition_has_bounded_buffers(self):
        await self.prime()
        await self.service.command('power',percent=20)
        await self.service.start('manual')
        for second in range(3600):
            await self.advance()
            if second % 127 == 0:
                # Una lectura repetida adicional no crea otra fila.
                await self.service.poll_sensor()
        self.assertEqual(self.service.sequence,3600)
        self.assertEqual(len(self.service.points),1800)
        self.assertEqual(len(self.service.pending),0)
        self.assertTrue(self.service.ready)
        self.assertTrue(self.controller.enabled)
        await self.service.command('stop')

    async def test_full_queue_is_bounded_and_stops(self):
        await self.prime()
        await self.service.command('power',percent=10)
        await self.service.start('manual')
        for _ in range(self.service.QUEUE_LIMIT):
            self.sw_time += 1
            await self.service.poll_sensor()
        self.sw_time += 1
        with self.assertRaises(ValueError): await self.service.poll_sensor()
        self.assertEqual(self.service.queue.qsize(),self.service.QUEUE_LIMIT)
        self.assertTrue(self.service.stop_pending)
        await self.service.send_stop()
        self.assertFalse(self.controller.enabled)
        await self.drain()

    async def test_total_deadline_bounds_a_stalled_request(self):
        async def hang(request): await asyncio.Event().wait()
        await self.replace_client('sensor',hang)
        self.service.REQUEST_DEADLINE = .04
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(self.service.poll_sensor(),.3)

    async def test_background_tasks_start_and_shutdown_independently(self):
        self.service.PICO_PERIOD = self.service.SENSOR_PERIOD = .02
        await self.service.startup()
        async with asyncio.timeout(2):
            while not self.service.ready:
                await asyncio.sleep(.02)
        self.assertEqual(len(self.service.tasks),5)
        self.assertLessEqual(self.service.metrics['pico']['requests'], 1)
        self.assertGreater(self.service.metrics['heartbeat']['requests'], 1)
        self.assertTrue(all(not task.done() for task in self.service.tasks))
        await self.service.shutdown()
        self.assertTrue(all(task.done() for task in self.service.tasks))
        self.assertFalse(self.controller.enabled)
        # El teardown no debe cerrar dos veces el almacen.
        self.service.store.close = lambda:None

    async def test_real_http_server_and_confirmed_commands(self):
        api = HornoWebServer(self.state, max_clients=4)
        server = await asyncio.start_server(api.client,'127.0.0.1',0)
        port = server.sockets[0].getsockname()[1]
        self.service.pico_url = f'http://127.0.0.1:{port}'
        for lane in ('pico','heartbeat','stop'):
            await self.service.clients[lane].aclose()
            self.service.clients[lane] = httpx.AsyncClient(timeout=.5,trust_env=False)
        try:
            await self.prime()
            await self.service.command('power',percent=30)
            await self.service.start('manual')
            self.assertTrue(self.controller.enabled)
            await self.service.command('stop')
            self.assertFalse(self.controller.enabled)
            self.assertTrue(self.service.last_command['accepted'])
        finally:
            server.close(); await server.wait_closed()


class WifiConfiguration(unittest.IsolatedAsyncioTestCase):
    def functions(self, **overrides):
        # Extraer solo las funciones de red permite ejecutar las transiciones sin machine/network.
        tree = ast.parse((ROOT/'pico/app_horno.py').read_text())
        tree.body = [n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name in ('wifi_task','disable_wifi_power_save')]
        namespace = dict(asyncio=asyncio, ticks_ms=lambda:0, ticks_diff=lambda a,b:a-b,
                         ticks_add=lambda a,b:a+b, SSID='test', CLAVE='test', WEB_PORT=80)
        namespace.update(overrides)
        exec(compile(tree,'app_horno.py','exec'),namespace)
        return namespace

    async def test_pm_after_connect_and_again_on_reconnect(self):
        events = []
        connections = iter([False,True,False,True])
        class WLAN:
            def isconnected(self): return next(connections)
            def connect(self,*args): events.append('connect')
            def config(self,**values): events.append(values['pm'])
            def ifconfig(self): return ['127.0.0.1']
            def status(self,key): return -48
        calls = [0]
        async def sleep(_):
            calls[0] += 1
            if calls[0] == 4: raise asyncio.CancelledError()
        ns = self.functions(asyncio=types.SimpleNamespace(sleep=sleep))
        state = HornoState(Controller())
        with self.assertRaises(asyncio.CancelledError): await ns['wifi_task'](state,WLAN())
        self.assertEqual(events,['connect',0xa11140,0xa11140,0xa11140])
        self.assertEqual(state.wifi_reconnects,1)
        self.assertEqual(state.wifi_pm,'0xa11140')
        self.assertEqual(state.wifi_rssi,-48)

    async def test_pm_failure_reported_in_status(self):
        class Unsupported:
            def config(self,**kwargs): raise ValueError('pm no soportado')
        state = HornoState(Controller())
        self.functions()['disable_wifi_power_save'](Unsupported(),state)
        self.assertIn('error',state.snapshot()['network']['power_management'])


if __name__ == '__main__': unittest.main()
