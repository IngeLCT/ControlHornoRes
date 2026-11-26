# Resultados de verificación de software

Fecha: 24 de noviembre de 2026. Entorno: Windows, CPython 3.12.
No se ejecutó firmware en una Pico ni se conmutó una carga real.

## Pruebas automatizadas

Desde esta carpeta:

```powershell
python -m unittest discover -s tests -v
```

Resultado: **24 pruebas aprobadas**, sin dependencias externas.

| Cobertura | Resultado |
|---|---|
| Solicitudes 0, 1, 10, 15, 20, 30, 45, 59 y 60 | Dos ventanas simuladas completas por caso; ON/OFF esperados. |
| 60/60 continuo | Más de tres ventanas sin pulso de apagado. |
| Cambios 20→45, 60→59→60 | Diferidos a la ventana siguiente; no alteran la secuencia comprometida. |
| Adquisición | Salida LOW hasta ocho intervalos válidos consecutivos. |
| STOP y solicitud 0 | LOW inmediato; no rearme por volver a recibir señal o subir la solicitud. |
| STOP con activación pendiente | Cancelación del retardo y ausencia de pulso posterior. |
| Pérdida de señal / inicio sin señal | Watchdog PIO apaga y enclava dentro del presupuesto de 25 ms simulado. |
| CPU con IRQ enmascaradas | PIO apaga antes de ejecutar callback; una orden obsoleta no reactiva la SM enclavada. |
| Retardo anticipatorio pendiente al perder señal | Se incluye en el presupuesto total del watchdog. |
| Glitches cortos y falta de alternancia | Rechazo sin mover fase para glitches; fallo enclavado para señal inválida. |
| Frecuencia fuera del rango | Solicitud deshabilitada y LOW. |
| Detector asimétrico 7900/9000 us | Frecuencia medida con periodo completo de 16900 us; programación conserva pares de semiciclos. |
| Jitter súbito y FIFO atrasada | Fallo TIMING sin esperar la FIFO. |
| Presupuesto de trabajo ISR excedido | Apagado y fallo TIMING. |
| Tiempo y contadores modulares | Adquisición y ventanas correctas a través del wrap de ticks y contadores. |
| Parámetros inválidos | Rechaza valores fuera de rango, flotantes, bool y GPIO repetidas. |
| STOP opcional (no conectado) | Soporte simulado: pulsar apaga, mantener impide START, soltar no rearma. |
| API de estado y cierre | Programa y solicitud diferenciados; conducción física desconocida; callbacks desconectados al cerrar. |

El simulador interpreta las instrucciones del programa `_timed_output` y
modela tiempo modular, IRQ, FIFO y transiciones de GPIO. Sus atajos de ejecución
equivalen a iteraciones repetidas de los bucles de retardo/espera del programa.
No simula CPU RP2350, radio, latencia de interrupciones, SRAM/flash, pads, el
detector analógico ni el SSR. No demuestra que el firmware cumpla los tiempos
reales o que las ISR estén libres de toda asignación en una versión concreta.

## Comprobaciones adicionales

- Sintaxis de todos los archivos Python: correcta mediante `compile()` de CPython.
- Ensamblaje del programa con el ensamblador oficial `ports/rp2/modules/rp2.py`
  de MicroPython consultado ese día: correcto, **13 instrucciones**:

  ```text
  e020 8080 a027 0029 6030 0045 6001 604f 0000 0080 e000 c010 000c
  ```

  Ensamblar valida las instrucciones, no la temporización del hardware.
  El script de esta comprobación se ejecutó de forma puntual con el archivo
  oficial descargado en la carpeta temporal del equipo, fuera del proyecto.
  SHA-256 del archivo consultado:
  `5a9dc4e48ce272395768ac7273cf5e5ee48b36af5323f457c0d0c99e1ebcaf68`.
- Comparación AST con el programa original de PT100: `ajustar_adc`,
  `leer_temperatura` y `leer_sensorwatts` conservadas sin cambios.
- GP9 no usa PWM en los programas nuevos. El PWM de GP10 solo aparece en la
  prueba TC4424 adaptada, manteniendo los parámetros originales.
- Comparación AST de las constantes originales de temperatura y red:
  conservadas. No se alteraron calibración, credenciales ni destino de SensorWatts.

## Pendiente de validar físicamente

- Firmware instalado y disponibilidad de SM8/PIO2 y de IRQ hardware.
- Niveles de GP8, ambas polaridades, desfase y dispersión del detector.
- Modelo del SSR, versión Zero Crossing, compatibilidad de entrada con TC4424.
- Calibración de `advance_us` y `pio_latency_us` en condiciones de carga reales.
- Conteo de corriente de carga para toda la tabla, especialmente 0/1/59/60.
- Ausencia de semiciclos extra/faltantes y equilibrio positivo/negativo.
- Pérdida de señal, STOP serial, cambios y reconexión Wi-Fi/GC bajo carga.
- Conexión y prueba del STOP físico, aplazado por el usuario.

El procedimiento de osciloscopio y los límites de la solución se detallan en
`README_BURST_FIRE.md`. No se afirma sincronización física verificada.

## Prueba posterior del contador en la Pico — 25 de noviembre de 2026

Se ejecutó `prueba_contador_cruces.py` desde Thonny en COM3, en una Raspberry
Pi Pico 2 W / RP2350 con MicroPython 1.29.0. Antes de encender el detector se
observaron ventanas con cero flancos y sin reportes perdidos. Tras confirmar el
usuario que encendió el detector, se revisó la consola del contador en ejecución.

Las ventanas observadas 107, 108, 114, 115, 140 y 141 informaron cada una:

- Ventana programada: 1000000 us.
- 120 flancos, 60 subidas y 60 bajadas; 60 referencias de ciclo.
- Frecuencia medida aproximadamente 60.03–60.05 Hz.
- Intervalo medio de semiciclo aproximadamente 8327–8329 us.
- Cero intervalos cortos, largos y niveles repetidos en esas ventanas.
- Cero reportes perdidos.
- GP9 configurado en LOW; GP10 sin modificar.

El conteo observado es consistente con la señal nominal de 60 Hz. Las ventanas
enumeradas son muestras leídas en pantalla, no un registro exhaustivo de todas
las ventanas intermedias. No se comparó simultáneamente contra un contador
externo u osciloscopio; esta observación no demuestra ausencia absoluta de
flancos perdidos. Esta etapa valida la recepción y el diagnóstico en GP8 bajo
esta prueba, no la conmutación de las resistencias ni los tiempos del SSR.
El contador se dejó ejecutándose en Thonny.

## Preparacion de la prueba GP9 — 25 de noviembre de 2026

Se prepararon `preparar_prueba_gp9.py` y su version independiente para Thonny,
`prueba_gp9_autonoma.py`, generada desde el controlador, configuracion y consola
actuales con `generar_prueba_gp9.py`. No requiere sustituir `main.py` en la Pico.

La suite completa del equipo pasa **33 pruebas**. Las dos nuevas comprueban
que la preparacion verifica sincronizacion y watchdog PIO solicitando solo
0 ciclos, sin ninguna transicion HIGH en GP9 en el simulador, y que se rechaza
la preparacion sin senal de cruce. Tambien se verificaron sintaxis del archivo
generado, ausencia de imports locales pendientes y equivalencia AST de las
definiciones del controlador, consola y preparacion con sus fuentes originales.

La preparacion esta configurada para dejar 30 ciclos solicitados en STOP,
sin modificar GP10. La autoprueba de cero y el nuevo programa **todavia no se
han ejecutado en la Pico**: el control de aplicaciones devolvio
`failed to activate captured window` al intentar restaurar Thonny, incluido
el intento de recuperacion. Se solicito al usuario dejar Thonny visible para
continuar. No se envio START ni se solicito potencia en esta etapa.

## Integracion Web + PT100 + SensorWatts — 25 de noviembre de 2026

Se completo `main_horno_web.py` y la version `horno_web_autonomo.py` para F5.
El controlador Burst Fire se conserva. Las funciones y constantes de
temperatura se copiaron al modulo `pt100.py` y se verificaron mediante AST y
comparacion de resultados para secuencias de ADC, incluido el filtro y la
recuperacion despues de entradas en limite. No se modificaron formulas ni
calibracion. Se conserva el promedio de 16 lecturas y el periodo de 1 s.

### Software y navegador

- Suite completa: **49 pruebas aprobadas** (33 previas y 16 de la integracion).
- Las pruebas Web incluyen validacion de API, prioridad de STOP frente a
  ordenes antiguas, sesion de arranque, cambio diferido de ventana, datos
  obsoletos y respuesta a STOP mientras una consulta SensorWatts tarda.
- JavaScript validado con `node --check`.
- Navegador con controlador simulado: slider en 0/1/20/59/60, START, STOP,
  incremento por teclado de 0 a 1 sin rearme, 60 barras y estados correctos.
- Para 20/60: 333.33 ms ON, 666.67 ms OFF, 40 semiciclos activos y 80 inactivos.
- Versiones de 390 px y 1180 px revisadas; se corrigio el acomodo de las
  tarjetas y el ajuste de la etiqueta de temperatura en pantalla estrecha.
- Sin errores de consola del navegador en la comprobacion final.
- La vista previa estaba marcada como simulada; su servidor local se cerro.

### Lecturas y ejecucion reales

Se consulto `http://192.168.1.211/readings` y la pagina del propio SensorWatts.
Se confirmaron los campos `voltaje`, `corriente` y `potencia`, recibidos como
cadenas, con unidades V, A y W (potencia activa). El cliente asincrono de
produccion tambien recupero medidas reales desde la computadora.

Se ejecuto el archivo autonomo desde Thonny en la Pico 2 W con MicroPython
1.29.0. La primera ejecucion detecto que MicroPython no admite borrar slices
de bytearray con `del`; se corrigio el lector HTTP para usar slicing y se
regenero el autonomo. La siguiente ejecucion recibio SensorWatts. Se desactivo
el ahorro de energia Wi-Fi para el servidor y se comprobo acceso entrante.

La Pico obtuvo `192.168.1.81` y atendio HTTP 200 para `/` y `/api/status`.
La pagina recibida tenia 17704 bytes. Medidas de ejemplo observadas desde
la Pico: 121.2 V, 0.00 A y 0.01 W; son instantaneas variables, no calibraciones.

La API real acepto solicitudes de 1, 20, 59, 60, 0 y 30 ciclos permaneciendo
deshabilitada y con GP9 LOW. Se comprobo el slider Web contra la Pico real
sin pulsar Iniciar. Estado final: 30 ciclos solicitados, STOP, GP9 LOW,
GP10 sin modificar. El servidor sigue ejecutandose desde Thonny; no se
reemplazo `main.py` ni se habilito arranque automatico.

La PT100 fue leida, pero el ADC observado alrededor de 11000–13000 produjo
temperaturas negativas con la formula original. Se informo al usuario y se
solicito confirmar alimentacion y conexion a GP27. Se mantuvo intacta la
calibracion y no se sustituyeron las lecturas por valores simulados.

Quedan pendientes la validacion fisica de la entrada PT100 y las mediciones
de conmutacion/semiciclos con el nuevo trafico Wi-Fi. No se activo GP9 ni se
afirmo conduccion del SSR en las pruebas de esta integracion.
