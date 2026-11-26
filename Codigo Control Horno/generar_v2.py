"""Construye version_2 sin modificar los archivos de la version original."""
from pathlib import Path
import ast

ROOT_V2 = Path(__file__).resolve().parent


def generate_v2():
    target = ROOT_V2 / "version_2"
    (target / "web").mkdir(parents=True, exist_ok=True)
    names = ("burst_fire.py", "config_horno.py", "config_web.py", "pt100.py",
             "http_pico.py", "sensorwatts.py", "web_horno.py", "main_horno_web.py",
             "generar_horno_web.py")
    for name in names:
        text = (ROOT_V2 / name).read_text(encoding="utf-8-sig")
        if name == "burst_fire.py":
            text = text.replace('class BurstFireController:', '''def bresenham_pattern(n, window=60):
    """Programa nominal, calculado fuera de la ISR. Primer ciclo ON si n>0."""
    if type(n) is not int or type(window) is not int or window <= 0 or not 0 <= n <= window:
        raise ValueError("Cantidad de ciclos invalida")
    error = window - n if n else 0
    result = []
    for _ in range(window):
        error += n
        if error >= window:
            error -= window
            result.append(1)
        else:
            result.append(0)
    return result


class BurstFireController:''')
            text = text.replace('self._position = -1', 'self._position = -1\n        self._bresenham_error = 0')
            text = text.replace('self._active = self._requested\n', 'self._active = self._requested\n                self._bresenham_error = self._window - self._active if self._active else 0\n')
            text = text.replace('self._target = 1 if position < self._active else 0', '''# Bresenham entero: una decision por ciclo completo.
            self._bresenham_error += self._active
            if self._bresenham_error >= self._window:
                self._bresenham_error -= self._window
                self._target = 1
            else:
                self._target = 0''')
            text = text.replace('"conducted_cycles": None,', '"algorithm": "bresenham",\n            "cycle_pattern": bresenham_pattern(values[4] if values[0] else 0),\n            "conducted_cycles": None,')
        if name == "config_horno.py":
            text = text.replace('CICLOS_RESISTENCIAS = 30', 'CICLOS_RESISTENCIAS = 0')
        (target / name).write_text(text, encoding="utf-8", newline="\n")
    html = (ROOT_V2 / "web" / "index.html").read_text(encoding="utf-8")
    html = html.replace('Control del horno', 'Control del horno · V2')
    html = html.replace('Potencia por ciclos completos', 'Ciclos distribuidos · Bresenham')
    html = html.replace('i<n)', 'Boolean(c.cycle_pattern[i]))')
    html = html.replace('Tiempo ON nominal', 'Tiempo ON total nominal').replace('Tiempo OFF nominal', 'Tiempo OFF total nominal')
    html = html.replace('La barra muestra el programa de control.', 'La barra muestra los ciclos distribuidos por Bresenham.')
    html = html.replace('30 / 60', '0 / 60').replace('50.00 %', '0.00 %')
    html = html.replace('value="30"', 'value="0"').replace('30 ciclos de 60', '0 ciclos de 60')
    html = html.replace('desired=30', 'desired=0').replace('requested(30);poll()', 'requested(0);poll()')
    (target / "web" / "index.html").write_text(html, encoding="utf-8", newline="\n")
    # Ejecutar el generador en su propia carpeta conserva la version original.
    import subprocess, sys
    subprocess.run([sys.executable, str(target / "generar_horno_web.py")], check=True)
    for p in target.glob('*.py'):
        ast.parse(p.read_text(encoding='utf-8'))
    print('Version 2 preparada:', target)


if __name__ == '__main__':
    generate_v2()
