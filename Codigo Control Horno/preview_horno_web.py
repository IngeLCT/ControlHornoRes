"""Vista previa LOCAL con el controlador simulado. Nunca abre COM ni una Pico."""
import asyncio
from pathlib import Path
import sys
import time
from web_horno import HornoState, HornoWebServer


async def preview_main():
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
    from fake_rp2 import install
    clock, pins, controller_class = install()
    controller = controller_class(8, 9, state_machine=8)
    controller.set_cycles(30)
    state = HornoState(controller, clock=lambda: int(time.monotonic() * 1000) & 0x3fffffff, preview=True)
    state.wifi_connected = True
    state.ip = "Vista previa local"
    state.update_temperature({"valid": True, "filtered_c": 68.4})
    state.update_sensorwatts({"voltage_v": 120.8, "current_a": 0.0, "power_w": 0.0})
    app = HornoWebServer(state)
    server = await asyncio.start_server(app.client, "127.0.0.1", 8765)
    print("Vista previa (DATOS SIMULADOS): http://127.0.0.1:8765/", flush=True)
    start = time.monotonic()
    next_edge = 8333
    level = 0
    previous_update = -1
    try:
        while True:
            target = int((time.monotonic() - start) * 1000000)
            while next_edge <= target:
                clock.advance(next_edge - clock.now)
                level = 1 - level
                pins[8].edge(level)
                next_edge += 8333
            clock.advance(target - clock.now)
            if hasattr(state, 'logger'):
                state.logger.tick(state.snapshot())
                if state.logger.full and controller.get_status()['enabled']:
                    state.stop()
            second = target // 1000000
            if second != previous_update:
                previous_update = second
                state.update_temperature({"valid": True, "filtered_c": 68.4})
                active = controller.get_status()["active_cycles"] if controller.get_status()["enabled"] else 0
                state.update_sensorwatts({"voltage_v": 120.8, "current_a": 4.8 * active / 60,
                                          "power_w": 570.0 * active / 60})
            await asyncio.sleep(0.005)
    finally:
        controller.close()
        server.close()
        await server.wait_closed()


if __name__ == "__main__":
    try:
        asyncio.run(preview_main())
    except KeyboardInterrupt:
        pass
