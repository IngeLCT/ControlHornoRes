# Horno Web en Raspberry Pi Pico 2 W

## Uso directo

### Arranque al alimentar la Pico

Para inicio automatico guardar **un solo archivo: `main.py`**, en la raiz de
la Raspberry Pi Pico desde Thonny. La copia del proyecto es identica al
programa autonomo probado e incluye todos los modulos y la pagina Web.
El generador tambien actualiza esta copia al reconstruir el programa.

Abrir `main.py` local, usar Guardar como / Raspberry Pi Pico y darle exactamente
el nombre `main.py`. No subir `generar_horno_web.py` ni las carpetas de pruebas.
Al desconectar y volver a alimentar la placa, MicroPython ejecuta ese archivo
automaticamente: conecta Wi-Fi, lee sensores y levanta el servidor. Las
resistencias arrancan en STOP y requieren Iniciar desde la pagina.
La creacion de esta copia local no instala por si sola el archivo en la placa.

El archivo para ejecutar con F5 en Thonny es **`horno_web_autonomo.py`**.
Incluye el controlador de ciclos, la lectura de la PT100, el cliente de
SensorWatts y la página Web; no necesita copiar otros módulos a la Pico.

La versión actual se ejecutó en la placa el 25 de noviembre de 2026. La dirección
obtenida por DHCP fue **http://192.168.1.81/**. La dirección puede cambiar si el
router asigna otra IP; Thonny imprime la dirección al conectarse.

1. Abrir `horno_web_autonomo.py` en Thonny y ejecutar con F5.
2. Esperar el mensaje `Servidor Web listo: http://.../`.
3. Abrir esa dirección desde un equipo o teléfono de la misma red.
4. Seleccionar de 0 a 60 ciclos con el slider, en pasos de un ciclo.
5. Pulsar **Iniciar** para habilitar la salida de GP9.
6. **Detener** o seleccionar **0** apagan la solicitud inmediatamente. Después
   se necesita pulsar Iniciar de nuevo.

El arranque siempre es en **STOP**, con 30 ciclos solicitados. Seleccionar un
número mayor que cero no arranca una salida detenida. Para un ciclo por ventana,
seleccionar 1 y pulsar Iniciar: se programa un ciclo completo y 59 apagados,
repitiendo ventanas de 60 ciclos. Los valores no nulos se aplican al comenzar
la siguiente ventana comprometida por el controlador.

Para terminar el programa usar el botón STOP de Thonny o Ctrl+C. La limpieza
del programa retira la habilitación y deja GP9 en LOW. No se reemplazó el
`main.py` de la placa ni se instaló arranque automático; la ejecución verificada
se hizo desde Thonny.

## Indicadores y visualización

- **Temperatura filtrada (°C):** el valor `temp_filt` de la PT100.
- **Voltaje (V):** campo `voltaje` de SensorWatts.
- **Corriente (A):** campo `corriente` de SensorWatts.
- **Potencia (W):** campo `potencia`, que es potencia activa según la propia
  página del equipo. No se calcula como voltaje multiplicado por corriente.
- **Potencia nominal (%):** ciclos solicitados divididos entre 60.
- **Barra de ciclos:** 60 barras que representan el programa de la ventana
  en curso; las activas aparecen verdes. Una solicitud pendiente todavía no
  cambia esa ventana.
- **Tiempos ON/OFF nominales:** programa de ciclos referido a 60 Hz. Por ejemplo,
  20 ciclos corresponden a 333.33 ms ON y 666.67 ms OFF.
- **Semiciclos activos/inactivos:** dos por cada ciclo completo, por ejemplo
  40 activos y 80 inactivos para 20/60.

En STOP la barra permanece apagada y el programa activo es cero, aunque se
hayan seleccionado 30 ciclos para el siguiente arranque. El nivel GP9 de la
página es una lectura puntual: el refresco Web no sirve para medir pulsos de
16.67 ms. La conmutación y su fase se verifican con osciloscopio.

Las medidas se consultan aproximadamente cada segundo; la página actualiza
el estado aproximadamente cada 500 ms. Si SensorWatts no responde, los
indicadores muestran `--`; un cero recibido del equipo sí se muestra como
0.00. Las lecturas que superan 3.5 s sin actualización dejan de mostrarse como
actuales. Ante pérdida de conexión con la Pico, la página indica que el estado
de la salida no se puede confirmar.

## PT100 conservada

`pt100.py` contiene las mismas funciones `ajustar_adc()` y `leer_temperatura()`
del archivo original `../PT100 TLC272/prueba_pt100_sensorwatts.py`, sin cambios
en su estructura de cálculo. También se conservaron VREF, ADC_MAX, I_MA, R0,
ALPHA_PT, ALFA_FILTRO, CAL_BAJA, CAL_ALTA, el periodo de 1000 ms y el promedio
de 16 lecturas. La comparación AST y las pruebas de secuencias verifican
la equivalencia de las funciones, constantes y resultados del filtro.

No se corrigió ni reinterpretó la calibración existente. Durante la comprobación
de la integración, el ADC entregó valores alrededor de 11000–13000 y el cálculo
original produjo temperaturas negativas alrededor de −150 °C. Se dejó visible
el valor calculado y se solicitó revisar alimentación/conexión de la placa
PT100; no se ajustaron fórmulas para forzar una temperatura esperada.

## GPIO

| GPIO | Función |
|---|---|
| GP8 | Zout, interrupciones de ambos flancos. |
| GP9 | Burst Fire de las resistencias, PIO2/SM0 (ID 8). |
| GP27 / ADC1 | PT100, mismo canal del código original. |
| GP10 | Se conserva sin configurar ni modificar en este programa. |
| STOP físico | Pendiente; se mantienen las protecciones y el STOP del programa. |

## Configuración y fuentes

| Archivo | Contenido |
|---|---|
| `main_horno_web.py` | Programa modular con tareas de temperatura, SensorWatts, Wi-Fi y diagnóstico. |
| `burst_fire.py` | Control de ciclos ya utilizado en las pruebas previas; no se modificó para la Web. |
| `config_horno.py` | GPIO, 30 ciclos iniciales, anticipación inicial de 500 us y timeout de 25 ms. |
| `pt100.py` | Constantes, funciones de temperatura originales y lector ADC. |
| `config_web.py` | Credenciales copiadas del programa existente, IP SensorWatts, puerto y periodos. |
| `sensorwatts.py` | Consulta HTTP asíncrona y extracción de medidas. |
| `http_pico.py` | Lectura/escritura HTTP con límites y tiempos máximos. |
| `web_horno.py` | Estado, API y servidor HTTP. |
| `web/index.html` | Interfaz, estilos y lógica del slider. No usa recursos externos. |
| `web_ui.py` | Página embebida, generada automáticamente. |
| `generar_horno_web.py` | Genera `web_ui.py` y el archivo autónomo. Se ejecuta en la computadora. |
| `horno_web_autonomo.py` | Resultado listo para F5 en la Pico. No editar manualmente. |

Después de cambiar las fuentes o la configuración, ejecutar en la computadora:

```powershell
python generar_horno_web.py
```

Después reabrir la versión generada en Thonny para usar el contenido actualizado.
El generador no se ejecuta en la Pico.

Parámetros Web principales:

| Parámetro | Valor inicial |
|---|---|
| `WEB_PORT` | 80 |
| `IP_SENSORWATTS` | 192.168.1.211, conservada del original. |
| `SENSORWATTS_PATH` | `/readings` |
| `SENSORWATTS_PERIOD_MS` | 1000 |
| `SENSORWATTS_TIMEOUT_MS` | 1500 |
| `SENSORWATTS_STALE_MS` | 3500 |
| `WEB_REQUEST_TIMEOUT_MS` | 2500 |
| `WEB_MAX_CLIENTS` | 4 |

La respuesta real comprobada de SensorWatts contiene `voltaje`, `corriente` y
`potencia` como cadenas numéricas. `SENSORWATTS_FIELDS` conserva ese mapeo.
Los datos de red no se devuelven como credenciales en la API ni se incluyen
en el HTML. La página y la API funcionan en la red local por HTTP.

## Funcionamiento durante comunicaciones

Temperatura, SensorWatts y el servidor usan tareas de `asyncio`. Se conservó el
endpoint de SensorWatts y se sustituyó el transporte bloqueante de `requests`
por un cliente asíncrono, para que una respuesta lenta no monopolice la atención
de las órdenes Web. El controlador de ciclos sigue ejecutándose por IRQ y PIO.

Se desactiva el ahorro de energía Wi-Fi mediante `wlan.config(pm=wlan.PM_NONE)`
cuando el firmware lo admite. La prueba inicial tuvo conectividad entrante
inestable y, con ese ajuste, se verificó la atención HTTP desde la computadora.
No se cambiaron opciones de red de la computadora ni del router.

Si la Pico detecta que perdió Wi-Fi, detiene el control; al reconectarse no lo
reactiva. Una pérdida de comunicación con SensorWatts invalida sus lecturas,
pero no es un control automático de temperatura o de potencia. No hay PID
ni se añadieron umbrales de temperatura al cálculo original.

Las órdenes incluyen una revisión del estado y una sesión de arranque, para
rechazar un START o cambio de potencia obsoleto después de STOP, un fallo o
un reinicio. Las órdenes de apagado se aceptan con prioridad. No se acepta
modificar potencia con una petición GET.

## API

| Método y ruta | Acción |
|---|---|
| `GET /` | Página del horno. |
| `GET /api/status` | Control, temperatura filtrada y lecturas eléctricas. |
| `POST /api/cycles` | JSON con `cycles`, `session` y `revision`; rango entero 0..60. Para apagar con 0 no se exige revisión. |
| `POST /api/start` | JSON con sesión y revisión actuales, leídas del estado. |
| `POST /api/stop` | JSON `{}`; detiene y retira la autorización de arranque. |

El navegador utiliza esta API automáticamente. Se validan el cuerpo JSON,
su tamaño, el origen de solicitudes del navegador y el tipo de contenido.

## Verificaciones

- 49 pruebas de software aprobadas, incluidas conservación de cálculo PT100,
  API, control de ciclos, datos obsoletos y parada mientras SensorWatts demora.
- JavaScript comprobado con `node --check`.
- Interfaz probada en navegador con 0, 1, 20, 59 y 60 ciclos, cambios por teclado,
  parada e inicio; esa fase usó un controlador simulado y estuvo identificada.
- Diseño revisado a 390 y 1180 px, sin desbordamiento horizontal detectado.
- Cliente de producción probado contra SensorWatts real.
- Archivo autónomo ejecutado en Pico 2 W, MicroPython 1.29.0.
- Página y API atendidas por la Pico real; cambios de solicitud 1, 20, 59, 60,
  0 y 30 comprobados **sin habilitar GP9**. El slider de la página real también
  se comprobó y se dejó con 30 ciclos solicitados, STOP y GP9 LOW.

Falta comprobar la señal de la PT100 en condiciones físicas correctas y volver
a validar con osciloscopio el control activo bajo tráfico Wi-Fi/HTTP. La prueba
de esta integración no activó resistencias ni confirmó conducción del SSR.
El servidor real se dejó ejecutándose en STOP desde Thonny.

Referencias oficiales: [asyncio de MicroPython](https://docs.micropython.org/en/latest/library/asyncio.html)
y [WLAN / PM_NONE](https://docs.micropython.org/en/latest/library/network.WLAN.html).
