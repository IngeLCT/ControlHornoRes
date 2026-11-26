"""GPIO confirmadas por el usuario; STOP fisico pendiente."""
ZC_PIN = 8
SSR_PIN = 9
FAN_PIN = 10  # Reservado. Este proyecto no cambia el control del ventilador.
PT100_PIN = 27
STOP_PIN = None
CICLOS_RESISTENCIAS = 30
ANTICIPACION_US = 500  # Valor INICIAL: ajustar con osciloscopio y SSR real.
TIMEOUT_US = 25000
PIO_SM = 8  # PIO2/SM0 del RP2350; reservar para este modulo (separado del Wi-Fi).


def crear_controlador():
    from burst_fire import BurstFireController
    return BurstFireController(
        zero_cross_pin=ZC_PIN, output_pin=SSR_PIN,
        advance_us=ANTICIPACION_US, timeout_us=TIMEOUT_US,
        state_machine=PIO_SM, stop_pin=STOP_PIN)
