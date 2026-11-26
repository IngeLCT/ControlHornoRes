"""Red local y servidor Web. Datos de red conservados del programa PT100."""
SSID = "LCT"
CLAVE = "7773180940"
IP_SENSORWATTS = "192.168.1.211"  # Ejemplo: "192.168.1.50"

WEB_PORT = 80
SENSORWATTS_PORT = 80
SENSORWATTS_PATH = "/readings"
SENSORWATTS_PERIOD_MS = 1000
SENSORWATTS_TIMEOUT_MS = 1500
SENSORWATTS_STALE_MS = 3500
SENSORWATTS_FIELDS = {"voltage_v": "voltaje", "current_a": "corriente", "power_w": "potencia"}
WEB_REQUEST_TIMEOUT_MS = 2500
WEB_MAX_CLIENTS = 4
