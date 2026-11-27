# Versión 5: control PID de temperatura

Conserva el control manual, Prueba Control, la temperatura CVD y la estructura
modular de V4. Añade un experimento PID independiente. `version_4` se conserva
sin cambios. Esta versión está preparada para cargar; el PID todavía no se ha
instalado ni probado en la Pico física.

## Uso del PID

1. Abrir el panel y esperar lecturas válidas de PT100 y SensorWatts.
2. Seleccionar **Temperatura objetivo: 30 a 300 °C, pasos de 10 °C**.
3. Pulsar **Iniciar PID** con el control detenido. Selecciona Tiempo Variable
   y ajusta automáticamente la potencia entre 0 y 100 %.
4. Se puede cambiar el objetivo durante el experimento. El panel muestra CVD
   filtrada usada por el PID, error, salida y ganancias.
5. Pulsar **Detener PID** o **Detener** para apagar y conservar el registro.
6. Pulsar **Descargar CSV PID**, al final del panel, para guardar el archivo.

El PID se ejecuta en la Pico cada segundo usando la última lectura CVD filtrada
del PT100, muestreado cada 100 ms. No espera a SensorWatts para calcular la
potencia. La salida se redondea a ciclos completos dentro de la ventana de 60
ciclos: resolución aproximada de 1.67 %. Los cambios se aplican en la siguiente
ventana, sincronizados con el cruce por cero.

Para porcentajes de la tabla conserva su patrón ON/OFF. Para valores intermedios
distribuye los ciclos encendidos a lo largo de la ventana. El control manual
sigue usando pasos de 10 % y sus dos modos.

La salida PID puede quedar en 0 % sin terminar el experimento; al bajar la
temperatura vuelve a suministrar calor si corresponde. La orden manual de 0 %
o Detener apaga inmediatamente y exige un nuevo inicio. El slider manual y el
selector de modo se bloquean durante el PID. El horno solo aporta calor; una
reducción de temperatura depende de su enfriamiento natural.

## Ajustes iniciales

El panel incluye entradas **Kp**, **Ki** y **Kd** y el botón **Aplicar Kp, Ki y Kd**.
Admite decimales no negativos de 0 a 1000000. Los cambios se envían juntos a la
Pico y se pueden aplicar antes del inicio o durante el PID; en marcha se usan
en el siguiente cálculo sin reiniciar el experimento, su integral ni su registro.
El CSV conserva las ganancias vigentes en cada muestra. Los campos pendientes
de aplicar se conservan al refrescar las mediciones y bloquean Iniciar PID hasta
aplicarlos. Durante Prueba Control se bloquea su edición.

Los cambios de la interfaz permanecen hasta reiniciar la Pico. Para modificar
los valores de arranque, editar `config.py`:

| Parámetro | Valor inicial | Unidad o función |
| --- | --- | --- |
| `PID_KP` | 2.0 | % / °C |
| `PID_KI` | 0.03 | % / (°C·s) |
| `PID_KD` | 10.0 | %·s / °C |
| `PID_PERIOD_MS` | 1000 | Periodo del cálculo en ms |
| `PID_D_FILTER_S` | 2.0 | Constante del filtro de la derivada en s |
| `PID_TEMP_STALE_MS` | 1000 | Edad máxima de la lectura PT100 en ms |
| `PID_TEMP_LIMIT_C` | 320.0 | Umbral de parada por CVD filtrada en °C |

Son valores iniciales ajustables, pendientes de afinar con la respuesta del horno
real. El algoritmo limita salida e integral a 0–100 %, evita acumular integral
en la dirección de saturación y calcula la derivada sobre la medida para evitar
un impulso derivativo al cambiar el objetivo.

El PID se detiene ante CVD inválida o caducada, temperatura filtrada de 320 °C o
más, pérdida de Wi-Fi, fallo del controlador, más de 3500 ms sin nueva medición
de SensorWatts, más de 10 s sin confirmación de guardado del navegador o cola
llena. Conserva las protecciones PIO y de cruce por cero. La recuperación de una
conexión o un sensor no reinicia la calefacción.

## Registros y descarga manual

**No hay descargas automáticas** al detener, seleccionar 0 %, completar Prueba
Control ni finalizar el PID por un fallo. Los botones inferiores descargan sus CSV:

| Botón | Archivo | Base IndexedDB |
| --- | --- | --- |
| Descargar CSV | `mediciones_horno.csv` | `horno_registro_v5_cvd` |
| Descargar CSV de prueba | `prueba_control_horno.csv` | `horno_prueba_porcentaje_v5_cvd` |
| Descargar CSV PID | `experimento_pid_horno.csv` | `horno_pid_v5_cvd` |

El CSV PID guarda tiempo transcurrido, tiempo de SensorWatts, temperatura
objetivo, CVD filtrada y sin filtrar, error, salida PID calculada, potencia
solicitada y activa, número de ciclos, voltaje, corriente, potencia medida,
secuencia y Kp/Ki/Kd. La salida PID es una orden en porcentaje; la potencia
medida está en W. Los porcentajes solicitado y activo permiten identificar
el cambio pendiente entre ventanas.

Se guarda una fila por nueva marca de tiempo de SensorWatts, aproximadamente una
por segundo. La CVD de cada fila corresponde a la muestra PT100 capturada junto
con esa medición. La cola de la Pico admite 32 muestras pendientes; el navegador
confirma cada fila después de completar su escritura en IndexedDB. Repetir una
confirmación no duplica filas.

Mantener una sola pestaña abierta durante el experimento. Los datos se guardan en
ese navegador y origen, no en un archivo permanente de la Pico. Las filas ya
guardadas se conservan al recargar o detener; las pendientes requieren que la
Pico siga encendida y se reconecte a tiempo. Cada nuevo inicio reemplaza solo el
registro de su propia base. Las bases V4 permanecen separadas.

## Funciones conservadas de V4

Al encender: salida detenida, 0 % y Tiempo Variable. Seleccionar potencia no
arranca la salida. **Prueba Control** recorre 10 %, 20 %…100 % en el modo
seleccionado, espera al menos 30 s desde la aplicación real de cada nivel y guarda
30 mediciones nuevas por nivel. Al finalizar apaga y conserva los 300 registros
para descarga manual. Una parada anticipada conserva el parcial.

Tabla de `251126_TABLA_CONTROL_PID.xlsx`, hoja `CONT_POT`, B5:H15:

| Potencia | Tiempo Constante ON/OFF por ventana | Tiempo Variable ON/OFF por bloque |
| --- | --- | --- |
| 0 % | 0 / 60 | 0 / 60 |
| 10 % | 6 / 54 | 1 / 9 |
| 20 % | 12 / 48 | 1 / 4 |
| 30 % | 18 / 42 | 3 / 7 |
| 40 % | 24 / 36 | 4 / 6 |
| 50 % | 30 / 30 | 1 / 1 |
| 60 % | 36 / 24 | 3 / 2 |
| 70 % | 42 / 18 | 7 / 3 |
| 80 % | 48 / 12 | 4 / 1 |
| 90 % | 54 / 6 | 9 / 1 |
| 100 % | 60 / 0 | 60 / 0 |

Al 20 % variable se repite `ON OFF OFF OFF OFF` doce veces en 60 ciclos. Tiempo
Constante agrupa los ciclos ON al inicio. Los tiempos de tabla usan 16.666 ms
por ciclo; la conmutación real sigue el cruce por cero. Al 100 % mantiene HIGH
entre ventanas.

PT100 conserva solo CVD y filtro exponencial alfa 0.8, lectura cada 100 ms en
GP27, VREF 3.3 V, ganancia 14.44, corriente 0.95 mA y R0 100 ohmios. CVD usa
A=3.9083e-3 y B=-5.775e-7 desde 0 °C. No hay cálculo lineal. El ADC raw se usa
internamente, sin imprimirlo, enviarlo a la API ni mostrarlo en el panel.

Se conserva el cierre explícito de sockets de SensorWatts ante cancelaciones y
conexiones fallidas, reintentos de 2, 4 y hasta 8 s y periodo de 1 s tras una
lectura correcta. Esto conserva la corrección de agotamiento de memoria
verificada en la versión anterior con alimentación externa y sin USB.

## Archivos para subir a la Pico

Copiar **estos 10 archivos de `version_5` juntos en la raíz de la placa**,
reemplazar los anteriores y reiniciar. Después, recargar la página del panel.

| Archivo | Función |
| --- | --- |
| `main.py` | Entrada y arranque automático. |
| `app_horno.py` | Wi-Fi, arranque, cierre y coordinación de tareas. |
| `config.py` | GPIO, Wi-Fi, SensorWatts, servidor y ajustes PID. |
| `burst_fire.py` | PIO, cruces por cero, potencia y protecciones. |
| `pt100.py` | ADC, CVD, filtro y muestreo. |
| `sensorwatts.py` | Consulta de mediciones eléctricas. |
| `pid_horno.py` | PID, supervisión y cola del experimento. |
| `web_horno.py` | Estado, órdenes, API y Prueba Control. |
| `http_pico.py` | Transporte HTTP con límites. |
| `web_ui.py` | Interfaz web integrada. |

Verificar los datos de Wi-Fi e IP de SensorWatts en `config.py`. GP8 recibe Zout,
GP9 controla resistencias y GP27 lee PT100; GP10 sigue reservado. No subir
`web/`, pruebas, generador ni este documento.

## Desarrollo y API

Las fuentes de la interfaz están en `web/index.html`, `web/estilos.css`,
`web/control.js` y `web/registro.js`. Tras editarlas, ejecutar desde la raíz:

```powershell
python version_5/generar_horno_web.py
```

Solo actualiza `web_ui.py`; conserva el arranque modular. Se conservan
`/api/status`, `/api/power`, `/api/mode`, `/api/start`, `/api/stop` y las rutas
`/api/test/…`. La potencia manual admite enteros 0–100 múltiplos de 10.

| Método y ruta nueva | Función |
| --- | --- |
| POST `/api/pid/target` | Objetivo entero `target_c`, 30–300 múltiplo de 10. |
| POST `/api/pid/gains` | Aplica juntos `kp`, `ki` y `kd` numéricos de 0 a 1000000. |
| POST `/api/pid/start` | Inicia con el objetivo seleccionado. |
| POST `/api/pid/stop` | Parada PID incondicional. |
| GET `/api/pid/records?run=…&after=…` | Muestras pendientes posteriores a la secuencia. |
| POST `/api/pid/ack` | Confirma `session`, `run` y `sequence` ya guardada. |

Inicio, objetivo y ganancias incluyen `session` y `revision` vigentes. Detener y potencia
manual 0 tienen prioridad sin depender de esos campos.

## Verificación

89 pruebas Python y 10 JavaScript: protecciones, porcentajes, CVD, sockets,
barrido, PID, saturación, cambio de objetivo, parada y registro sin descargas
automáticas. Una simulación térmica comprueba aproximación y mantenimiento de
30, 150 y 300 °C en un modelo de primer orden; no es una calibración física.

En navegador local se comprobó inicio PID, cambio de objetivo durante la marcha,
bloqueo de controles manuales, parada y descarga manual. El CSV descargado
contenía 33 mediciones y los 17 campos esperados, incluidas las ganancias.
También se verificaron las entradas Kp/Ki/Kd con decimales, la aplicación antes
del inicio y durante el PID, y la recuperación de los valores al recargar el
panel. El experimento siguió registrando al cambiar las ganancias.

```powershell
python -B -m unittest discover -s version_5/tests -q
node --check version_5/web/control.js
node --check version_5/web/registro.js
```

Las pruebas IndexedDB usan `fake-indexeddb` solo en la computadora:

```powershell
npm install --prefix "$env:TEMP\codex-horno-v5-tests" --no-package-lock --ignore-scripts --no-audit --no-fund fake-indexeddb
$env:NODE_PATH = Join-Path $env:TEMP 'codex-horno-v5-tests\node_modules'
node --test version_5/tests/test_registro.js
```

Vista previa sin hardware:

```powershell
python -B version_5/tests/preview_prueba.py
```

Abrir http://127.0.0.1:8767/. Reloj cinco veces más rápido y cierre a los tres
minutos. No conecta con la Pico ni SensorWatts.
