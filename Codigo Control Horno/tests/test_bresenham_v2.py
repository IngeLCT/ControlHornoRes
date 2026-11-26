import importlib.util
from pathlib import Path
import unittest
from fake_rp2 import install


class BresenhamTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.pins, _ = install()
        path = Path(__file__).resolve().parents[1] / 'version_2' / 'burst_fire.py'
        spec = importlib.util.spec_from_file_location('burst_v2_test', path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.c = self.module.BurstFireController(8, 9)
        self.level = 0

    def edge(self):
        self.clock.advance(8333)
        self.level ^= 1
        self.pins[8].edge(self.level)

    def samples(self, count):
        result = []
        while len(result) < count:
            self.edge()
            if self.level and self.c._position >= 0 and self.c.is_synchronized():
                result.append(self.pins[9].value())
        return result

    def test_all_61_requests_match_real_pio_output_in_two_windows(self):
        for n in range(61):
            with self.subTest(n=n):
                self.setUp()
                self.c.set_cycles(n)
                self.c.start()
                pattern = self.module.bresenham_pattern(n)
                self.assertEqual(self.samples(120), pattern * 2)
                self.assertEqual(sum(pattern), n)
                self.assertEqual(self.c.get_status()['cycle_pattern'], pattern)

    def test_spacing_is_uniform_including_window_boundary(self):
        for n in range(1, 61):
            pattern = self.module.bresenham_pattern(n)
            positions = [i for i, value in enumerate(pattern) if value]
            gaps = [positions[i + 1] - positions[i] for i in range(len(positions) - 1)]
            gaps.append(60 + positions[0] - positions[-1])
            self.assertLessEqual(max(gaps) - min(gaps), 1)
        self.assertEqual(self.module.bresenham_pattern(20), [1, 0, 0] * 20)
        self.assertEqual(self.module.bresenham_pattern(30), [1, 0] * 30)

    def test_change_waits_for_next_window(self):
        self.c.set_cycles(20)
        self.c.start()
        first = self.samples(10)
        self.c.set_cycles(45)
        rest = self.samples(50)
        self.assertEqual(first + rest, self.module.bresenham_pattern(20))
        self.assertEqual(self.samples(60), self.module.bresenham_pattern(45))

    def test_zero_and_stop_cancel_pending_output_and_require_start(self):
        self.c.set_cycles(30)
        self.c.start()
        while self.c._position < 0:
            self.edge()
        self.c.stop()
        self.clock.advance(10000)
        self.assertEqual(self.pins[9].value(), 0)
        self.c.start()
        self.samples(1)
        self.c.set_cycles(0)
        self.c.set_cycles(60)
        for _ in range(130):
            self.edge()
        self.assertFalse(self.c.get_status()['enabled'])
        self.assertEqual(self.pins[9].value(), 0)

    def test_60_is_continuous_and_watchdog_still_latches(self):
        self.c.set_cycles(60)
        self.c.start()
        self.assertEqual(self.samples(181), [1] * 181)
        self.assertEqual([v for _, v in self.pins[9].history], [1])
        prior = self.clock.disable_irq()
        self.clock.advance(25000)
        self.assertEqual(self.pins[9].value(), 0)
        self.clock.enable_irq(prior)
        self.assertEqual(self.c.get_status()['fault'], 'SIGNAL_TIMEOUT')


if __name__ == '__main__':
    unittest.main()
