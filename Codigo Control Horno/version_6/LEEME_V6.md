# Version 6: Pico + NiceGUI

Implementacion separada de V5 con comunicaciones reforzadas (protocolo 2). No se ha cargado en la Pico ni validado
con el horno fisico. Las carpetas de versiones anteriores se conservan.

## Reparto del trabajo

- Pico: PIO y control de ciclos originales, cruces por cero, ADC PT100 cada
  100 ms, calculo CVD y filtro alfa 0.8, PID con cada muestra corregida y sus protecciones.
- PC: interfaz NiceGUI, consulta directa a SensorWatts, Prueba Control,
  SQLite y generacion de CSV. No requiere mantener una pestana abierta.
- La Pico sirve unicamente JSON por HTTP. Exponer un endpoint requiere ese
  transporte minimo; ya no incluye HTML, JavaScript, SensorWatts ni sus colas.

Se conservan los modos Tiempo Constante/Variable, potencia manual en pasos de
10 %, objetivo PID de 30 a 300 grados en pasos de 10, Kp/Ki/Kd modificables en
marcha y parada prioritaria. La grafica muestra CVD filtrada y objetivo PID
contra tiempo, con una ventana de hasta 1800 puntos. ON/OFF, semiciclos,
patron de ciclos, sincronizacion y fallas aparecen en el panel.

Prueba Control se ejecuta en la PC: 10 a 100 %, 30 muestras nuevas por nivel y
al menos 30 segundos desde su aplicacion sincronizada. Al completar apaga.
El tiempo total puede superar 5 minutos por comunicacion y sincronizacion.

## Preparar la Pico

Revisar SSID y CLAVE en `pico/config.py`. Copiar UNICAMENTE estos ocho archivos
de `version_6/pico` a la raiz de la placa y reiniciar:

main.py, app_horno.py, config.py, burst_fire.py, pt100.py, pid_horno.py,
web_horno.py y http_pico.py.

No copiar la carpeta PC ni su entorno virtual a la placa. Los antiguos
web_ui.py y sensorwatts.py ya no se importan. El arranque siempre es STOP.
GP8 recibe Zout, GP9 controla resistencias, GP27 lee PT100 y GP10 queda reservado.

## Preparar y ejecutar la PC (PowerShell desde la raiz del proyecto)

```powershell
python -m venv version_6/.venv
version_6/.venv/Scripts/python -m pip install -r version_6/pc/requirements.txt
$env:HORNO_PICO_URL = 'http://IP_REAL_DE_LA_PICO'
$env:HORNO_SENSORWATTS_URL = 'http://192.168.1.211/readings'
version_6/.venv/Scripts/python version_6/pc/main.py
```

Abrir http://127.0.0.1:8768. `HORNO_UI_PORT` permite cambiar el puerto.
La dirección predeterminada de la Pico es 192.168.1.81. Si cambia, ajusta HORNO_PICO_URL.
`HORNO_DB_PATH` permite elegir otro archivo SQLite. La app escucha solo en localhost. Ejecutar una sola instancia de adquisicion
para la misma Pico; pueden abrirse varias pestanas de esa instancia.

## Almacenamiento y CSV

`pc/horno_v6.sqlite3` contiene todos los experimentos, separados por tipo
manual, test y pid. Cada inicio crea un experimento sin borrar los anteriores.
Los tres botones exportan el ultimo experimento de su tipo, incluso despues
de reiniciar la app. Nunca se descarga automaticamente. No se migra IndexedDB
V5: descargar sus CSV desde el panel anterior antes de cambiar firmware.

Se escribe una fila por nueva marca Tiempo de SensorWatts cuando el control
esta activo; en la prueba se limita a 30 por nivel. La temperatura se toma del
ultimo estado recibido de la Pico: las mediciones de ambos equipos no tienen
un reloj sincronizado. El CSV incluye temperatura filtrada y sin filtrar,
objetivo, error y salida PID, ganancias, potencia solicitada y activa, ciclos,
modo, voltaje, corriente y potencia medida. elapsed_s es tiempo desde el inicio
del experimento y captured_unix_s es el instante de captura en la PC.

## Comunicacion y paradas (protocolo 2)

Actualizar juntos el firmware `pico/` y la aplicacion `pc/`. La app comprueba
protocol_version=2; una API anterior no habilita el inicio. Se conserva HTTP/JSON
por Wi-Fi, con tareas independientes de heartbeat y estado, SensorWatts,
escritura SQLite, supervision/barrido y parada prioritaria.

- Heartbeat y estado de la Pico: una petición nominal cada 500 ms. GET
  /api/status se usa al iniciar, al detectar cambio de sesión y antes de ordenar.
- SensorWatts: periodo nominal de 1 s, independiente de la Pico.
- Supervisor de PC: cada 100 ms; supervisor local de Pico: cada 100 ms.
- SQLite: escritor en un hilo, cola limitada a 32 muestras y confirmacion solo
  despues del commit. SQLite usa WAL y synchronous=FULL. El CSV y la creacion
  de experimentos tambien se ejecutan fuera del bucle de comunicaciones.

GET /api/status expone temperatura actual, edad/validez, control, PID, red y
salud de la app. POST /api/power, /api/mode, /api/start y /api/stop controlan el
modo manual; /api/pid/target, /api/pid/gains, /api/pid/start y /api/pid/stop el PID.
Las ordenes llevan session, revision y command_id. La respuesta incluye
command.id, accepted, accepted_revision y duplicate junto al estado actual.
La aceptacion de potencia no significa aplicacion instantanea: los ciclos
activos confirman cuando el cambio alcanza la siguiente ventana sincronizada
en modo manual. En PID, la ultima orden se toma al preparar el siguiente
ciclo completo en el cruce por cero. Si ya estaba programado ese ciclo, la
orden entra en el siguiente. La modulacion distribuye ciclos completos con
un acumulador continuo. La barra muestra un patron nominal de la potencia
activa, que puede cambiar dentro de la ventana.

La Pico conserva como maximo 32 identificadores de ordenes aceptadas. Repetir
el mismo ID y contenido devuelve la confirmacion sin repetir el inicio ni
reiniciar el PID. Reutilizarlo con otro contenido devuelve 409. Las revisiones
impiden aplicar ordenes antiguas incluso despues de salir de esa cache.
Cada estado incluye snapshot_sequence y session: la app descarta respuestas
antiguas o tardias de un arranque anterior. Un reinicio termina el experimento.

Detener y potencia 0 usan un cliente/conexion propios, sin esperar la consulta
del sensor, SQLite ni el bloqueo de ordenes normales. Detener invalida inicios
pendientes en la app; la revision de la Pico rechaza un inicio que llegue tarde.
Potencia 0 tambien deja los ciclos solicitados en cero. Las paradas tienen
prioridad aun sin sesion/revision actuales.

Cada peticion tiene limites connect=0.5 s, read=0.7 s, write=0.4 s y pool=0.1 s,
ademas de un limite total de 1.2 s por intento. Estado y ordenes normales tienen
hasta 2 intentos; parada, hasta 3. Un reintento de orden conserva exactamente el
mismo ID y contenido. Conflictos 409 y errores de validacion no se reintentan.
Las tareas que fallan reconectan con espera progresiva y pequena variacion,
con tope nominal de 2 s. HTTP usa Connection: close, acorde al servidor pequeno
de Pico; no se acumulan conexiones persistentes. Los reintentos y conexiones
estan limitados. La parada por red depende de que el enlace responda; la
proteccion local sigue disponible si no responde.

POST /api/heartbeat informa por separado la disponibilidad de SensorWatts.
Si el medidor falla o su campo Tiempo caduca, se conserva la ultima lectura
y el CSV marca las filas de relleno con sensorwatts_reused=True. Si todavia
no hay lectura previa, los campos electricos quedan vacios. Prueba Control
solo cuenta mediciones nuevas para completar las 30 de cada nivel.

- Pico: mas de 5000 ms sin heartbeat habilitado detiene la salida.
- PC: estado Pico sin actualizar por mas de 3.5 s, error SQLite, cola llena
  o escritura sin progreso por mas de 3.5 s provocan la parada.
- El inicio de la app confirma primero la salida detenida. La recuperacion de
  red, sensor o disco nunca reinicia automaticamente el calentamiento.
- Prueba Control avanza solo tras confirmar 30 commits por nivel y 30 segundos
  desde la aplicacion real, no por haber encolado 30 lecturas.

El PID conserva su parada por CVD invalida o con edad mayor de 1000 ms,
limite de 320 grados y protecciones PIO/cruce por cero. El cierre normal intenta
parar primero y despues vaciar la cola durante hasta 2 s. Un cierre abrupto puede
perder filas pendientes en RAM; los commits ya terminados permanecen en SQLite.

### Wi-Fi y diagnostico

Se ejecuta `wlan.config(pm=0xa11140)` inmediatamente despues de `wlan.connect()`
y otra vez al establecer o recuperar el enlace. Si el firmware lo rechaza, se
informa por consola y en network.power_management; no se anuncia como aplicado.
La API tambien devuelve network.rssi_dbm y network.reconnects.

El panel muestra latencia HTTP, edad de Pico y SensorWatts, filas pendientes,
fallos/recuperaciones HTTP, reconexiones Wi-Fi, RSSI, configuracion PM y ultima
causa de parada. Una recuperacion HTTP significa que volvio a responder despues
de errores; es distinta de una reconexion Wi-Fi de la Pico.

Reservar en el router la IP de la Pico (reserva DHCP por MAC), mantener cobertura
adecuada y revisar RSSI durante las pruebas fisicas. Esa configuracion del router
no se ha modificado desde el proyecto. La API es para la red local de confianza,
sin autenticacion; ejecutar una sola instancia de adquisicion por Pico.

## Verificacion

```powershell
version_6/.venv/Scripts/python -B -m unittest discover -s version_6/tests -v
```

25 pruebas automatizadas: PID local, watchdog, revision, parada prioritaria,
SQLite/CSV, barrido de 300 commits, errores de disco, sensor lento, disco lento,
ACK perdido sin repetir inicio, cache limitada, inicio tardio tras parada,
reinicio de Pico, respuestas fuera de orden, cola llena, limite total de espera,
recuperacion sin reactivar calor, potencia cero y configuracion PM al reconectar.
Incluyen una prueba HTTP real sobre sockets locales, arranque/cierre de las cinco
tareas y una hora de adquisicion con reloj simulado y 3600 muestras.

Estas pruebas no sustituyen una prueba prolongada del equipo fisico. Antes de
considerar validada la estabilidad del horno, probar cortes del AP, reinicios,
demoras de SensorWatts y escritura, perdida de señal, recuperacion y consumo de
memoria en la Pico durante varias horas. No se ha cargado este firmware ni se
han medido latencias reales del enlace Wi-Fi con el horno.

Referencias NiceGUI utilizadas: https://nicegui.io/documentation,
https://nicegui.io/documentation/plotly y https://nicegui.io/documentation/timer.

## Referencia temporal Vernier GDX-TC

Actualizar las dependencias de la PC con el comando de instalación anterior.
Enciende el GDX-TC y activa Bluetooth en la PC. Libera el sensor de Vernier
Graphical Analysis si está conectado allí. Pulsa **Escanear BLE**, selecciona el GDX-TC o GDX-TCA y pulsa **Conectar**. NiceGUI
activa el canal predeterminado tipo K documentado por Vernier. Si quieres filtrar por número de serie, antes de iniciar la app define
`$env:HORNO_GDX_TC_SERIAL = 'SERIE_DE_LA_ETIQUETA'`.

Cada fila de los CSV manual, Prueba Control y PID incluye `gdx_tc_k_c` y
`gdx_tc_age_s`. Se usa la última lectura válida al capturar la fila. Si falta o
supera 3.5 segundos de antigüedad, ambas celdas quedan vacías. La adquisición BLE
es independiente del PID y de las condiciones de arranque o parada. Para retirar
la referencia temporal, inicia la app con `$env:HORNO_GDX_TC = '0'`.

- [Manual del GDX-TC](https://www.vernier.com/manuals/gdx-tc/)
- [Biblioteca oficial godirect](https://github.com/VernierST/godirect-py)
