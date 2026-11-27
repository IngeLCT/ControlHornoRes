# Registro de temperaturas

Ejecuta `iniciar_registro.bat` desde esta carpeta. Empieza automaticamente,
imprime ambas temperaturas en Celsius y guarda una fila por segundo en
`temperaturas_FECHA_HORA.csv`, junto al archivo Python. Para detener: **Ctrl+C**.
Cada ejecucion crea un CSV nuevo y escribe inmediatamente cada fila.

El GDX-TC se conecta por BLE, canal 1 (termopar). Enciende el Bluetooth de
Windows y el sensor; cierra Graphical Analysis si tiene conectado el sensor.
La Pico se consulta por Wi-Fi en `http://192.168.1.81/api/status`, usando
`temperature.cvd_filtered_c` (o `filtered_c` para el firmware original).
La computadora debe estar en la misma red que la Pico.

Si cambia la IP, edita `PICO_URL` al principio de `registrar_temperaturas.py`,
o ejecuta `iniciar_registro.bat --pico http://NUEVA_IP`.
Si hay varios GDX-TC, usa `--gdx "NOMBRE COMPLETO"`.

Un fallo de conexion deja la celda vacia y su causa en `error_gdx` o
`error_pico`. BLE intenta reconectarse automaticamente; la Pico se vuelve
a consultar cada segundo. Las lecturas proceden de relojes independientes:
se registra la lectura BLE mas reciente (maximo 2.5 s) y una consulta de la
Pico por fila; no hay sincronizacion de hardware entre ambos sensores.
El intervalo es de 1 s nominal, sujeto a la planificacion de Windows.

Para instalar en otra computadora con Python 3.10 o posterior:

```powershell
python -m venv .venv_registro
.\.venv_registro\Scripts\python.exe -m pip install -r requirements_registro.txt
.\iniciar_registro.bat
```

Tambien puedes ejecutar `python registrar_temperaturas.py` si instalaste
`godirect` en ese Python. `--duracion 10` limita una prueba a diez segundos.

Biblioteca oficial: https://github.com/VernierST/godirect-py
