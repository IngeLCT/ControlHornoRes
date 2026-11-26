import ast
import asyncio
import importlib
import json
from pathlib import Path
import sys
import unittest
from fake_rp2 import install
from http_pico import HTTPError, read_head, read_body
from sensorwatts import extract_sensorwatts, fetch_sensorwatts
from web_horno import HornoState, HornoWebServer

PROJECT = Path(__file__).resolve().parents[1]
SENSOR_FIXTURE = {"voltaje": "120.80", "corriente": "0.00", "potencia": "0.00", "frecuencia": "59.97"}


class ControllerStub:
    def __init__(self):
        self.requested = 30
        self.enabled = False
        self.active = 0
        self.fault = "STOP"

    def get_status(self):
        return {"enabled": self.enabled, "synchronized": self.enabled,
                "fault": self.fault, "requested_cycles": self.requested,
                "active_cycles": self.active, "output_high": self.enabled and self.active > 0,
                "frequency_hz": 60.0 if self.enabled else None,
                "rejected_edges": 0, "sync_losses": 0, "timing_errors": 0}

    def set_cycles(self, n):
        self.requested = n
        if n == 0:
            self.stop()
            self.fault = "ZERO_REQUEST"

    def start(self):
        self.enabled = True
        self.active = self.requested
        self.fault = "NONE"

    def stop(self):
        self.enabled = False
        self.active = 0
        self.fault = "STOP"


class PT100PreservationTests(unittest.TestCase):
    def test_original_constants_and_calculation_ast_unchanged(self):
        original = ast.parse((PROJECT.parent / "PT100 TLC272" / "prueba_pt100_sensorwatts.py").read_text(encoding="utf-8-sig"))
        current = ast.parse((PROJECT / "pt100.py").read_text(encoding="utf-8"))
        for name in ("ajustar_adc", "leer_temperatura"):
            old = next(n for n in original.body if isinstance(n, ast.FunctionDef) and n.name == name)
            new = next(n for n in current.body if isinstance(n, ast.FunctionDef) and n.name == name)
            self.assertEqual(ast.dump(old), ast.dump(new), name)
        names = {"VREF", "ADC_MAX", "I_MA", "R0", "ALPHA_PT", "ALFA_FILTRO", "CAL_BAJA", "CAL_ALTA", "PERIODO_MS"}
        for name in names:
            def value(tree):
                return next(n.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id == name)
            self.assertEqual(ast.dump(value(original)), ast.dump(value(current)), name)

    def test_temperature_sampling_and_filter_match_original_sequence(self):
        clock, pins, _ = install()
        class ADC:
            raw = 30000
            calls = 0
            def __init__(self, pin):
                pass
            def read_u16(self):
                self.calls += 1
                return self.raw
        sys.modules["machine"].ADC = ADC
        sys.modules.pop("pt100", None)
        pt100 = importlib.import_module("pt100")
        source = ast.parse((PROJECT.parent / "PT100 TLC272" / "prueba_pt100_sensorwatts.py").read_text(encoding="utf-8-sig"))
        allowed = [n for n in source.body if isinstance(n, ast.Assign) or isinstance(n, ast.FunctionDef) and n.name in ("ajustar_adc", "leer_temperatura")]
        original = {}
        exec(compile(ast.Module(body=allowed, type_ignores=[]), "baseline", "exec"), original)
        reader = pt100.PT100Reader(27)
        offset, gain = original["ajustar_adc"]()
        previous = None
        for raw in (30000, 30100, 35000, 49000, 0, 65535, 31000):
            reader.adc.raw = raw
            before = reader.adc.calls
            result = reader.read()
            self.assertEqual(reader.adc.calls - before, 16)
            if 0 < raw < 65535:
                resistance, temp, previous = original["leer_temperatura"](float(raw), offset, gain, previous)
                self.assertEqual(result["filtered_c"], previous)
                self.assertEqual(result["temperature_c"], temp)
                self.assertEqual(result["resistance_ohm"], resistance)
            else:
                previous = None
                self.assertFalse(result["valid"])
                self.assertIsNone(result["filtered_c"])


class SensorExtractionTests(unittest.TestCase):
    def test_real_device_schema_and_zero_is_a_valid_reading(self):
        self.assertEqual(extract_sensorwatts(SENSOR_FIXTURE),
                         {"voltage_v": 120.8, "current_a": 0.0, "power_w": 0.0})

    def test_power_is_taken_directly_from_sensor(self):
        r = extract_sensorwatts({"voltaje": "120", "corriente": "2", "potencia": "135.5"})
        self.assertEqual(r["power_w"], 135.5)

    def test_missing_invalid_nonfinite_and_boolean_values_rejected(self):
        for value in (None, True, "NaN", "inf", "-inf", "", {}, "not a number"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                extract_sensorwatts({"voltaje": value, "corriente": "1", "potencia": "100"})


class StateTests(unittest.TestCase):
    def setUp(self):
        self.controller = ControllerStub()
        self.now = 0
        self.state = HornoState(self.controller, clock=lambda: self.now)

    def auth(self):
        s = self.state.snapshot()
        return {"session": s["session"], "revision": s["control_revision"]}

    def test_slider_does_not_start_and_zero_stops_immediately(self):
        self.state.command("cycles", dict(self.auth(), cycles=20))
        self.assertFalse(self.controller.enabled)
        self.state.command("start", self.auth())
        self.assertTrue(self.controller.enabled)
        self.state.command("cycles", {"cycles": 0})
        self.assertFalse(self.controller.enabled)
        self.state.command("cycles", dict(self.auth(), cycles=30))
        self.assertFalse(self.controller.enabled)

    def test_stop_invalidates_older_start_and_slider_requests(self):
        old = self.auth()
        self.state.command("stop", {})
        for action, payload in (("start", old), ("cycles", dict(old, cycles=60))):
            with self.assertRaises(HTTPError) as error:
                self.state.command(action, payload)
            self.assertEqual(error.exception.status, 409)
        self.assertFalse(self.controller.enabled)

    def test_sync_fault_invalidates_pending_authorization(self):
        self.state.command("start", self.auth())
        old = self.auth()
        self.controller.enabled = False
        self.controller.fault = "SIGNAL_TIMEOUT"
        with self.assertRaises(HTTPError) as error:
            self.state.command("start", old)
        self.assertEqual(error.exception.status, 409)

    def test_boot_session_and_cycle_input_validation(self):
        for value in (-1, 61, True, 1.5, "20", None):
            with self.subTest(value=value), self.assertRaises(HTTPError):
                self.state.command("cycles", dict(self.auth(), cycles=value))
        auth = self.auth()
        auth["session"] = "previous boot"
        with self.assertRaises(HTTPError):
            self.state.command("start", auth)

    def test_programmed_counts_and_nominal_times_are_from_active_window(self):
        self.state.command("cycles", dict(self.auth(), cycles=20))
        self.state.command("start", self.auth())
        self.state.command("cycles", dict(self.auth(), cycles=45))
        c = self.state.snapshot()["control"]
        self.assertEqual(c["programmed_cycles"], 20)
        self.assertEqual(c["requested_cycles"], 45)
        self.assertEqual(c["active_half_cycles"], 40)
        self.assertEqual(c["inactive_half_cycles"], 80)
        self.assertAlmostEqual(c["on_ms"], 333.3333333)
        self.assertAlmostEqual(c["off_ms"], 666.6666667)

    def test_stale_and_failed_measurements_are_null_not_zero(self):
        self.state.update_temperature({"valid": True, "filtered_c": 31.2})
        self.state.update_sensorwatts(extract_sensorwatts(SENSOR_FIXTURE))
        first = self.state.snapshot()
        self.assertTrue(first["sensorwatts"]["valid"])
        self.assertEqual(first["temperature"]["filtered_c"], 31.2)
        self.now = 4000
        late = self.state.snapshot()
        self.assertFalse(late["sensorwatts"]["valid"])
        self.assertIsNone(late["sensorwatts"]["voltage_v"])
        self.assertIsNone(late["temperature"]["filtered_c"])
        self.state.update_sensorwatts(extract_sensorwatts(SENSOR_FIXTURE))
        self.state.sensorwatts_failed("timeout")
        self.assertIsNone(self.state.snapshot()["sensorwatts"]["power_w"])


class NetworkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.state = HornoState(ControllerStub(), clock=lambda: 1000)
        self.app = HornoWebServer(self.state)
        self.server = await asyncio.start_server(self.app.client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.extra_servers = []

    async def asyncTearDown(self):
        for server in [self.server] + self.extra_servers:
            server.close()
            await server.wait_closed()
        await asyncio.sleep(0.01)

    async def request(self, method, path, payload=None, headers=None, raw_body=None):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.port)
        body = raw_body if raw_body is not None else json.dumps(payload).encode() if payload is not None else b""
        h = {"Host": "127.0.0.1:" + str(self.port), "Content-Length": str(len(body)), "Content-Type": "application/json"}
        h.update(headers or {})
        text = method + " " + path + " HTTP/1.1\r\n" + "".join(k + ": " + v + "\r\n" for k, v in h.items()) + "\r\n"
        writer.write(text.encode() + body)
        await writer.drain()
        first, response_headers, initial = await read_head(reader)
        result = await read_body(reader, response_headers, initial, limit=65536)
        writer.close()
        await writer.wait_closed()
        return int(first.split()[1]), result

    async def test_serves_page_and_real_api_status(self):
        status, html = await self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b'min="0" max="60" step="1"', html)
        self.assertIn('Temperatura filtrada'.encode(), html)
        status, body = await self.request("GET", "/api/status")
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["control"]["enabled"])

    async def test_api_cycles_start_stop_and_validation(self):
        s = self.state.snapshot()
        auth = {"session": s["session"], "revision": s["control_revision"], "cycles": 1}
        status, body = await self.request("POST", "/api/cycles", auth)
        self.assertEqual(status, 200)
        current = json.loads(body)
        auth = {"session": current["session"], "revision": current["control_revision"]}
        self.assertEqual((await self.request("POST", "/api/start", auth))[0], 200)
        self.assertEqual((await self.request("POST", "/api/stop", {}))[0], 200)
        self.assertFalse(self.state.controller.enabled)
        self.assertEqual((await self.request("POST", "/api/start", auth))[0], 409)
        self.assertEqual((await self.request("GET", "/api/start"))[0], 404)
        self.assertEqual((await self.request("POST", "/api/cycles", {"cycles": 61}))[0], 400)

    async def test_cross_origin_forms_oversize_and_bad_json_rejected(self):
        self.assertEqual((await self.request("POST", "/api/stop", {}, {"Origin": "http://other.example"}))[0], 403)
        self.assertEqual((await self.request("POST", "/api/stop", {}, {"Content-Type": "text/plain"}))[0], 415)
        self.assertEqual((await self.request("POST", "/api/stop", raw_body=b"{"))[0], 400)
        self.assertEqual((await self.request("POST", "/api/stop", raw_body=b" " * 257))[0], 413)

    async def test_sensorwatts_chunked_response(self):
        async def sensor(reader, writer):
            await reader.read(2048)
            body = json.dumps(SENSOR_FIXTURE).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
            for chunk in (body[:15], body[15:]):
                writer.write((hex(len(chunk))[2:] + "\r\n").encode() + chunk + b"\r\n")
            writer.write(b"0\r\n\r\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()
        server = await asyncio.start_server(sensor, "127.0.0.1", 0)
        self.extra_servers.append(server)
        port = server.sockets[0].getsockname()[1]
        payload = await fetch_sensorwatts("127.0.0.1", port)
        self.assertEqual(extract_sensorwatts(payload)["voltage_v"], 120.8)

    async def test_slow_sensor_does_not_block_web_stop(self):
        entered = asyncio.Event()
        async def sensor(reader, writer):
            await reader.read(2048)
            entered.set()
            await reader.read()
            writer.close()
            await writer.wait_closed()
        server = await asyncio.start_server(sensor, "127.0.0.1", 0)
        self.extra_servers.append(server)
        port = server.sockets[0].getsockname()[1]
        task = asyncio.create_task(fetch_sensorwatts("127.0.0.1", port, timeout_ms=300))
        await entered.wait()
        self.state.controller.start()
        before = asyncio.get_running_loop().time()
        self.assertEqual((await self.request("POST", "/api/stop", {}))[0], 200)
        self.assertLess(asyncio.get_running_loop().time() - before, 0.25)
        self.assertFalse(self.state.controller.enabled)
        with self.assertRaises(asyncio.TimeoutError):
            await task


if __name__ == "__main__":
    unittest.main()
