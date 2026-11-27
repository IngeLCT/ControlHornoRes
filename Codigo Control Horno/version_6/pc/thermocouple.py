"""Referencia temporal Vernier, aislada de la comunicacion de control."""
import asyncio
import math
from threading import Event, Thread
from queue import Empty, Queue
import time


class Thermocouple:
    def __init__(self, enabled=True, serial=''):
        self.enabled = enabled
        self.serial = serial.casefold()
        self.sample = None
        self.status = 'Escanea para buscar el termopar Vernier' if enabled else 'Desactivado'
        self.requests = Queue(maxsize=1)
        self.devices = {}
        self.stop_event = Event()
        self.thread = None

    def start(self):
        if self.enabled:
            self.thread = Thread(target=self.run, name='vernier-ble', daemon=True)
            self.thread.start()

    async def close(self):
        self.stop_event.set()
        if self.thread:
            await asyncio.to_thread(self.thread.join, 1)

    def reading(self):
        sample = self.sample
        if sample:
            value, timestamp = sample
            age = time.monotonic() - timestamp
            if age <= 3.5:
                return value, round(age, 3)
        return None, None

    def request(self, action, device_id=None):
        if not self.enabled:
            raise ValueError('La referencia BLE está desactivada')
        self.requests.put_nowait((action, device_id))

    def run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        manager = None
        devices = {}
        try:
            while not self.stop_event.is_set():
                try:
                    action, device_id = self.requests.get(timeout=.2)
                except Empty:
                    continue
                try:
                    if action == 'scan':
                        self.status = 'Escaneando dispositivos BLE…'
                        self.devices = {}
                        devices = {}
                        if manager is None:
                            from godirect import GoDirect
                            manager = GoDirect(use_ble=True, use_usb=False)
                        devices = {item.id: item for item in manager.list_devices()
                                   if item.order_code in ('GDX-TC', 'GDX-TCA')
                                   and (not self.serial or item.serial_number.casefold() == self.serial)}
                        self.devices = {key: item.name for key, item in devices.items()}
                        self.status = 'Selecciona un termopar Vernier' if devices else 'No se encontró un GDX-TC o GDX-TCA por BLE'
                    else:
                        device = devices.get(device_id)
                        if device is None:
                            raise ValueError('Escanea y selecciona un termopar Vernier')
                        self.status = f'Conectando a {device.name}…'
                        self.collect(device)
                except Exception as error:
                    self.status = str(error) or type(error).__name__
                finally:
                    self.sample = None
        finally:
            if manager is not None:
                manager.quit()
            loop.close()

    def collect(self, device):
        started = False
        try:
            if not device.open():
                raise RuntimeError('No se pudo conectar el GDX-TC')
            # Vernier documenta K como el canal predeterminado de ambos modelos.
            device.enable_default_sensors()
            channels = device.get_enabled_sensors()
            if len(channels) != 1:
                raise RuntimeError('GDX-TC: no se pudo seleccionar el canal tipo K')
            channel = channels[0]
            units = channel.sensor_units.strip().replace('°', '').casefold()
            if units not in ('c', 'degc', '℃'):
                raise RuntimeError('GDX-TC: se esperaba una lectura en °C')
            if not device.start(period=500):
                raise RuntimeError('No se pudo iniciar la lectura del termopar')
            started = True
            self.status = 'Esperando lectura tipo K'
            while not self.stop_event.is_set() and self.requests.empty():
                channel.clear()
                if not device.read(timeout=2500):
                    raise RuntimeError('GDX-TC sin datos. Pulsa Conectar para reintentar')
                if channel.values and math.isfinite(channel.value):
                    self.sample = (channel.value, time.monotonic())
                    self.status = device.name
        finally:
            self.sample = None
            try:
                if started:
                    device.stop()
            finally:
                device.close()
