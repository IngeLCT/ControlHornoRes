# V7 · Migración a TCP persistente

## Instalación y arranque

1. Con la carga desconectada, conservar la configuración y los archivos de la placa que ejecuta V6. Revisar SSID y clave en pico/config.py. Reservar 192.168.1.81 en DHCP o configurar HORNO_PICO_URL en Windows con la dirección asignada. El nombre histórico de esta variable y el texto del panel se conservan por compatibilidad.
2. Utilizar el MicroPython para **Pico 2 W** que ya ejecuta V6. En Thonny seleccionar el intérprete MicroPython de esa placa, interrumpir main.py y copiar todos los .py de version_7/pico a la raíz del dispositivo, dejando main.py al final. Reiniciar y comprobar por consola la IP, el puerto 8765 y el arranque detenido. La entrega contiene el programa MicroPython, no una imagen UF2.
3. Cerrar NiceGUI V6 antes de ejecutar version_7/iniciar_v7.bat. El lanzador prefiere el entorno propio de V7 y puede usar el intérprete ya instalado de V6. Para instalar por separado, ejecutar desde la raíz del proyecto:

```powershell
python -m venv version_7/.venv
version_7/.venv/Scripts/python -m pip install -r version_7/pc/requirements.txt
version_7/iniciar_v7.bat
```

4. Abrir el panel en el puerto local habitual 8768. Comprobar conexión, telemetría, SQLite y confirmación de parada antes de iniciar. HORNO_SENSORWATTS_URL, HORNO_GDX_TC, HORNO_GDX_TC_SERIAL, HORNO_UI_PORT y HORNO_DB_PATH mantienen su función. Por defecto V7 escribe en pc/horno_v7.sqlite3, separado de los registros anteriores.

## Cambios por componente

| Componente V7 | V6 | V7 |
|---|---|---|
| pc/service.py y nuevo pc/tcp_client.py | Consultas HTTP de estado, heartbeat y orden | Telemetría entrante, ACK identificado, RTT, reconexión y STOP independiente. SensorWatts continúa con httpx. |
| pico/app_horno.py y nuevo pico/tcp_server.py | Servidor HTTP y reintentos Wi-Fi fijos | Dos listeners TCP, backoff y supervisión local de los dos sentidos. |
| pico/web_horno.py, http_pico.py y config.py | Procesamiento HTTP junto a estado y órdenes | Se retira el servidor HTTP. Se conserva la excepción que emplea el PID y la implementación de las órdenes. |
| pc/wire.py y pico/wire.py | Sin equivalente | Mismo módulo de configuración, encuadre y escritura acotada en ambas instalaciones. Al editarlo, sincronizar ambas copias. |
| pc/main.py e iniciar_v7.bat | Arranque de V6 | Ruta de datos V7 y resincronización de campos al recibir estado de una nueva sesión. Se conservan los rótulos visibles de V6. |
| tests/test_v7.py y PROTOCOL_V7.md | Pruebas del protocolo HTTP | Pruebas TCP locales y especificación de mensajes. |

El firmware continúa adquiriendo PT100 y calculando el PID a su cadencia configurada de 100 ms. El registro PID conserva la corrida abierta tras perder comunicación. SensorWatts y Vernier siguen sus rutas anteriores.

## Verificación realizada en Windows

- Siete pruebas de integración con asyncio, sockets localhost, controlador simulado y SQLite temporal. Se verificaron fragmentación, tramas contiguas, EOF parcial, JSON inválido, longitud excesiva, secuencia repetida, sesión incorrecta, idempotencia, ACK perdido y rechazo de activación por el puerto STOP.
- Se comprobó la parada por STOP con escritura principal bloqueada artificialmente, por ausencia de heartbeat y por confirmación de telemetría congelada al cruzar el desbordamiento de ticks. Se verificó reconexión sin reactivar el PID y exportación con temperatura en blanco y potencia de SensorWatts disponible durante la interrupción.
- Los servidores NiceGUI V6 y V7 se arrancaron en loopback con SQLite en memoria y BLE deshabilitado. Ambos entregaron la página con HTTP 200, el título y el control de descarga de CSV PID. La comprobación visual en navegador con datos reales queda para el banco.
- git diff --no-index verificó igualdad en pid_horno.py, pt100.py, burst_fire.py, thermocouple.py, storage.py y panel.css. La revisión de pc/main.py mostró cambios de integración y sincronización exclusivamente. V6 permanece en su carpeta original.

Para repetir las pruebas desde la raíz con el entorno disponible:

```powershell
version_6/.venv/Scripts/python -B -m unittest discover -s version_7/tests -v
git diff --no-index version_6/pc/main.py version_7/pc/main.py
```

## Validación física pendiente

Ejecutar primero **con la carga de potencia desconectada**. Registrar versión exacta de MicroPython, placa, red, estado inicial, tiempos monotónicos y traza de GP8/GP9 para cada ensayo. Comparar V6 y V7 en el mismo banco.

| Ensayo | Procedimiento y evidencia que recoger |
|---|---|
| Base y visual | Abrir V6 y V7 por separado en el mismo navegador, resolución y escala. Comparar capturas en manual y PID, campos, botones, gráficas y exportaciones. |
| PT100, PID y potencia | Medir en una compilación de banco los intervalos entre lecturas y cálculos con instrumentación temporal equivalente en V6 y V7. Comparar distribución y máximos bajo tráfico. Capturar GP8 y GP9 con analizador lógico; comprobar alineación al cruce y conteo en ventanas de 60 ciclos, incluidos 0, valores intermedios y 60. |
| Cortes de red | En ensayos separados desconectar Wi-Fi de la Pico, deshabilitar la interfaz de Windows y reiniciar el router. Registrar última telemetría, tiempo hasta GP9 bajo, tiempos de recuperación y campos sincronizados. Confirmar cero ciclos y necesidad de inicio explícito. |
| Reinicios | Cerrar NiceGUI abruptamente, abrirlo de nuevo y después reiniciar la Pico. Registrar cambios de sesión y arranque, observar la señal durante el reinicio y verificar parada con ambos sockets cerrados. |
| Corrida PID | Con SensorWatts HTTP y Vernier BLE activos, interrumpir solamente el enlace Pico. Exportar tras pulsar Detener. Revisar los huecos de temperatura, continuidad de las fuentes disponibles, ausencia de duplicados y ausencia de reactivación. |
| Encuadre y órdenes | Con cliente de banco, reproducir las secuencias de tests/test_v7.py contra la placa: partir una línea, juntar dos, duplicar id, repetir una sesión retirada, enviar JSON inválido y superar el límite. Verificar ACK, rechazo, cierre y estado real según el caso. |
| Canal bloqueado | Mantener heartbeats pero congelar sample. Repetir sin leer del principal hasta producir contrapresión. Emitir STOP por 8766 con handshake propio. Medir la transición de GP9 respecto de la recepción y comprobar apagado local también cuando se interrumpe STOP. |
| Estabilidad 24–72 h | Capturar los mensajes y tiempos de llegada en el cliente de banco. Contabilizar muestras válidas frente a periodos esperados de 500 ms, incluidos intervalos sin sesión. Guardar RTT individuales, RSSI, free_bytes, sesiones, huecos, pausas y memoria del PC. Calcular mediana y p99 sobre toda la serie. Comparar memoria bajo carga equivalente en sucesivas horas. |

Objetivos pendientes de medición física: RTT mediano <20 ms, p99 <100 ms, disponibilidad >99.9 % en red normal, sin crecimiento sostenido de memoria ni bloqueos, reconexión sin potencia y temporización comparable a V6. El percentil de la ventana móvil del panel interno no sustituye el cálculo de la corrida completa.

## Compatibilidad y retorno

MicroPython ofrece un subconjunto de asyncio y las opciones WLAN dependen del puerto. El código usa wait_for_ms cuando está disponible, prueba PM_NONE con el valor alternativo de V6 y tolera streams sin opciones de socket. La revisión instalada y el comportamiento efectivo de dichas opciones deben verificarse en la placa. Se conserva el supervisor cooperativo y se ha dejado fuera machine.WDT hasta caracterizar la salida durante un reinicio físico. [Documentación de asyncio](https://docs.micropython.org/en/latest/library/asyncio.html) · [Documentación WLAN](https://docs.micropython.org/en/latest/library/network.WLAN.html)

Para regresar, detener la corrida, confirmar salida apagada, desconectar la carga y cerrar NiceGUI V7. Restaurar todos los .py de version_6/pico en la raíz de la placa, incluido main.py, y la configuración de red respaldada. Reiniciar, ejecutar version_6/iniciar_v6.bat y verificar el indicador de conexión y la parada inicial antes de utilizar V6. Cada versión conserva su base SQLite por defecto.

## Ajuste posterior del factor CVD

Los campos Kp, Ki y Kd se ampliaron y sus valores usan letra de 24 px. En el mismo panel, «Aplicar factor CVD» envía el multiplicador a la Pico. El valor activo se muestra al recibir la confirmación. Se aplica a partir de la siguiente adquisición y afecta a la temperatura filtrada utilizada por el PID. El valor inicial es 1.075 y se restablece al reiniciar la placa. Esta actualización modifica el lector PT100 y el panel respecto de la comparación inicial con V6.
