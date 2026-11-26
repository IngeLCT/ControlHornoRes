# Control de resistencias por ciclos completos — Pico 2 W

**Integración Web, PT100 y SensorWatts:** ver `LEEME_HORNO_WEB.md`.
El programa autónomo para Thonny es `horno_web_autonomo.py`.

Implementación preparada el 24 de noviembre de 2026. GP8 recibe Zout y
**solo GP9** usa Burst Fire. STOP físico pendiente por indicación del usuario.
La sincronización física y la conducción del SSR **todavía no están verificadas**.

## Archivos y alcance de la integración

| Archivo | Uso |
|---|---|
| `burst_fire.py` | Clase reutilizable `BurstFireController`, IRQ de ambos flancos, programador y watchdog PIO. |
| `config_horno.py` | GPIO, solicitud inicial de 30 ciclos, anticipación y timeout. |
| `consola_burst.py` | Comandos seriales y diagnóstico aproximadamente cada segundo. |
| `prueba_burst_fire.py` | Prueba independiente de GP9; no configura GP10. |
| `main_horno.py` | Integración con la prueba disponible del PT100, Wi-Fi y SensorWatts. |
| `prueba_tc4424_burst.py` | Adaptación de banco del TC4424, 30 segundos; GP10 conserva su PWM original. |
| `tests/` | Pruebas CPython con simulación de GPIO, IRQ, tiempo y las instrucciones PIO utilizadas. |
| `RESULTADOS_PRUEBAS.md` | Resultados de software y verificación física pendiente. |

Antes de crear archivos se revisaron la carpeta actual y el árbol del proyecto
`Control Horno Resistencias`. La carpeta de código contenía solamente el TXT.
Los programas disponibles eran `../PT100 TLC272/prueba_pt100_sensorwatts.py` y
`../SSR HGN-210D/pruebaTC4424.py`. No se encontró un programa principal completo
con control de ventilador y STOP. Los originales permanecen conservados como referencia.

`main_horno.py` mantiene las funciones de lectura/calibración del PT100 y lectura
HTTP de SensorWatts sin cambios; también conserva la configuración de Wi-Fi y
el periodo original de muestreo. No se añadió PID. No configura el ventilador.
La prueba alternativa del TC4424 conserva para GP10 exactamente 1 kHz y
`duty_u16(49152)` (75 %) de su prueba original. No ejecutar ambas pruebas a la vez.

## GPIO

| GPIO | Dirección | Función | Observación |
|---|---|---|---|
| GP8 | Entrada digital | Zout, ambos flancos | Confirmado por el usuario. Lógica compatible con 3.3 V. |
| GP9 | Salida PIO | TC4424 IN-A → SSR resistencias | HIGH solicita ON, LOW solicita OFF. Inicial LOW. |
| GP10 | Reservada/salida PWM existente | TC4424 IN-B → ventilador | No usa Burst Fire. Solo la prueba TC4424 configura su PWM original. |
| GP27 / ADC1 | Entrada analógica | PT100/TLC272 | Asignación del programa de temperatura existente. |
| Sin asignar | Pendiente | STOP físico | `STOP_PIN = None`. Disponible STOP por consola y por API. |

La referencia de conexión existente identifica GP9 como resistencias y GP10
como ventilador; la prueba PT100 utiliza GP27. GP8 fue asignada por el usuario.
La salida del detector debe ser digital de 0–3.3 V, nunca los 3 VCA directamente
ni una salida de 5 V. Comprobar niveles y compartir GND en el lado aislado.

## Puesta en marcha en Thonny

### Primera etapa: contar cruces, sin activar resistencias

Ejecutar `prueba_contador_cruces.py` con F5. Esta prueba independiente pone GP9
en LOW, no importa el controlador de potencia y no configura GP10. Configura
GP8 como entrada con pull-down y ambas interrupciones hardware. La consola
imprime `LISTO` y reporta ventanas fijas de 1000000 us, aunque la impresión se
retrase. Cuenta los flancos sin filtrarlos y marca intervalos demasiado cortos,
largos o niveles repetidos. Un búfer conserva hasta siete ventanas terminadas
si la consola se demora; informa cualquier reporte descartado.

A 60 Hz se esperan aproximadamente **120 flancos, 60 subidas y 60 bajadas por
segundo**. La frecuencia se calcula con periodos completos entre subidas.
`ciclos_ref` es el número de subidas de la ventana; no mide ciclos conducidos
por la carga. Descartar la primera ventana parcial al encender el detector.
Una frecuencia real algo distinta de 60 Hz puede producir alguna ventana de
119 o 121 flancos sin implicar por sí sola una pérdida de interrupciones:
comparar frecuencia, intervalos y varias ventanas consecutivas. La referencia
de un segundo corresponde al reloj de la Pico y no es una calibración externa.

Para detener, usar Ctrl+C o el botón STOP de Thonny. El archivo se puede ejecutar
desde el equipo sin sustituir `main.py` ni activar el control de potencia.
Las siete pruebas específicas se ejecutan en el equipo con
`python -m unittest discover -s tests -p test_contador_cruces.py -v`.

### Etapa posterior: control de potencia

Para preparar la prueba de GP9 directamente con F5, sin instalar modulos en
la memoria de la Pico, se dispone de `prueba_gp9_autonoma.py`. Se genera desde
las fuentes actuales con `python generar_prueba_gp9.py`; no editar manualmente
el archivo generado. Contiene el mismo controlador, configuracion y consola.

Al ejecutarlo, `preparar_prueba_gp9.py` realiza una comprobacion solicitando
**exclusivamente 0 ciclos**: adquiere sincronizacion en GP8, comprueba salida
LOW y pausa la entrega de interrupciones de CPU durante 32 ms para comprobar
el enclavamiento `SIGNAL_TIMEOUT` del watchdog PIO. No solicita potencia en esta
comprobacion. Si falta sincronizacion o la comprobacion falla, aborta con GP9
en LOW. Esto verifica inicializacion y proteccion en cero; no verifica la
forma de onda activa de GP9 ni la conduccion del SSR.

Tras superar la comprobacion crea una instancia nueva con contadores limpios,
30 ciclos solicitados y estado STOP. Para comenzar a observar GP9 se debe
enviar `START` por consola. `STOP` o `0` retiran la habilitacion y requieren un
nuevo START; GP10 sigue sin cambios. El STOP fisico permanece pendiente.

1. Usar firmware MicroPython para **Pico 2 W / RP2350** con `Pin.irq(hard=True)` y
   `StateMachine.irq(hard=True)`. El controlador exige estas capacidades; no cambia
   silenciosamente a callbacks de software.
2. Guardar en la raíz de la Pico `burst_fire.py`, `config_horno.py`,
   `consola_burst.py` y el programa elegido. No copiar `tests/` a la placa.
3. Empezar con la carga de 120 V desconectada. Ejecutar `prueba_burst_fire.py`.
4. La consola inicia en STOP con 30 ciclos solicitados. Escribir cada comando
   en una línea y pulsar Enter:

   ```text
   20
   START
   STATUS
   1
   59
   60
   STOP
   SALIR
   ```

5. `0` apaga inmediatamente y retira la habilitación. Después de `0`, STOP o
   fallo, introducir una potencia mayor que cero y ejecutar un nuevo `START`.
   Cambiar solo el número nunca rearma una parada o fallo.
6. Para lectura de temperatura/red ejecutar `main_horno.py`. También exige
   START inicial y ofrece la misma consola. No renombrar a `main.py` hasta haber
   verificado el comportamiento de banco; no se instaló ni ejecutó en una Pico.

El programa de banco `prueba_tc4424_burst.py` activa **GP10** al 75 % durante
30 segundos, como la prueba original. GP9 continúa en STOP hasta recibir START.
Sus salidas se apagan al salir. Para probar exclusivamente GP9 usar
`prueba_burst_fire.py`.

## API

```python
from burst_fire import BurstFireController

controller = BurstFireController(
    zero_cross_pin=8, output_pin=9,
    mains_frequency=60, window_cycles=60,
    state_machine=8, advance_us=500, timeout_us=25000,
)
try:
    controller.set_cycles(30)
    controller.start()  # Autorización explícita; comienza adquiriendo sincronía.
    # Aquí pueden ejecutarse mediciones, Wi-Fi y HTTP.
    print(controller.get_status())
finally:
    controller.close()
```

| Método | Comportamiento |
|---|---|
| `set_cycles(n)` | Solo `int` 0..60; rechaza `bool`, flotantes y cadenas. Si n>0 se aplica en la próxima ventana. n=0 apaga y requiere nuevo START. |
| `get_cycles()` | Solicitud, que puede diferir de la ventana en curso. |
| `get_power_percent()` | Porcentaje nominal solicitado, no potencia medida. |
| `get_frequency()` | Hz medidos con suma de periodos HIGH+LOW; `None` sin sincronía válida. |
| `get_status()` | Copia coherente de estado, salida, contadores y programa de la ventana. |
| `start()` | Autoriza, limpia órdenes antiguas y adquiere sincronía de nuevo; idempotente si ya estaba habilitado. |
| `stop()` | Baja la salida, cancela retardo pendiente, reinicia fase y retira la habilitación. Conserva el número solicitado. |
| `is_synchronized()` | Sincronía válida y reciente con controlador habilitado. |
| `close()` | STOP y desconexión de callbacks; no reutilizar la instancia después. |

## Algoritmo y estados

```mermaid
stateDiagram-v2
    [*] --> STOP: GPIO LOW
    STOP --> ADQUIRIENDO: START explícito
    ADQUIRIENDO --> SINCRONIZADO: 8 intervalos válidos consecutivos
    ADQUIRIENDO --> FALLO: timeout o señal inválida
    SINCRONIZADO --> SINCRONIZADO: avance de ciclos y ventanas
    SINCRONIZADO --> FALLO: frecuencia / intervalo / tiempo / timeout
    SINCRONIZADO --> STOP: STOP o set_cycles(0)
    ADQUIRIENDO --> STOP: STOP o set_cycles(0)
    FALLO --> ADQUIRIENDO: nuevo START explícito
```

1. GP8 usa `IRQ_RISING | IRQ_FALLING` con `hard=True`. La ISR toma `ticks_us()`;
   las diferencias usan `ticks_diff()` para tolerar el desbordamiento modular.
2. El primer flanco establece una referencia. Ocho intervalos alternos válidos
   posteriores habilitan la programación. Los pulsos menores de `glitch_us`
   se rechazan sin mover esa referencia. Intervalos no plausibles, falta de
   alternancia, frecuencia fuera de rango o cambios de periodo excesivos
   enclavan un fallo y apagan GP9.
3. Se estiman HIGH y LOW por separado con filtro entero 3/4 anterior + 1/4 nuevo.
   Se valida además cada periodo completo formado por dos intervalos
   consecutivos. Esto admite cierta asimetría del detector y no presupone
   8,333 ms exactos.
4. Se usa **siempre el flanco ascendente** como referencia de ciclo. Desde cada
   descendente se programa en PIO el nivel para el siguiente ascendente,
   después de `LOW_estimado - advance_us`. El ciclo 0 copia la solicitud a la
   ventana. Los índices 0..N-1 solicitan ON y N..59 solicitan OFF.
5. En el descendente que inicia el último semiciclo seleccionado se programa
   la bajada anticipada para el siguiente ascendente. No se retira la señal
   antes de que ese último semiciclo haya empezado. La comprobación física del
   enganche del SSR sigue siendo necesaria.
6. Cada ascendente renueva el watchdog conservando el nivel programado.
   Para 60/60 se escriben valores HIGH sucesivos: no existe un LOW entre ventanas.

Los cambios no nulos se copian exclusivamente cuando se programa el ciclo 0.
Ese punto ocurre aproximadamente `LOW_estimado` antes del ascendente que abre
la ventana, porque la decisión debe preceder a la conmutación anticipada. Una
solicitud que llegue después de ese punto entra en la ventana posterior.
Se consulta `active_cycles` para saber qué valor quedó comprometido.
El contador `cycle_index` describe el ciclo **programado siguiente**, no un
contador de corriente ya conducida ni necesariamente del ciclo físico actual.

STOP, `0` y los fallos son excepciones al equilibrio de semiciclos: interrumpen
la solicitud de forma inmediata y pueden truncar un ciclo. La prioridad es
retirar la habilitación. El SSR de CA puede continuar conduciendo hasta el
siguiente cero de corriente.

## PIO, supervisión independiente y límites de tiempo

La máquina PIO usa 13 instrucciones y funciona a 1 MHz. Cada palabra contiene
un retardo, un nivel y una reserva de watchdog. El lazo de espera consume
5 instrucciones por vuelta. La reserva descuenta el retardo ya programado,
el trabajo transcurrido de la ISR y un margen de 50 us. Por tanto, el retardo
anticipatorio no añade otros 8 ms al timeout.

Si la CPU no envía nuevas órdenes válidas, PIO baja GP9 y entra en un bucle
permanente de fallo, incluso con las interrupciones de CPU enmascaradas.
Solo después comunica el fallo mediante una IRQ. Aunque esa IRQ se retrase,
una orden obsoleta en la FIFO no puede reactivar la salida enclavada.
Un START explícito usa `StateMachine.init()` para limpiar FIFO y fase.
`stop()` deshabilita la SM y ejecuta inmediatamente la instrucción LOW, también
si había un retardo pendiente. No depende de que llegue otro cruce.

La ISR comprueba FIFO vacía antes de `put()`; una cola ocupada produce fallo,
en lugar de esperar. Solo esa ISR y START con IRQ deshabilitadas producen
órdenes. Las ISR no imprimen, no acceden a red, no calculan flotantes ni crean
listas/diccionarios. Contadores limitados a 28 bits y palabras inferiores a
2^30 evitan enteros grandes en ISR. Las estadísticas se calculan fuera de ellas.
Los contadores acumulados envuelven módulo 268435456; no son registros permanentes.

**Límite de la solución:** PIO determina el retardo y el apagado autónomo,
pero el conteo y la predicción de cruces todavía usan IRQ hardware de MicroPython.
La marca temporal es de entrada a la ISR, no una captura hardware del flanco.
El tiempo de entrega de Python a la FIFO y la latencia de entrada no tienen
una cota física verificada. El lazo PIO añade hasta aproximadamente 5 us de
fase; una latencia constante de IRQ no se descubre validando solo periodos.
`max_irq_work_us` detecta trabajo tardío dentro de la ISR, no mide la latencia
previa a su entrada. `max_jitter_us` tampoco garantiza por sí solo una fase exacta.

Durante tareas normales de Wi-Fi, temperatura o HTTP, las IRQ hardware y PIO
no requieren que el bucle principal llame un servicio de potencia. Debe medirse
la fase bajo carga real, GC y reconexiones. Si no cumple el margen experimental,
será necesario trasladar también la captura/conteo de cruces a PIO o a código
nativo; no se promete continuidad de potencia bajo cualquier bloqueo de CPU.
Ante interrupciones ausentes suficientemente largas, la salida se apaga por
watchdog. No se usa un `Timer` de software como protección principal.

No cambiar `machine.freq()` mientras el controlador esté activo; cambiaría la
escala temporal PIO. No controlar GP9 simultáneamente con PWM, otro periférico,
otro objeto `Pin` que cambie su función, ni desde el segundo núcleo.
Reservar la SM y sus recursos PIO para este controlador. En la configuración
para Pico 2 W se usa **SM8 = PIO2/SM0**, separada de los bloques originales de
PIO. Verificar disponibilidad en el firmware; no reutilizar una SM de otro módulo.
`close()` la deja inactiva pero no libera programas/claims globales del runtime.

## Parámetros configurables

La configuración habitual está en `config_horno.py`. Los demás parámetros se
pasan al constructor antes de START; no se ajustan desde una ISR.

| Parámetro | Inicial | Uso y validación |
|---|---:|---|
| `zero_cross_pin` | 8 | Entrada Zout; distinta de salida y STOP. |
| `output_pin` | 9 | Salida exclusiva a las resistencias. |
| `stop_pin` | `None` | Sin botón asignado. Para habilitarlo después, GPIO independiente. |
| `stop_active_level` | 0 | STOP opcional con pull-up y flanco descendente; 1 usa pull-down y ascendente. Soltarlo no rearma. |
| `mains_frequency` | 60 | Frecuencia nominal, solo inicializa la estimación. |
| `window_cycles` | 60 | Esta implementación exige 60 para mantener la interfaz 0..60. |
| `advance_us` | 500 | Anticipación común de ON y OFF. Valor de arranque, no calibrado. Admite 0; debe dejar margen dentro del semiciclo mínimo. |
| `timeout_us` | 25000 | Timeout hardware aproximado desde el último cruce procesado; debe superar dos semiciclos máximos aceptados y ser <=35000. |
| `min_frequency` / `max_frequency` | 55 / 65 | Límites enteros de frecuencia; el nominal debe estar entre ambos. |
| `sync_edges` | 8 | Número de intervalos válidos consecutivos, además del primer flanco de referencia; rango 4..120. |
| `glitch_us` | 1000 | Flancos demasiado próximos se cuentan como rechazados y no refrescan watchdog. |
| `interval_tolerance_us` | 1500 | Tolerancia de asimetría sobre el semiciclo derivado de los límites de frecuencia, 0..2500. |
| `max_jitter_us` | 800 | Cambio máximo de cada semiciclo respecto de su estimación; 1..2000. |
| `max_irq_work_us` | 500 | Presupuesto desde timestamp de entrada hasta programación; 20..1000. |
| `pio_latency_us` | 10 | Compensación inicial de entrega/ejecución de orden, 0..500; medir y ajustar. |
| `state_machine` | 0 en clase, **8 en proyecto** | SM exclusiva; IDs 0..11 en RP2350. |
| `CICLOS_RESISTENCIAS` | 30 | Solicitud inicial en los programas. No autoriza encendido por sí sola. |

Con los valores iniciales, cada intervalo debe estar aproximadamente entre
6192 y 10591 us, cada periodo completo entre 15384 y 18182 us. La validación de
periodo completo continúa imponiendo el rango de frecuencia aunque se tolere
asimetría por semiciclo. Los límites están redondeados a microsegundos enteros.

## Diagrama temporal

Ejemplo N=1, referencia ascendente. La forma de onda de carga es el resultado
**esperado**, que requiere verificación. `a` es la anticipación calibrada.

```text
tiempo ->       R0              F0              R1              F1
                |               |               |               |
Zout      ______|---------------|_______________|---------------|____
ciclo CA        | + semiciclo   | - semiciclo   | siguiente ciclo
                |<--------- ciclo 0 ---------->|
orden GP9    ___/-----------------------------\______________________
               ^                              ^
             R0-a                           R1-a
carga*          |~~~~~~~~~~~~~~~|~~~~~~~~~~~~~~~|______________________

F anterior a R0: programa ON retardado hacia R0-a.
F0:             programa OFF retardado hacia R1-a.
R1:             misma polaridad de referencia que R0.
* Corriente/tension de carga: ideal conceptual, no medicion real.
```

```text
Ventana de 60 ciclos, N=20:
indices       0  1  2 ... 19 | 20 21 ... 59 | 0  1 ...
programa      ON ----------- | OFF -------- | ON ------

N=60:
programa      ON -------------------------- | ON ------
GP9           HIGH continuo, sin pulso LOW en la frontera
```

## Diagnóstico

La consola informa flancos recibidos en el intervalo de diagnóstico y tasa por
segundo; 120/s nominales **incluyen** posibles rechazados. También muestra
frecuencia, solicitado, activo/inactivo comprometido, potencia nominal,
periodo medio, sincronía, habilitación y nivel de GPIO, rechazos, pérdidas y
errores de tiempo. `ENABLED` significa autorización del controlador; GP9 puede
estar LOW durante ciclos OFF o mientras adquiere sincronía.

`get_status()['conducted_cycles']` siempre es `None`. `cycles_programmed`
cuenta decisiones ON enviadas a PIO, incluso si luego se cancelan por STOP o
fallo antes del cruce. No demuestra que haya ocurrido conducción ni que se haya
completado un ciclo físico. La potencia real puede variar con tensión, carga
y funcionamiento del SSR. Al detenerse se reinician fase, programa de ventana
y adquisición; los contadores acumulados de diagnóstico se conservan.

## Verificación con osciloscopio

### Primero: señales aisladas, sin carga de red

1. Confirmar Zout entre niveles compatibles con GP8, unos 60 Hz y ambos flancos
   próximos a los ceros. Medir el desfase de cada polaridad respecto de la
   señal aislada de referencia. Verificar que la señal no tenga rebotes.
2. Conectar canales a GP8 y GP9 en el lado de baja tensión. Confirmar LOW al
   arrancar, antes de START, durante adquisición y después de STOP.
3. Inyectar una onda cuadrada de prueba de 60 Hz compatible con 3.3 V o usar
   el detector aislado. Para cada valor de la tabla inferior, observar al menos
   tres ventanas completas. Verificar que ON y OFF estén referidos a la misma
   polaridad y que las ventanas cuenten 120 semiciclos.
4. Medir que las transiciones GP9 precedan al ascendente previsto. Ajustar
   `advance_us` y, si corresponde, `pio_latency_us`; repetir con el programa de
   temperatura, Wi-Fi, HTTP, reconexiones y GC. Registrar dispersión máxima y
   el desfase del detector. 500 us no es una especificación del SSR.
5. Cortar Zout desde nivel HIGH y LOW de GP9, también con una activación pendiente.
   Confirmar LOW por timeout de aproximadamente 25 ms y que el retorno de la
   señal no rearme. Comprobar START explícito y nueva adquisición.
6. Introducir glitches, perder un flanco, cambiar frecuencia fuera de 55..65 Hz,
   ejecutar STOP durante ON y durante el retardo. Confirmar cancelación, fallo
   correspondiente y ausencia de reactivaciones espontáneas.

### Después: conmutación del SSR real

1. Identificar el modelo instalado y confirmar por su ficha que es **Zero
   Crossing** con entrada DC. El proyecto incluye documentación de un HGN-210D
   y menciona un CEIV de 10 A; no se dedujo que ambos sean el mismo dispositivo.
   No se ha confirmado el mecanismo de conmutación del SSR instalado.
2. Medir GP9 y la entrada real del SSR después del TC4424. Comprobar polaridad,
   tensión, retardos de activación/desactivación y que la entrada DC cumple su ficha.
3. Para medir carga de red usar sonda diferencial y/o sensor de corriente
   apropiadamente aislado y clasificado. **No conectar la masa de una sonda
   convencional a fase o a la salida conmutada.** El transformador aislado del
   detector no aísla automáticamente la carga ni un osciloscopio conectado a ella.
4. Ajustar anticipación observando **corriente de carga**, con especial atención
   a 1 y 59 ciclos. El último semiciclo negativo debe estar enganchado antes de
   retirar la entrada; el siguiente positivo no debe aparecer. Contar positivos
   y negativos, no solo el nivel GP9. Si el SSR no conserva conducción al
   retirar su entrada durante un semiciclo, revisar compatibilidad/estrategia.
5. Si no existe un margen común ON/OFF que tolere los retardos y la dispersión
   observados, no considerar validado el control con ese SSR. Requiere revisar
   driver/detector y, si hace falta, programación con tiempos ON/OFF separados
   o captura/conteo enteramente hardware.

| Solicitud | Ciclos ON esperados | Ciclos OFF esperados | Potencia nominal |
|---:|---:|---:|---:|
| 0 | 0 | 60 | 0 % |
| 1 | 1 | 59 | 1.667 % |
| 10 | 10 | 50 | 16.667 % |
| 15 | 15 | 45 | 25 % |
| 20 | 20 | 40 | 33.333 % |
| 30 | 30 | 30 | 50 % |
| 45 | 45 | 15 | 75 % |
| 59 | 59 | 1 | 98.333 % |
| 60 | 60 | 0 | 100 % |

Repetir cambios 20→45, 60→59 y 59→60 dentro de una ventana. Verificar que se
aplican al siguiente ciclo 0 comprometido; para 60→60 no debe haber bajadas.
El STOP físico sigue pendiente: no existe una GPIO asignada para él en este
montaje y las pruebas automatizadas de su soporte opcional no sustituyen su conexión.
Un STOP serial puede esperar mientras una llamada HTTP está bloqueada;
no constituye una parada física independiente.

## Fuentes técnicas consultadas

Se consultaron la documentación y el código oficial de MicroPython para
seleccionar PIO, verificar restricciones de ISR y comprobar que una SM puede
reconfigurarse limpiando FIFO. La documentación `latest` puede diferir del
firmware instalado, que todavía debe validarse en la placa.

- [StateMachine y FIFO/IRQ](https://docs.micropython.org/en/latest/library/rp2.StateMachine.html)
- [Instrucciones y ensamblador PIO](https://docs.micropython.org/en/latest/library/rp2.html)
- [Restricciones de las ISR](https://docs.micropython.org/en/latest/reference/isr_rules.html)
- [Referencia RP2: temporizadores y callbacks](https://docs.micropython.org/en/latest/rp2/quickref.html)
- [Implementación oficial RP2 PIO, incluidos IDs RP2350](https://github.com/micropython/micropython/blob/master/ports/rp2/rp2_pio.c)
