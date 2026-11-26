# Integracion basada en ../PT100 TLC272/prueba_pt100_sensorwatts.py.
# GP9 usa Burst Fire. GP10 queda reservado y no se modifica aqui.
from machine import ADC, Pin
from time import sleep_ms, ticks_add, ticks_diff, ticks_ms
import json
import network
from config_horno import crear_controlador, CICLOS_RESISTENCIAS, PT100_PIN
from consola_burst import BurstConsole

try:
    import requests
except ImportError:
    requests = None

SSID = "LCT"
CLAVE = "7773180940"
IP_SENSORWATTS = "192.168.1.211"  # Ejemplo: "192.168.1.50"

#VREF = 3
#ADC_MAX = 59577
VREF = 3.3
ADC_MAX = 65535
I_MA = 0.95
R0 = 100.0
ALPHA_PT = 0.00385
ALFA_FILTRO = 0.3
CAL_BAJA = (30.2, 29935) #(30.2, 29935 )28.8, 30019.0
CAL_ALTA = (75.1, 49695.0) #( )
PERIODO_MS = 1000


def ajustar_adc():
    temp_ref, raw_ref = CAL_BAJA  # (28.8, 30019.0) 36.4
    ganancia = 14.44

    r_ref = R0 * (1 + ALPHA_PT * temp_ref)
    v_ref_amplificado = (I_MA / 1000) * r_ref * ganancia
    offset_raw = raw_ref - v_ref_amplificado * ADC_MAX / VREF

    return offset_raw, ganancia


def leer_temperatura(raw, offset_raw, ganancia, temp_anterior):
    v_out = raw  * VREF / ADC_MAX
    v_rtd = v_out / ganancia
    resistencia = v_rtd * 1000 / I_MA
    temp = (resistencia - R0) / (ALPHA_PT * R0)
    if temp_anterior is None:
        temp_anterior = temp
    temp_filt = ALFA_FILTRO * temp + (1 - ALFA_FILTRO) * temp_anterior
    return resistencia, temp, temp_filt


def leer_sensorwatts(url):
    respuesta = requests.get(url, timeout=0.8)
    try:
        if respuesta.status_code != 200:
            return "HTTP {}".format(respuesta.status_code)
        return json.dumps(respuesta.json())
    finally:
        respuesta.close()


def ejecutar_horno(controller):
    console = BurstConsole(controller)
    adc = ADC(Pin(PT100_PIN))
    offset_raw, ganancia = ajustar_adc()
    temp_filt = None
    wlan = None
    url = ""
    if SSID and IP_SENSORWATTS and requests is not None:
        url = "http://{}/readings".format(IP_SENSORWATTS)
        wlan = network.WLAN(network.STA_IF)
        wlan.active(True)
    elif requests is None:
        print("Falta requests. ADC disponible. Instala el paquete requests.")
    else:
        print("Modo ADC. Configura SSID, CLAVE e IP_SENSORWATTS.")

    siguiente = ticks_ms()
    reintento_wifi = siguiente
    while True:
        if not console.service():
            return
        inicio = ticks_ms()
        raw = sum(adc.read_u16() for _ in range(16)) / 16
        volts = raw * VREF / ADC_MAX
        if 0 < raw < ADC_MAX:
            resistencia, temp, temp_filt = leer_temperatura(
                raw, offset_raw, ganancia, temp_filt
            )
            print(" ")
            print("ADC1 raw={:.1f} V~{:.3f} R~{:.2f} ohm T={:.1f} C Tf={:.1f} C".format(
                raw, volts, resistencia, temp, temp_filt
            ))
        else:
            temp_filt = None
            print(" ")
            print("ADC1 raw={:.1f} V~{:.3f} ADC en limite".format(raw, volts))

        if wlan is not None:
            if wlan.isconnected():
                try:
                    print(" ")
                    print("SensorWatts", leer_sensorwatts(url))
                except (OSError, ValueError) as error:
                    print(" ")
                    print("SensorWatts error", error)
            else:
                if ticks_diff(inicio, reintento_wifi) >= 0:
                    try:
                        wlan.connect(SSID, CLAVE)
                    except OSError as error:
                        print("Wi-Fi error", error)
                    reintento_wifi = ticks_add(inicio, 15000)
                print("SensorWatts pendiente de Wi-Fi")

        siguiente = ticks_add(siguiente, PERIODO_MS)
        espera = ticks_diff(siguiente, ticks_ms())
        if espera <= 0:
            siguiente = ticks_ms()
        else:
            # Solo espera entre lecturas; PIO/IRQ trabajan independientemente.
            while ticks_diff(siguiente, ticks_ms()) > 0:
                if not console.service():
                    return
                sleep_ms(10)


def main():
    controller = crear_controlador()
    try:
        controller.set_cycles(CICLOS_RESISTENCIAS)
        ejecutar_horno(controller)  # Requiere START por consola.
    finally:
        controller.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Prueba detenida, GP9 LOW.")

