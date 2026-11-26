# Version 2: ciclos distribuidos con Bresenham

Subir solamente **main.py de esta carpeta** a la raiz de la Pico. Incluye la
Web, PT100, SensorWatts y controlador. El programa arranca automaticamente al
alimentar la Pico, con **0 ciclos solicitados y STOP**. Seleccionar una potencia
y pulsar Iniciar en la pagina para habilitar GP9. GP10 no se modifica.

La version anterior del proyecto permanece conservada fuera de esta carpeta.
Esta version nueva se preparo y verifico en software; no se instalo en la placa.

## Distribucion

Cada ventana sigue teniendo 60 ciclos completos: aproximadamente 1 s a 60 Hz.
Su duracion sigue los cruces reales, no un retardo fijo de un segundo. Si la
frecuencia cambia, la duracion de la ventana cambia proporcionalmente.

Un acumulador entero decide cada ciclo ON/OFF en el descendente previo al
ascendente de referencia. En el inicio de ventana se copia la solicitud y se
inicializa el acumulador a 60-N (o cero para N=0). Cada ciclo suma N; si alcanza
60 se programa ON y se resta 60; en otro caso se programa OFF. Para N>0 el
primer ciclo de ventana es ON. El acumulador solo usa enteros pequenos en ISR.

Ejemplos (1=ON, 0=OFF):

| Solicitud | Programa de la ventana |
|---:|---|
| 0 | Todos OFF. |
| 1 | Un ON y 59 OFF. |
| 15 | `1000` repetido 15 veces. |
| 20 | `100` repetido 20 veces. |
| 30 | `10` repetido 30 veces. |
| 45 | 45 ON repartidos entre los 15 OFF. |
| 59 | 59 ON y un OFF. |
| 60 | HIGH continuo, sin pulso LOW entre ventanas. |

En cada ventana hay exactamente N ciclos ON. Las separaciones entre ciclos
ON, incluida la union entre ventanas de igual solicitud, difieren a lo sumo
en un ciclo. Cada decision sigue comprendiendo dos semiciclos consecutivos
de polaridad opuesta; no se distribuyen semiciclos aislados.

Los cambios no nulos siguen aplicandose en la proxima ventana comprometida.
STOP y 0 retiran la salida inmediatamente y requieren un nuevo Iniciar; las
paradas y fallos pueden interrumpir un ciclo por prioridad de apagado.

## Web y sensores

La barra representa el patron distribuido real programado, usando
`cycle_pattern` del controlador. Los tiempos ON/OFF mostrados son **totales
nominales acumulados por ventana**, no duraciones de un solo bloque continuo.
Con 20 ciclos siguen sumando 333.33 ms ON y 666.67 ms OFF, repartidos.

Se conservaron los archivos de temperatura, su calibracion y filtro, el cliente
SensorWatts, las protecciones y el servidor. El calculo de temperatura no se
modifico. La frecuencia de conmutacion de GP9 aumenta respecto del modo de
rafaga consecutiva; se requiere verificar el SSR y los semiciclos conducidos
con osciloscopio, especialmente para 1, 20, 30, 59 y 60 ciclos. La anticipacion
inicial de 500 us continua siendo un parametro que requiere validacion fisica.

## Resultados

Suite del proyecto: **54 pruebas aprobadas**. Las cinco pruebas nuevas usan
el controlador V2 y el simulador PIO para verificar los 61 valores de solicitud
durante dos ventanas, uniformidad circular, cambio diferido, STOP/0, cancelacion
de activacion pendiente, 60 continuo y apagado por watchdog con IRQ enmascaradas.
No se afirma validacion fisica de la V2.

Para regenerar despues de editar las fuentes de esta carpeta, ejecutar desde
la computadora `python version_2/generar_horno_web.py`. Este generador actualiza
su `main.py` y `horno_web_autonomo.py`. El generador raiz `generar_v2.py` vuelve
a construir la V2 desde las fuentes V1 y reemplaza las copias de esta carpeta.
