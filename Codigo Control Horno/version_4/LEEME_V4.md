# Version 4: porcentaje de potencia y temperatura CVD

El control usa un selector de **0 a 100 % en pasos de 10 %**. Al encender la
Pico inicia en STOP, 0 % y Tiempo Variable. Seleccionar potencia no arranca
la salida; Iniciar la habilita. STOP o 0 % apagan inmediatamente y requieren
un nuevo inicio.

## Tabla de potencia

Fuente: `251126_TABLA_CONTROL_PID.xlsx`, hoja `CONT_POT`, celdas B5:H15.
El archivo Excel se conserva sin cambios.

| Porcentaje | Fijo ON/OFF en 60 ciclos | Variable ON/OFF por bloque | ON variable (ms) | OFF variable (ms) |
| --- | --- | --- | --- | --- |
| 0 % | 0 / 60 | 0 / 60 | 0.000 | 999.960 |
| 10 % | 6 / 54 | 1 / 9 | 16.666 | 149.994 |
| 20 % | 12 / 48 | 1 / 4 | 16.666 | 66.664 |
| 30 % | 18 / 42 | 3 / 7 | 49.998 | 116.662 |
| 40 % | 24 / 36 | 4 / 6 | 66.664 | 99.996 |
| 50 % | 30 / 30 | 1 / 1 | 16.666 | 16.666 |
| 60 % | 36 / 24 | 3 / 2 | 49.998 | 33.332 |
| 70 % | 42 / 18 | 7 / 3 | 116.662 | 49.998 |
| 80 % | 48 / 12 | 4 / 1 | 66.664 | 16.666 |
| 90 % | 54 / 6 | 9 / 1 | 149.994 | 16.666 |
| 100 % | 60 / 0 | 60 / 0 | 999.960 | 0.000 |

**Tiempo Constante** enciende los ciclos consecutivos de la columna Fijo al
principio de cada ventana. **Tiempo Variable** repite el bloque de la tabla
hasta completar los 60 ciclos: al 20 %, `ON OFF OFF OFF OFF` se repite 12 veces;
al 30 %, `ON ON ON OFF OFF OFF OFF OFF OFF OFF` se repite 6 veces.

La pagina muestra tanto el bloque ON/OFF y sus tiempos de tabla como los
acumulados por ventana. Los tiempos de bloque usan los 16.666 ms por ciclo del
Excel. La conmutacion real sigue los cruces por cero medidos; una ventana es
nominalmente de 1000 ms a 60 Hz. La diferencia entre 999.960 y 1000 ms es el
redondeo del valor de ciclo de la tabla.

Los cambios de porcentaje y modo se aplican juntos al comienzo de la siguiente
ventana. Al 100 % se mantiene HIGH continuo entre ventanas, sin pulsos de apagado.
El control de bajo nivel conserva su resolucion de ciclos para diagnosticos;
la API del panel admite exclusivamente los porcentajes definidos en la tabla.

## PT100: solamente CVD

Se toma una lectura ADC en GP27 cada 100 ms. Se conserva la conversion electrica:
VREF=3.3, ADC_MAX=65535, ganancia=14.44, corriente=0.95 mA y R0=100 ohmios.
Sobre esa resistencia se calcula CVD con A=3.9083e-3 y B=-5.775e-7:

```text
x = R / R0 - 1
T = 2*x / (A + sqrt(A*A + 4*B*x))
Tf = 0.8*T + 0.2*Tf_anterior
```

La primera lectura valida inicializa el filtro. La rama CVD se usa desde 0 C
(R >= R0). Una resistencia fuera de dominio o un ADC en sus limites invalida
la temperatura y reinicia el filtro. La pagina muestra CVD filtrada y CVD sin
filtrar. La lectura ADC raw se usa solo internamente para la conversion:
no se imprime en consola, no se publica en la API ni se muestra en la pagina.
Se eliminaron el otro calculo de temperatura, su
coeficiente, su filtro, sus tarjetas, su comparacion y sus columnas de CSV.

La lectura publicada de temperatura se captura cuando cambia Tiempo de
SensorWatts, junto con la marca de tiempo de esa muestra PT100. Caduca a los
3500 ms; muestrear otra vez el PT100 no rejuvenece una muestra ya publicada.

## Prueba Control

El boton esta junto a Iniciar y recorre **10 %, 20 %, ... 100 %** en el modo
seleccionado. Cada nivel espera al menos 30 segundos desde su aplicacion real
y guarda exactamente 30 mediciones nuevas de SensorWatts. Al completar el
nivel 100 %, la Pico se detiene y el navegador descarga
`prueba_control_horno.csv`, con **300 registros**. La duracion nominal es
aproximadamente 5 minutos, mas las esperas de aplicacion de ventanas y muestras.

El registro de prueba contiene:

- `numero_ciclos`: ciclos activos de la ventana (6, 12, ... 60).
- `potencia_nominal_pct`: porcentaje del nivel (10, 20, ... 100).
- `voltaje_V`, `corriente_A`, `potencia_W`: valores medidos por SensorWatts.
- `temperatura_cvd_filtrada_C`: CVD filtrada de la misma muestra publicada.
- `sensorwatts_tiempo_s`, `tiempo_s`, `numero_registro`: referencias de tiempo
  y secuencia de registro.

Una temperatura no valida queda vacia. El registro manual tambien conserva la
CVD sin filtrar y los porcentajes solicitado y activo.

Mantener una sola pestaña del panel abierta. La Pico conserva hasta 32 muestras
pendientes y solo las retira despues de que el navegador confirme su guardado
en IndexedDB. Una confirmacion perdida se puede repetir sin duplicar filas.
El CSV final espera a que se haya guardado la ultima muestra.

La prueba se detiene ante STOP, 0 %, perdida de Wi-Fi, fallo del controlador,
mas de 3500 ms sin mediciones nuevas o mas de 10 s sin confirmaciones del
navegador. Tambien se detiene si se llena la cola. Conserva y descarga el
registro parcial. No inventa muestras para completar un nivel. Recargar permite
recuperar el registro de la misma prueba si se reconecta a tiempo.

Las bases de esta actualizacion son `horno_registro_v4_cvd` para Iniciar y
`horno_prueba_porcentaje_v4_cvd` para Prueba Control. Los registros anteriores
permanecen en sus bases originales. Cada nuevo inicio reemplaza solamente
el registro de su propia base. Hay botones de descarga independientes.

## Archivos para la Pico

Siguen siendo **9 archivos**, todos juntos en la raiz de la placa:

| Archivo | Responsabilidad |
| --- | --- |
| `main.py` | Punto de entrada. |
| `app_horno.py` | Arranque, cierre, Wi-Fi y coordinacion de tareas. |
| `config.py` | GPIO, parametros de control, Wi-Fi, SensorWatts y servidor. |
| `burst_fire.py` | PIO, cruces por cero, tabla de potencia y protecciones. |
| `pt100.py` | ADC, CVD, filtro y tarea de muestreo de 100 ms. |
| `sensorwatts.py` | Cliente TCP/HTTP, validacion y consulta periodica. |
| `web_horno.py` | Estado, ordenes, API y barrido automatico. |
| `http_pico.py` | Lectura y escritura HTTP con limites. |
| `web_ui.py` | Pagina integrada generada para la Pico. |

Para actualizar desde la V4 compacta anterior, reemplazar **estos cuatro** y
reiniciar la placa:

```text
burst_fire.py
pt100.py
web_horno.py
web_ui.py
```

Despues recargar la pagina del navegador para recibir la nueva interfaz.
La version anterior de la API `/api/cycles` deja de estar disponible. La nueva
orden es POST `/api/power` con `percent` entero, `session` y `revision`; valores
fuera de 0 a 100 o que no sean multiplos de 10 se rechazan. `/api/mode`,
`/api/start`, `/api/stop` y las rutas de la prueba mantienen su funcion.

GP8 recibe Zout, GP9 controla resistencias y GP27 lee PT100. GP10 sigue reservado.
Las protecciones PIO, la anticipacion y la parada por perdida de red se conservan.

## Modificar la pagina

Las fuentes estan separadas en `web/index.html`, `web/estilos.css`,
`web/control.js` y `web/registro.js`. Tras editarlas, ejecutar desde la raiz:

```powershell
python version_4/generar_horno_web.py
```

El generador solo escribe `web_ui.py`. No junta los modulos en `main.py`.
`web/`, el generador, las pruebas y este documento se quedan en la computadora.

## Correccion de conexion conservada

Se conserva el cierre explicito del socket de SensorWatts, incluso si vence el
tiempo de espera antes de completar la conexion. Los errores consecutivos se
reintentan a los 2, 4 y hasta 8 segundos. Una lectura correcta restablece el
periodo de 1 segundo.

La correccion de red de la revision anterior se verifico en la Pico 2 W:
30 consultas HTTP correctas con SensorWatts sin responder y otras 25 despues
de reiniciar sin USB con alimentacion externa. No reaparecio `ENOMEM`.

## Verificacion de esta actualizacion

**72 pruebas de Python y 7 de JavaScript aprobadas.** Se comprueban las
protecciones PIO, los once porcentajes y sus tiempos de tabla, dos ventanas
por porcentaje en ambos modos, cambios pendientes, validacion de la API,
CVD y su filtro, caducidad, cierre de sockets y el barrido de 300 registros.

```powershell
python -B -m unittest discover -s version_4/tests -v
node --check version_4/web/control.js
node --check version_4/web/registro.js
```

Para las pruebas IndexedDB, instalar una dependencia solo en la computadora:

```powershell
npm install --prefix "$env:TEMP\codex-horno-v4-tests" --no-package-lock --ignore-scripts --no-audit --no-fund fake-indexeddb
$env:NODE_PATH = Join-Path $env:TEMP 'codex-horno-v4-tests\node_modules'
node --test version_4/tests/test_registro.js
```

Tambien se verifico la pagina en el navegador con datos simulados: pasos de
10 %, patron 1 ON/4 OFF al 20 %, 3 ON/7 OFF al 30 %, CVD, parada manual y
barrido completo de diez niveles con descarga automatica. Se abrio el CSV
descargado y se comprobaron 300 filas, 30 por nivel, sin columnas del calculo
retirado. El CSV manual tambien se reviso.

Para abrir la simulacion local:

```powershell
python -B version_4/tests/preview_prueba.py
```

Abrir http://127.0.0.1:8766/. El reloj de la vista previa avanza cinco veces
mas rapido; no conecta con la Pico ni SensorWatts. El servidor se cierra
tras tres minutos.

La actualizacion de porcentajes y CVD esta lista en esta carpeta y todavia
no se ha cargado en la Pico. Su verificacion de patrones se hizo con la PIO
simulada; no se realizo un barrido con carga fisica.
