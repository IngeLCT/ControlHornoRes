# Protocolo V7 del horno

## Transporte y tiempos

La Pico escucha en TCP 8765 para un único controlador persistente. El puerto 8766 admite una conexión independiente y breve para cada parada. La dirección inicial del PC apunta a 192.168.1.81. Cada extremo lleva la misma copia de `wire.py` para poder instalarlo por separado. Allí se definen versión, puertos, periodos, límites y diagnóstico.

Cada trama es un objeto JSON en UTF-8 seguido de LF. El máximo es 8192 bytes antes de LF. El receptor conserva el fragmento pendiente y extrae sucesivas líneas; lee hasta 512 bytes por operación. Un error de codificación, cabecera, versión, secuencia o tamaño cierra el canal. El vencimiento de la lectura también descarta el fragmento pendiente. Las escrituras se serializan y el drenaje tiene un plazo de 1 s.

## Mensajes

Todas las tramas incluyen `v: 7`, `type`, `session` y `seq`. Cada sentido del socket tiene un contador entero creciente que comienza en 1. La Pico genera una sesión aleatoria por conexión. El identificador de arranque se conserva durante las reconexiones del mismo firmware.

| Tipo | Sentido | Campos adicionales y semántica |
|---|---|---|
| hello | PC → Pico | Abre la negociación con session vacía. |
| hello_ack | Pico → PC | session nueva y boot, identificador del arranque. También se exige en STOP. |
| telemetry | Pico → PC | sample creciente desde 1 por sesión y state completo. Emisión inicial inmediata y periodo objetivo de 500 ms. |
| heartbeat | PC → Pico | sample de la última telemetría válida, o 0 al inicio; echo entero, ready, sensor_ready y storage_ready. Periodo de 500 ms. |
| event | Pico → PC | event=heartbeat_ack y echo devuelto para medir el RTT con el reloj monotónico del PC. |
| command | PC → Pico | id único de hasta 64 caracteres, action y payload objeto. Para cambios ordinarios, revision es la control_revision observada. |
| ack | Pico → PC | id, accepted y state resultante. Una negativa incluye reason. Una aceptación incluye state.command con id, accepted_revision y duplicate. |
| error | Pico → PC | reason para errores de protocolo, cuando el socket aún permite escribir. |

Ejemplo de una línea del canal de control, después del saludo:

```json
{"v":7,"type":"command","seq":4,"session":"sesion-negociada","id":"orden-24","action":"power","payload":{"revision":12,"percent":40}}
```

| action | Parámetros específicos | Efecto |
|---|---|---|
| power | percent | Potencia manual de 0 a 100 en pasos de 10. El cliente envía cero por STOP. |
| mode | mode | constant o variable. |
| start / stop | ninguno | Inicio manual explícito o parada inmediata. |
| pid_start / pid_stop | ninguno | Inicio o parada del PID local. |
| pid_target | target_c | Consigna con las validaciones de V6. |
| cvd_factor | factor | Multiplicador positivo y finito de la temperatura CVD filtrada. La Pico confirma el valor en state.cvd_factor y lo usa desde la siguiente muestra. Al reiniciar vuelve a 1.075. |
| pid_gains | kp, ki, kd | Ganancias con las unidades y límites de V6. |

`state` mantiene el esquema de V6, incluidos control, temperature, pid, host, network, test, control_revision y snapshot_sequence. Su campo histórico `session` identifica el arranque y `protocol_version: 2` identifica el esquema interno. La sesión TCP y su versión están en la cabecera exterior. La telemetría agrega uptime_ms, comm_degraded, safety (último motivo de parada del transporte, vacío tras un inicio) y, cuando está disponible, free_bytes. RSSI está en network.rssi_dbm.

El ACK confirma la aceptación lógica. Para verificar aplicación física programada, observar enabled, synchronized, requested_cycles frente a active_cycles y requested_mode frente a active_mode en telemetría. El estado describe lo programado por el controlador; la verificación eléctrica del SSR se hace en banco.

## Fallos y recuperación

- El emisor obtiene una sola instantánea de memoria por envío y espera el drenaje antes de producir otra. No hay cola de muestras ni lecturas del ADC provocadas por mensajes.
- Ante un ACK perdido, el cliente ordinario realiza un único reintento en el mismo socket con el mismo id y revisión. La Pico conserva las últimas 32 órdenes aceptadas. La revisión y la caché protegen contra una segunda aplicación. La reconexión inicia otra sesión; una orden en espera de la sesión anterior caduca.
- El canal 8766 admite stop, pid_stop y power con percent cero. Ejecuta la parada central antes de escribir su ACK, incluso con el escritor principal ocupado. El cambio de revisión invalida las activaciones pendientes con revisión previa.
- A los 1500 ms sin telemetría reciente, NiceGUI marca el enlace degradado con sus indicadores existentes. La Pico vigila separadamente heartbeat y avance de sample. A los 3000 ms vence la autorización; la comprobación local corre en el ciclo supervisor de 100 ms. Ante EOF o pérdida de Wi-Fi detectada puede apagar antes. Los ticks de la Pico se comparan por diferencia modular.
- La reconexión utiliza 0.25, 0.5, 1, 2 y 5 s. Una nueva sesión comienza leyendo la telemetría real. Un nuevo inicio requiere intervención del usuario.
- En el PC, service.diagnostics()['tcp'] devuelve contadores y RTT de hasta 256 respuestas recientes. Cada 120 heartbeats confirmados en la secuencia se imprime un resumen. La diferencia entre enviados y confirmados incluye cualquier heartbeat en vuelo. El diagnóstico ampliado se controla con DIAGNOSTICS. Los CSV conservan el esquema experimental.
- La conexión usa TCP local sin autenticación ni cifrado. Los identificadores de sesión distinguen conexiones. La implementación solicita TCP_NODELAY y SO_KEEPALIVE cuando el stream expone un socket compatible. La supervisión y la parada local funcionan también con las opciones predeterminadas.
