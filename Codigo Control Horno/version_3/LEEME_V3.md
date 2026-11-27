# Version 3: selector de control

Subir solamente **main.py de esta carpeta** a la raiz de la Pico, reemplazando
el main.py anterior. Incluye todos los modulos y la pagina. Inicia al alimentar
la placa, con 0 ciclos, STOP y Tiempo Constante seleccionado. No se instalo
automaticamente esta version en la placa.

El selector del servidor tiene dos opciones:

- **Tiempo Constante:** N ciclos completos consecutivos al comienzo de cada
  ventana, seguidos de 60-N ciclos apagados. Con 5: indices 0,1,2,3,4 activos.
- **Tiempo Variable:** Bresenham distribuye N ciclos completos en la ventana
  de 60. Con 5: indices 0,12,24,36,48 activos.

Una ventana dura nominalmente 1 s a 60 Hz y se cuenta con los cruces reales.
El cambio de modo y los cambios no nulos de ciclos se comprometen juntos al
inicio de la siguiente ventana. La pagina informa cuando el modo seleccionado
todavia esta pendiente y mantiene la barra del programa activo en curso.
Cambiar de modo no arranca una salida detenida. STOP o 0 apagan inmediatamente
y requieren un nuevo Iniciar. Para 60/60 se mantiene HIGH continuo en ambos
modos; cambiar de modo con 60 ciclos tampoco inserta una bajada.

Se conservan la conversion electrica de PT100, SensorWatts, GPIO, protecciones y
la anticipacion de conmutacion. GP10 no se modifica. Los tiempos ON/OFF de la
pagina son totales nominales por ventana, especialmente en Tiempo Variable.

API adicional: POST /api/mode con mode="constant" o "variable", session y
revision actuales. Las solicitudes antiguas quedan invalidadas por STOP.

Verificacion: 61 pruebas de software aprobadas. Las pruebas nuevas verifican
los 61 valores de ciclos en ambos modos con dos ventanas simuladas por caso,
los cambios en ambas direcciones, la aplicacion conjunta con la potencia y
la prioridad de STOP. JavaScript comprobado con node --check.

Tambien se probo el selector desde el navegador contra un controlador
simulado: cinco barras juntas en Tiempo Constante y cinco barras distribuidas
en Tiempo Variable, con aviso de cambio pendiente y parada funcional.
La version requiere validacion fisica en la Pico y con osciloscopio; no se
afirma conduccion verificada del SSR.

Para regenerar tras editar las fuentes de esta carpeta, ejecutar en el equipo
python version_3/generar_horno_web.py. El generador raiz generar_v3.py reconstruye
el autonomo a partir de las fuentes actuales de esta carpeta, sin reemplazarlas.

## Actualizacion de muestreo PT100

Se toma una sola lectura ADC en GP27 cada 100 ms (10 actualizaciones nominales
por segundo), sin el promedio anterior de 16 lecturas. Se calcula temperatura
con la misma conversion de voltaje, ganancia 14.44, corriente 0.95 mA,
R0=100 y coeficiente 0.00385.

Se eliminaron offset_raw, CAL_BAJA, CAL_ALTA y la funcion de ajuste que los
usaba. El filtro exponencial usa alfa 0.8: Tf = 0.8*T + 0.2*Tf_anterior.
La primera lectura valida inicializa el filtro; una entrada ADC en limite
invalida la lectura y reinicia el filtro.

El refresco del navegador es cada 1000 ms; SensorWatts sigue con su
propio periodo de 1 s. Las tres pruebas adicionales verifican una conversion
ADC por actualizacion, periodo de 100 ms, formula, filtro y recuperacion.
Se regeneraron main.py y horno_web_autonomo.py de esta carpeta; esta
actualizacion todavia no se cargo en la Pico.

## Registro y descarga de mediciones

Iniciar reemplaza el registro anterior de IndexedDB; Detener deja de guardar y
 descarga automaticamente el CSV. Descargar CSV permite repetir la descarga.
Mantener la pagina abierta para registrar. Los datos guardados pertenecen al
navegador y origen de la pagina; recargar no los borra.

La Pico consulta SensorWatts aproximadamente cada segundo y compara el campo
Tiempo (por ejemplo "Tiempo":"306") con el ultimo recibido. Cualquier cambio,
mayor o menor, crea un nuevo measurement_id y captura la ultima temperatura
PT100 disponible, filtrada y sin filtrar. Volver a cero tras reiniciar SensorWatts
tambien genera una medicion. Los cambios de V, A o W con el mismo Tiempo no
crean mediciones ni reemplazan la muestra publicada. Si falta Tiempo o es
invalido, la lectura se rechaza. El CSV incluye sensorwatts_tiempo_s ademas del
tiempo transcurrido del registro. PT100 sigue muestreando cada 100 ms con alfa
0.8. La temperatura sin filtrar es referencia.

La antiguedad de la temperatura corresponde a la muestra PT100 publicada,
cuya marca de tiempo se guarda junto con sus valores al cambiar Tiempo.
Las lecturas posteriores del PT100 no rejuvenecen esa muestra. Al superar
3500 ms se marca como invalida y se informa al navegador, aunque Tiempo
no cambie. Se eliminaron las impresiones periodicas del PT100 y la tarea
de diagnosticos en consola.

El navegador consulta cada segundo con un token: la Pico responde sin cuerpo
(HTTP 204) si no hay novedades. Las ordenes, cambios de control, fallos y validez
de SensorWatts pueden actualizar el estado aunque no cambien las medidas.
El registro guarda solo identificadores de medicion nuevos mientras esta activo;
no agrega filas por refrescos repetidos, ordenes, desconexiones o cambios de
PT100 por si solos. La primera fila corresponde al siguiente cambio recibido
tras Iniciar. El CSV incluye ambas temperaturas, V, A, W, ciclos, modo, fecha y
tiempo transcurrido. Las temperaturas invalidas quedan vacias.

La Pico conserva la ultima medicion, no un historial: si el navegador se cierra,
se suspende o tarda y ocurren varios cambios entre consultas, registra solo la
ultima disponible, sin inventar muestras intermedias. Una parada detectada del
controlador conserva los datos para descarga manual. Si el navegador bloquea
la descarga automatica, usar Descargar CSV.

Esta actualizacion no se ha cargado en la Pico.

## Comparacion de temperatura lineal y CVD

Se conserva leer_temperatura y su conversion lineal con ALPHA_PT=0.00385.
Sobre la misma resistencia y la misma lectura ADC se calcula tambien CVD:
A_PT=3.9083e-3, B_PT=-5.775e-7, x=R/R0-1,
T_cvd=2*x/(A_PT+sqrt(A_PT*A_PT+4*B_PT*x)).
Cada calculo mantiene su propio filtro exponencial con alfa 0.8.

La rama CVD se aplica desde 0 C (R >= R0); fuera de su dominio se publica
como no disponible y se reinicia solo su filtro. El calculo lineal sigue
disponible. Una lectura ADC en limite reinicia ambos filtros.

El panel muestra Actual y CVD, filtradas y sin filtrar, y la diferencia
filtrada CVD menos Actual. Ambos resultados y su marca de tiempo se guardan
juntos al cambiar Tiempo de SensorWatts y caducan juntos a los 3500 ms.
La API agrega cvd_valid, cvd_temperature_c y cvd_filtered_c dentro de
temperature. El CSV conserva las columnas anteriores y agrega al final
temperatura_cvd_C (filtrada) y temperatura_cvd_sin_filtrar_C; si CVD no esta
disponible, esas celdas quedan vacias.

## Valor ADC raw

El panel muestra ADC raw (GP27), entero de 0 a 65535 correspondiente a la
misma muestra publicada de las temperaturas. Tambien muestra los extremos
0 y 65535 para diagnosticar saturacion aunque la temperatura sea invalida;
al caducar la muestra o perder conexion se muestra --.
La API incluye temperature.raw. La consola de Thonny imprime
PT100 raw = <valor> en cada lectura del PT100, cada 100 ms nominales.
