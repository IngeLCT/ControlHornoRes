"""Ejecutar desde la raiz: python -m unittest discover -s version_5/tests -v."""
import asyncio
import importlib
import importlib.util
import json
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch


PROJECT = Path(__file__).resolve().parents[2]
VERSION = PROJECT / "version_5"
sys.dont_write_bytecode = True
sys.path.insert(0, str(PROJECT / "tests"))
sys.path.insert(0, str(VERSION))

from fake_rp2 import install
import test_burst_fire as protection_cases
import test_selector_v3 as selector_cases
from web_horno import HornoState, HornoWebServer
from http_pico import read_head, read_body
import sensorwatts


class SelectorV5Tests(unittest.TestCase):
    samples = selector_cases.SelectorV3Tests.samples
    test_api_mode_does_not_start_and_stale_request_is_rejected = selector_cases.SelectorV3Tests.test_api_mode_does_not_start_and_stale_request_is_rejected
    test_invalid_modes_and_stop_during_change = selector_cases.SelectorV3Tests.test_invalid_modes_and_stop_during_change
    test_conditional_status_and_stop_are_independent_of_measurements = selector_cases.SelectorV3Tests.test_conditional_status_and_stop_are_independent_of_measurements

    def setUp(self):
        self.clock, self.pins, _ = install()
        self.mod = sys.modules["burst_fire"]
        self.web = importlib.import_module("web_horno")
        self.c = self.mod.BurstFireController(8, 9)
        self.c.set_mode("constant")  # Regresiones heredadas de V3 en este modo.
        self.level = 0

    def test_sensorwatts_time_parsing(self):
        self.assertEqual(Path(sensorwatts.__file__).resolve().parent, VERSION)
        payload = {"voltaje": "120", "corriente": "2", "potencia": "240", "Tiempo": "306"}
        self.assertEqual(sensorwatts.extract_sensorwatts(payload)["time_s"], 306)
        for bad in (None, True, "abc", -1, 1.5):
            payload["Tiempo"] = bad
            with self.assertRaises(ValueError):
                sensorwatts.extract_sensorwatts(payload)
        del payload["Tiempo"]
        with self.assertRaises(ValueError):
            sensorwatts.extract_sensorwatts(payload)

    def test_adc_raw_is_not_published_for_valid_invalid_or_absent_samples(self):
        state=HornoState(self.c,clock=lambda:1000)
        self.assertNotIn('raw',state.snapshot()['temperature'])
        for i,raw in enumerate((0,35000,65535)):
            state.update_temperature({'raw':raw,'valid':raw==35000,
                                      'cvd_valid':raw==35000,'cvd_temperature_c':69.0,'cvd_filtered_c':64.0})
            state.update_sensorwatts({'time_s':i,'voltage_v':120.0,'current_a':2.0,'power_w':190.5})
            self.assertNotIn('raw',state.snapshot()['temperature'])

    def test_all_percentage_steps_match_table_in_two_real_pio_windows(self):
        blocks = [(0,60),(1,9),(1,4),(3,7),(4,6),(1,1),(3,2),(7,3),(4,1),(9,1),(60,0)]
        for mode in ('constant', 'variable'):
            for step, (on, off) in enumerate(blocks):
                with self.subTest(mode=mode, percent=step*10):
                    self.setUp()
                    self.c.set_mode(mode)
                    self.c.set_power_percent(step*10)
                    self.c.start()
                    expected = [1]*(step*6)+[0]*(60-step*6) if mode=='constant' else ([1]*on+[0]*off)*(60//(on+off))
                    self.assertEqual(self.samples(120), expected*2)
                    status = self.c.get_status()
                    self.assertEqual(status['cycle_pattern'], expected)
                    self.assertEqual(status['active_percent'], step*10)
                    self.assertEqual(sum(expected), step*6)
                    self.c.close()

    def test_percentage_validation(self):
        for value in (-10, 1, 15, 99, 110, True, 10.0, '20', None):
            with self.assertRaises(ValueError):
                self.c.set_power_percent(value)

    def test_block_times_follow_supplied_table(self):
        expected = [(0,999.96),(16.666,149.994),(16.666,66.664),(49.998,116.662),
                    (66.664,99.996),(16.666,16.666),(49.998,33.332),
                    (116.662,49.998),(66.664,16.666),(149.994,16.666),(999.96,0)]
        for step, (on_ms, off_ms) in enumerate(expected):
            self.setUp()
            self.c.set_mode('variable')
            self.c.set_power_percent(step*10)
            self.c.start()
            self.samples(1)
            status=self.c.get_status()
            self.assertAlmostEqual(status['block_on_ms'],on_ms)
            self.assertAlmostEqual(status['block_off_ms'],off_ms)
            self.c.close()

    def test_mode_and_percentage_commit_together_at_next_window(self):
        self.c.set_power_percent(30)
        self.c.start()
        first = self.samples(10)
        self.c.set_mode('variable')
        self.c.set_power_percent(70)
        self.assertEqual(first+self.samples(50), [1]*18+[0]*42)
        self.assertEqual(self.samples(60), ([1]*7+[0]*3)*6)
        self.c.set_mode('constant')
        self.assertEqual(self.samples(60), [1]*42+[0]*18)

    def test_cvd_samples_latch_with_sensorwatts_and_expire_without_rejuvenating(self):
        for start in (1000, (1<<30)-50):
            now = [start]
            state = HornoState(self.c, clock=lambda: now[0])
            reading = {'valid': True, 'raw':35000, 'cvd_valid':True, 'cvd_filtered_c':64.0, 'cvd_temperature_c':69.0}
            sw = {'time_s':306,'voltage_v':120.0,'current_a':2.0,'power_w':190.5}
            state.update_temperature(reading)
            state.update_sensorwatts(sw)
            for elapsed in (100,3500,3501):
                now[0] = (start+elapsed) % (1<<30)
                state.update_temperature(dict(reading, cvd_filtered_c=70.0))
                state.update_sensorwatts(dict(sw))
                result = state.snapshot()
                self.assertEqual(result['measurement_id'],1)
                self.assertEqual(result['temperature']['age_ms'],elapsed)
                self.assertEqual(result['temperature']['valid'],elapsed<=3500)
                self.assertEqual(result['temperature']['cvd_filtered_c'],64.0 if elapsed<=3500 else None)
                self.assertNotIn('filtered_c',result['temperature'])
                self.assertNotIn('temperature_c',result['temperature'])
            state.update_sensorwatts(dict(sw,time_s=0))
            self.assertEqual(state.snapshot()['measurement_id'],2)
            self.assertEqual(state.snapshot()['temperature']['cvd_filtered_c'],70.0)

    def test_conditional_status_reports_cvd_expiration(self):
        now = [1000]
        state = HornoState(self.c, clock=lambda:now[0])
        state.update_temperature({'valid':True,'cvd_valid':True,'cvd_filtered_c':64.0,'cvd_temperature_c':69.0})
        sw = {'time_s':1,'voltage_v':120.0,'current_a':2.0,'power_w':190.5}
        state.update_sensorwatts(sw)
        app = HornoWebServer(state)
        class Reader:
            def __init__(self,path):
                self.data=('GET '+path+' HTTP/1.1\r\nHost: localhost\r\n\r\n').encode()
            async def read(self,n):
                data,self.data=self.data[:n],self.data[n:]
                return data
        async def check():
            first=await app._request(Reader('/api/status'))
            token=json.loads(first[2])['update_token']
            now[0]+=3501
            state.update_sensorwatts(dict(sw))
            expired=await app._request(Reader('/api/status?since='+token))
            self.assertEqual(expired[0],200)
            self.assertFalse(json.loads(expired[2])['temperature']['valid'])
        asyncio.run(check())


class ProtectionV5Tests(protection_cases.BurstFireTests):
    """Las protecciones del controlador se ejercitan con la PIO simulada."""

    def setUp(self):
        super().setUp()
        self.controller.set_mode("constant")
        self.assertEqual(Path(sys.modules["burst_fire"].__file__).resolve().parent, VERSION)


class TemperatureV5Tests(unittest.TestCase):
    def setUp(self):
        install()

        class ADC:
            raw = 30000

            def __init__(self, pin):
                self.calls = 0

            def read_u16(self):
                self.calls += 1
                return self.raw

        sys.modules["machine"].ADC = ADC
        self.path = VERSION / "pt100.py"
        spec = importlib.util.spec_from_file_location("pt100_v4_test", self.path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_one_sample_every_100ms_and_cvd_filter(self):
        sensor=self.module.PT100Reader(27)
        previous=None
        self.assertEqual(self.module.PERIODO_MS,100)
        for raw in (30000,32000,35000):
            sensor.adc.raw=raw
            before=sensor.adc.calls
            reading=sensor.read()
            self.assertEqual(sensor.adc.calls-before,1)
            self.assertTrue(reading['valid'])
            temperature=reading['cvd_temperature_c']
            resistance=100*(1+3.9083e-3*temperature-5.775e-7*temperature**2)
            self.assertAlmostEqual(resistance,reading['resistance_ohm'])
            previous=temperature if previous is None else .8*temperature+.2*previous
            self.assertAlmostEqual(reading['cvd_filtered_c'],previous)
            self.assertNotIn('temperature_c',reading)
            self.assertNotIn('filtered_c',reading)
            self.assertNotIn('raw',reading)

    def test_cvd_recovers_known_temperatures(self):
        for expected in (0.0,25.0,100.0,200.0,350.0,850.0):
            resistance=100*(1+3.9083e-3*expected-5.775e-7*expected**2)
            actual,filtered=self.module.leer_temperatura_cvd(resistance,None)
            self.assertAlmostEqual(actual,expected,places=8)
            self.assertAlmostEqual(actual,filtered)

    def test_adc_limits_and_out_of_domain_reset_filter(self):
        sensor=self.module.PT100Reader(27)
        for invalid in (0,65535,10000):
            sensor.adc.raw=30000
            self.assertTrue(sensor.read()['valid'])
            sensor.adc.raw=invalid
            reading=sensor.read()
            self.assertFalse(reading['valid'])
            self.assertFalse(reading['cvd_valid'])
            self.assertIsNone(reading['cvd_filtered_c'])
            sensor.adc.raw=31000
            recovered=sensor.read()
            self.assertEqual(recovered['cvd_temperature_c'],recovered['cvd_filtered_c'])
        self.assertEqual(self.module.leer_temperatura_cvd(99,None),(None,None))
        self.assertEqual(self.module.leer_temperatura_cvd(1000,None),(None,None))

    def test_removed_calculation_is_absent(self):
        self.assertFalse(hasattr(self.module,'leer_temperatura'))
        self.assertFalse(hasattr(self.module,'ALPHA_PT'))
        self.assertFalse(hasattr(self.module.PT100Reader(27),'temp_filt'))


class NetworkV5Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _, _, controller = install()
        self.controller = controller(8, 9)
        self.state = HornoState(self.controller, clock=lambda: 1000)
        self.app = HornoWebServer(self.state)
        self.server = await asyncio.start_server(self.app.client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()
        self.controller.close()

    async def request(self, method, path, payload=None, headers=None, raw_body=None):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        body = raw_body if raw_body is not None else json.dumps(payload).encode() if payload is not None else b""
        request_headers = {"Host": "127.0.0.1:" + str(self.port),
                           "Content-Length": str(len(body)), "Content-Type": "application/json"}
        request_headers.update(headers or {})
        head = method + " " + path + " HTTP/1.1\r\n"
        head += "".join(k + ": " + v + "\r\n" for k, v in request_headers.items()) + "\r\n"
        writer.write(head.encode() + body)
        await writer.drain()
        first, response_headers, initial = await read_head(reader)
        result = await read_body(reader, response_headers, initial, limit=65536)
        writer.close()
        await writer.wait_closed()
        return int(first.split()[1]), result

    async def test_serves_integrated_interface(self):
        status, page = await self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Control del horno", page)
        self.assertIn(b"V5", page)
        self.assertIn(b"class BrowserMeasurementLog", page)
        self.assertIn(b"requested(0);poll();", page)
        self.assertNotIn(b"/* CONTROL_JS */", page)
        self.assertNotIn(b"/* ESTILOS_CSS */", page)
        self.assertNotIn(b"/* REGISTRO_INDEXEDDB */", page)
        from html.parser import HTMLParser
        class Elements(HTMLParser):
            def __init__(self):
                super().__init__()
                self.ids=[]
                self.slider=None
            def handle_starttag(self,tag,attrs):
                attrs=dict(attrs)
                if 'id' in attrs:
                    self.ids.append(attrs['id'])
                if tag=='input' and attrs.get('type')=='range':
                    self.slider=attrs
        elements=Elements()
        elements.feed(page.decode())
        self.assertEqual(len(elements.ids),len(set(elements.ids)))
        self.assertEqual(elements.slider['min'],'0')
        self.assertEqual(elements.slider['max'],'100')
        self.assertEqual(elements.slider['step'],'10')
        self.assertIn('temperatureCvd',elements.ids)
        self.assertNotIn('temperature',elements.ids)
        self.assertNotIn('adcRaw',elements.ids)

    async def test_power_modes_start_stop_and_stale_start(self):
        async def command(path, **values):
            snapshot = self.state.snapshot()
            auth = {"session": snapshot["session"], "revision": snapshot["control_revision"]}
            auth.update(values)
            status, body = await self.request("POST", path, auth)
            self.assertEqual(status, 200)
            return json.loads(body)

        snapshot = await command("/api/power", percent=20)
        self.assertFalse(snapshot["control"]["enabled"])
        snapshot = await command("/api/mode", mode="variable")
        self.assertEqual(snapshot["control"]["requested_mode"], "variable")
        await command("/api/start")
        self.assertTrue(self.controller.get_status()["enabled"])
        snapshot = self.state.snapshot()
        stale = {"session": snapshot["session"], "revision": snapshot["control_revision"]}
        self.assertEqual((await self.request("POST", "/api/stop", {}))[0], 200)
        self.assertFalse(self.controller.get_status()["enabled"])
        self.assertEqual((await self.request("POST", "/api/start", stale))[0], 409)

    async def test_invalid_requests_do_not_enable_output(self):
        self.assertEqual((await self.request("POST", "/api/stop", {}, {"Origin": "http://other.example"}))[0], 403)
        self.assertEqual((await self.request("POST", "/api/stop", {}, {"Content-Type": "text/plain"}))[0], 415)
        self.assertEqual((await self.request("POST", "/api/stop", raw_body=b"{"))[0], 400)
        self.assertEqual((await self.request("POST", "/api/stop", raw_body=b" " * 257))[0], 413)
        self.assertEqual((await self.request("POST", "/api/power", {"percent": 21}))[0], 400)
        self.assertFalse(self.controller.get_status()["enabled"])

    async def test_power_api_enforces_steps_and_zero_has_stop_priority(self):
        for percent in (-10,1,15,99,110,True,10.0,"20",None):
            status, _ = await self.request("POST", "/api/power", {"percent":percent})
            self.assertEqual(status,400)
        for percent in range(0,101,10):
            s=self.state.snapshot()
            status, body=await self.request("POST", "/api/power", {
                "percent":percent,"session":s["session"],"revision":s["control_revision"]})
            self.assertEqual(status,200)
            self.assertEqual(json.loads(body)["control"]["requested_cycles"],percent*60//100)
        s=self.state.snapshot()
        await self.request("POST", "/api/start", {"session":s["session"],"revision":s["control_revision"]})
        status, body=await self.request("POST", "/api/power", {"percent":0,"session":"old","revision":-1})
        self.assertEqual(status,200)
        self.assertFalse(json.loads(body)["control"]["enabled"])
        self.assertEqual((await self.request("POST", "/api/cycles", {"cycles":1}))[0],404)

    async def test_test_api_delivers_records_until_browser_confirms_storage(self):
        from test_prueba_control import Controller
        state = HornoState(Controller(), clock=lambda: 1000)
        self.app.state = state
        state.wifi_connected = True
        state.update_temperature({"valid": True,
                                  "cvd_valid": True, "cvd_filtered_c": 101.0})
        reading = {"time_s": 0, "voltage_v": 120.0, "current_a": 2.0, "power_w": 200.0}
        state.update_sensorwatts(reading)
        status, body = await self.request("POST", "/api/test/start", {
            "session": state.boot_id, "revision": state.revision})
        self.assertEqual(status, 200)
        run = json.loads(body)["test"]["run"]
        state.control_test.tick()
        state.update_sensorwatts(dict(reading, time_s=1))
        url = "/api/test/records?run=" + run + "&after=0"
        first = await self.request("GET", url)
        second = await self.request("GET", url)
        self.assertEqual(first, second)
        self.assertEqual(json.loads(first[1])["records"][0][7], 101.0)
        self.assertEqual((await self.request("POST", "/api/test/ack", {
            "session": state.boot_id, "run": run, "sequence": 1}))[0], 200)
        status, body = await self.request("GET", "/api/test/records?run=" + run + "&after=1")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["records"], [])
        self.assertEqual((await self.request("POST", "/api/stop", {}))[0], 200)
        self.assertFalse(state.control_test.active)
        self.assertEqual((await self.request("GET", "/api/test/records?run=old&after=0"))[0], 409)


class ApplicationV5Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock, self.pins, controller = install()
        self.controller = controller(8, 9)
        sys.modules["machine"].ADC = Mock()
        self.wlan = Mock()
        self.network = types.SimpleNamespace(STA_IF=0, WLAN=Mock(return_value=self.wlan))
        with patch.dict(sys.modules, network=self.network), \
                patch.object(time, "ticks_ms", lambda: self.clock.now // 1000, create=True), \
                patch.object(time, "ticks_add", lambda a, b: (a + b) % (1 << 30), create=True):
            self.app = importlib.import_module("app_horno")
        self.server = Mock()
        self.server.wait_closed = AsyncMock()

    def runtime_patches(self, start_server):
        return patch.multiple(self.app,
                              crear_controlador=Mock(return_value=self.controller),
                              PT100Reader=Mock(return_value=object()),
                              network=self.network), \
            patch.object(self.app.asyncio, "start_server", start_server)

    async def test_startup_failure_still_closes_controller(self):
        runtime, server = self.runtime_patches(AsyncMock(side_effect=OSError("Puerto ocupado")))
        with runtime, server:
            with self.assertRaises(OSError):
                await self.app.run_horno_web()
        self.assertEqual(self.controller.get_status()["fault"], "CLOSED")
        self.assertEqual(self.pins[9].value(), 0)
        self.assertIsNone(self.pins[8].handler)

    async def test_task_failure_cancels_peers_and_closes_server(self):
        cancelled = []

        async def fail(*args):
            await asyncio.sleep(0)
            raise ValueError("Lectura fallida")

        async def waiting(*args):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(True)

        runtime, server = self.runtime_patches(AsyncMock(return_value=self.server))
        with runtime, server, patch.multiple(self.app, temperature_task=fail,
                                              sensorwatts_task=waiting, wifi_task=waiting,
                                              control_test_task=waiting):
            with self.assertRaises(ValueError):
                await self.app.run_horno_web()
        self.assertEqual(len(cancelled), 3)
        self.server.close.assert_called_once()
        self.server.wait_closed.assert_awaited_once()
        self.assertEqual(self.controller.get_status()["fault"], "CLOSED")
        self.assertEqual(self.pins[9].value(), 0)

    async def test_cancellation_closes_running_application(self):
        started = []
        ready = asyncio.Event()

        async def waiting(*args):
            started.append(True)
            if len(started) == 4:
                ready.set()
            await asyncio.Event().wait()

        runtime, server = self.runtime_patches(AsyncMock(return_value=self.server))
        with runtime, server, patch.multiple(self.app, temperature_task=waiting,
                                              sensorwatts_task=waiting, wifi_task=waiting,
                                              control_test_task=waiting):
            task = asyncio.create_task(self.app.run_horno_web())
            try:
                await asyncio.wait_for(ready.wait(), 1)
                self.assertFalse(self.controller.get_status()["enabled"])
                self.assertEqual(self.controller.get_status()["requested_cycles"], 0)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.server.close.assert_called_once()
        self.assertEqual(self.controller.get_status()["fault"], "CLOSED")
        self.assertEqual(self.pins[9].value(), 0)

    async def test_wifi_loss_stops_and_reconnection_does_not_restart(self):
        state = HornoState(self.controller)
        self.controller.set_cycles(60)
        self.controller.start()
        self.wlan.isconnected.side_effect = [True, False, True]
        self.wlan.ifconfig.return_value = ("192.168.1.10",)
        with patch.object(asyncio, "sleep", AsyncMock(side_effect=[None, None, asyncio.CancelledError])):
            with self.assertRaises(asyncio.CancelledError):
                await self.app.wifi_task(state, self.wlan)
        self.assertTrue(state.wifi_connected)
        self.assertFalse(self.controller.get_status()["enabled"])
        self.assertEqual(self.pins[9].value(), 0)
        self.controller.close()


if __name__ == "__main__":
    unittest.main()
