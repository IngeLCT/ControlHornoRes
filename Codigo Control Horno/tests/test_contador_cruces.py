import importlib
import sys
import time
import unittest
from fake_rp2 import install, TICKS_PERIOD


class CounterTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.pins, _ = install()
        time.ticks_add = lambda ticks, delta: (ticks + delta) % TICKS_PERIOD
        sys.modules.pop("prueba_contador_cruces", None)
        self.module = importlib.import_module("prueba_contador_cruces")
        self.counter = self.module.ContadorCruces(8)

    def edge(self, when, level):
        self.clock.advance(when - self.clock.now)
        self.pins[8].edge(level)

    def test_exact_one_second_windows(self):
        # Primer flanco 100 us, 120 interrupciones por ventana de 1 s.
        for i in range(240):
            self.edge(100 + i * 1000000 // 120, 1 if i % 2 == 0 else 0)
        self.clock.advance(2000000 - self.clock.now)
        for second in (1, 2):
            r = self.counter.read()
            self.assertEqual(r[self.module.RAW], 120)
            self.assertEqual(r[self.module.RISE], 60)
            self.assertEqual(r[self.module.FALL], 60)
            self.assertEqual(r[self.module.SECOND], second)
        self.assertIsNone(self.counter.read())

    def test_edge_on_boundary_belongs_to_next_second(self):
        self.edge(999999, 1)
        self.edge(1000000, 0)
        first = self.counter.read()
        self.assertEqual(first[self.module.RAW], 1)
        self.clock.advance(1000000)
        second = self.counter.read()
        self.assertEqual(second[self.module.RAW], 1)

    def test_no_signal_reports_zero_each_second(self):
        self.clock.advance(3000000)
        for _ in range(3):
            self.assertEqual(self.counter.read()[self.module.RAW], 0)

    def test_glitches_are_counted_and_flagged(self):
        self.edge(100, 1)
        self.edge(200, 0)
        self.edge(300, 1)
        self.clock.advance(1000000 - self.clock.now)
        r = self.counter.read()
        self.assertEqual(r[self.module.RAW], 3)
        self.assertEqual(r[self.module.SHORT], 2)

    def test_modular_clock_wrap(self):
        self.clock.now = TICKS_PERIOD - 500000
        self.counter.close()
        self.counter = self.module.ContadorCruces(8)
        begin = self.clock.now
        for i in range(120):
            self.edge(begin + 100 + i * 1000000 // 120, 1 if i % 2 == 0 else 0)
        self.clock.advance(begin + 1000000 - self.clock.now)
        self.assertEqual(self.counter.read()[self.module.RAW], 120)

    def test_slow_console_reports_lost_windows(self):
        self.clock.advance(10000000)
        r = self.counter.read()
        self.assertEqual(r[self.module.SECOND], 4)
        self.assertEqual(self.counter.lost_reports, 3)

    def test_close_disconnects_irq(self):
        self.counter.close()
        self.assertIsNone(self.pins[8].handler)


if __name__ == "__main__":
    unittest.main()
