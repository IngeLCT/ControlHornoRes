"""Panel local con datos simulados; no conecta con la Pico ni SensorWatts.

Ejecutar desde la raiz: python -B version_4/tests/preview_prueba.py
El tiempo avanza cinco veces mas rapido para comprobar el cambio de nivel.
"""
import asyncio
import os
import time
from test_prueba_control import Controller
from test_regresion import install
install()
from burst_fire import burst_pattern, burst_blocks
from web_horno import HornoState, HornoWebServer


class PreviewController(Controller):
    def get_status(self):
        status = super().get_status()
        cycles = self.active if self.enabled else 0
        pattern = burst_pattern(cycles, self.mode)
        on, off = burst_blocks(cycles, self.mode)
        status.update(frequency_hz=60.0 if self.enabled else None, cycle_pattern=pattern,
                      block_on_cycles=on, block_off_cycles=off,
                      block_on_ms=on*16.666, block_off_ms=off*16.666)
        return status


async def preview():
    start = time.monotonic()
    state = HornoState(PreviewController(), preview=True,
                       clock=lambda: int((time.monotonic() - start) * 5000) % (1 << 30))
    state.wifi_connected = True
    state.ip = "Simulacion local"
    server = await asyncio.start_server(HornoWebServer(state).client, "127.0.0.1", 8766)
    print("Panel simulado: http://127.0.0.1:8766/ PID:", os.getpid(), flush=True)
    previous = -1
    try:
        while time.monotonic() - start < 180:
            second = state.clock() // 1000
            if second != previous:
                previous = second
                state.update_temperature({"valid": True,
                                          "cvd_valid": True, "cvd_temperature_c": 102.75,
                                          "cvd_filtered_c": 102.5})
                state.update_sensorwatts({"time_s": second, "voltage_v": 120.8,
                                         "current_a": state.controller.active / 10,
                                         "power_w": state.controller.active * 12.5})
            state.control_test.tick()
            await asyncio.sleep(0.02)
    finally:
        state.stop()
        server.close()
        await server.wait_closed()


if __name__ == "__main__":
    asyncio.run(preview())
