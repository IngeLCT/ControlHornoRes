import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import registrar_temperaturas as registro


class PruebasRegistro(unittest.TestCase):
    def leer(self, temperatura):
        respuesta = io.BytesIO(json.dumps({"temperature": temperatura}).encode())
        with patch.object(registro, "build_opener") as opener:
            opener.return_value.open.return_value = respuesta
            return registro.leer_pico("http://pico")

    def test_cvd_tiene_prioridad(self):
        self.assertEqual(self.leer({"valid": True, "cvd_valid": True,
                                   "cvd_filtered_c": 27.5, "filtered_c": 80}), 27.5)

    def test_firmware_original(self):
        self.assertEqual(self.leer({"valid": True, "filtered_c": 24}), 24)

    def test_no_reutiliza_datos_invalidos(self):
        for datos in ({"valid": False, "filtered_c": 24},
                      {"valid": True, "filtered_c": 24, "age_ms": 4000},
                      {"valid": True, "cvd_valid": False, "cvd_filtered_c": 24},
                      {"valid": True, "filtered_c": float("nan")}):
            with self.subTest(datos=datos), self.assertRaises(ValueError):
                self.leer(datos)

    def test_ctrl_c_cierra_csv_y_conserva_fila(self):
        with tempfile.TemporaryDirectory() as carpeta:
            with patch.object(registro, "__file__", str(Path(carpeta) / "registro.py")), \
                 patch.object(registro, "LecturaBLE") as ble, \
                 patch.object(registro, "leer_pico", side_effect=[26.5, KeyboardInterrupt]), \
                 patch("builtins.print"):
                ble.return_value.obtener.return_value = (27.5, "")
                ble.return_value.is_alive.return_value = False
                archivo = registro.registrar("http://pico", "GDX-TC", 1)
            with archivo.open(encoding="utf-8-sig", newline="") as entrada:
                filas = list(csv.DictReader(entrada))
            self.assertEqual(len(filas), 1)
            self.assertEqual(filas[0]["gdx_tc_c"], "27.5000")
            self.assertEqual(filas[0]["pico_filtrada_c"], "26.5000")


if __name__ == "__main__":
    unittest.main()
