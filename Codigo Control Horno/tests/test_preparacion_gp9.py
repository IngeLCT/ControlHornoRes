"""La preparacion debe comprobar PIO sin solicitar nunca HIGH en GP9."""
import importlib
import sys
import time
import unittest
from fake_rp2 import install


class PreparacionTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.pins, _ = install()
        self.next_edge = 8333
        self.level = 0
        self.signal = True
        time.ticks_ms = lambda: self.clock.now // 1000
        time.sleep_us = self.wait
        time.sleep_ms = lambda ms: self.wait(ms * 1000)
        sys.modules.pop("preparar_prueba_gp9", None)
        self.entry = importlib.import_module("preparar_prueba_gp9")
        self.controller = self.entry.crear_controlador()

    def wait(self, duration):
        end = self.clock.now + duration
        while self.signal and self.next_edge <= end:
            self.clock.advance(self.next_edge - self.clock.now)
            self.level = 1 - self.level
            self.pins[8].edge(self.level)
            self.next_edge += 8333
        self.clock.advance(end - self.clock.now)

    def tearDown(self):
        self.controller.close()

    def test_selfcheck_runs_watchdog_without_any_high_output(self):
        self.entry.comprobar_en_cero(self.controller)
        self.assertEqual(self.pins[9].history, [])
        self.assertEqual(self.pins[9].value(), 0)
        self.assertFalse(self.controller.get_status()["enabled"])
        self.assertEqual(self.controller.get_cycles(), 0)

    def test_selfcheck_refuses_to_prepare_without_zero_cross_signal(self):
        self.signal = False
        with self.assertRaises(RuntimeError):
            self.entry.comprobar_en_cero(self.controller)
        self.assertEqual(self.pins[9].history, [])
        self.assertEqual(self.pins[9].value(), 0)
        self.assertFalse(self.controller.get_status()["enabled"])


if __name__ == "__main__":
    unittest.main()
