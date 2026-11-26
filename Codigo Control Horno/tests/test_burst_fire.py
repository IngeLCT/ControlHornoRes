"""Ejecutar: python -m unittest discover -s tests -v"""
import unittest
from fake_rp2 import install, TICKS_PERIOD


class BurstFireTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.pins, cls = install()
        self.controller = cls(8, 9)
        self.level = 0

    def edge(self, interval=8333):
        self.clock.advance(interval)
        self.level = 1 - self.level
        self.pins[8].edge(self.level)

    def run_samples(self, count):
        samples = []
        for _ in range(count * 2 + 40):
            self.edge()
            c = self.controller
            if self.level == 1 and c._position >= 0 and c.is_synchronized():
                samples.append((c._position, c._active, self.pins[9].value()))
                if len(samples) == count:
                    return samples
        self.fail("No se adquirieron suficientes ciclos sincronizados")

    def start(self, cycles):
        self.controller.set_cycles(cycles)
        self.controller.start()

    def test_required_power_table_and_two_full_halves(self):
        for cycles in (0, 1, 10, 15, 20, 30, 45, 59, 60):
            with self.subTest(cycles=cycles):
                self.setUp()
                self.start(cycles)
                samples = self.run_samples(120)
                self.assertEqual([p for p, _, _ in samples], list(range(60)) * 2)
                for begin in (0, 60):
                    levels = [level for _, _, level in samples[begin:begin + 60]]
                    self.assertEqual(levels, [1] * cycles + [0] * (60 - cycles))
                for i in range(1, len(self.pins[9].history)):
                    previous_time, previous_level = self.pins[9].history[i - 1]
                    when, level = self.pins[9].history[i]
                    if previous_level == 1 and level == 0:
                        self.assertEqual(when - previous_time, cycles * 16666)

    def test_no_output_until_eight_valid_intervals(self):
        self.start(60)
        for _ in range(9):
            self.edge()
            self.assertEqual(self.pins[9].value(), 0)
        self.assertTrue(self.controller.is_synchronized())
        self.assertEqual(self.run_samples(1)[0][2], 1)

    def test_60_cycles_never_pulses_low_between_windows(self):
        self.start(60)
        self.run_samples(181)
        self.assertEqual([level for _, level in self.pins[9].history], [1])

    def test_change_is_deferred_to_next_window(self):
        self.start(20)
        self.run_samples(11)
        self.controller.set_cycles(45)
        samples = self.run_samples(110)
        for position, active, level in samples[:49]:
            self.assertEqual(active, 20)
            self.assertEqual(level, int(position < 20))
        for position, active, level in samples[49:109]:
            self.assertEqual(active, 45)
            self.assertEqual(level, int(position < 45))

    def test_zero_immediate_and_requires_start(self):
        self.start(60)
        self.run_samples(3)
        self.controller.set_cycles(0)
        self.assertEqual(self.pins[9].value(), 0)
        self.controller.set_cycles(30)
        for _ in range(130):
            self.edge()
        self.assertFalse(self.controller.get_status()["enabled"])
        self.assertEqual(self.pins[9].value(), 0)
        self.controller.start()
        self.assertEqual(self.run_samples(1)[0][2], 1)

    def test_stop_cancels_activation_already_sent_to_pio(self):
        self.start(30)
        while self.controller._position < 0:
            self.edge()
        self.assertEqual(self.level, 0)  # Retardo anticipatorio pendiente.
        self.clock.advance(1000)
        self.controller.stop()
        self.clock.advance(20000)
        self.assertEqual(self.pins[9].history, [])
        self.assertEqual(self.controller.get_status()["fault"], "STOP")
        self.controller.start()
        self.assertEqual(self.run_samples(1)[0][2], 1)

    def test_signal_loss_hardware_watchdog_with_cpu_irqs_masked(self):
        self.start(60)
        self.run_samples(3)
        prior = self.clock.disable_irq()
        self.clock.advance(25000)
        self.assertEqual(self.pins[9].value(), 0)
        self.assertFalse(self.controller.is_synchronized())
        # Antes de ejecutar callback: comando obsoleto NO reanima PIO.
        sm = self.controller._sm
        sm.put((2000 << 17) | (1 << 16))
        self.clock.advance(20000)
        self.assertEqual(self.pins[9].value(), 0)
        self.clock.enable_irq(prior)
        self.assertEqual(self.controller.get_status()["fault"], "SIGNAL_TIMEOUT")
        for _ in range(140):
            self.edge()
        self.assertEqual(self.pins[9].value(), 0)
        self.assertEqual(self.controller.get_status()["sync_losses"], 1)

    def test_start_without_any_signal_times_out(self):
        self.start(30)
        self.clock.advance(25000)
        self.assertEqual(self.controller.get_status()["fault"], "SIGNAL_TIMEOUT")
        self.assertEqual(self.pins[9].value(), 0)

    def test_hardware_watchdog_timeout_includes_pending_delay(self):
        self.start(60)
        self.run_samples(2)
        self.edge()  # Descendente: envia un comando con retardo.
        self.clock.advance(25000)
        self.assertEqual(self.pins[9].value(), 0)
        self.assertEqual(self.controller.get_status()["fault"], "SIGNAL_TIMEOUT")

    def test_short_glitch_rejected_without_changing_phase(self):
        self.start(20)
        self.run_samples(4)
        self.clock.advance(100)
        self.pins[8].edge(0)
        self.clock.advance(100)
        self.pins[8].edge(1)
        self.clock.advance(8133)
        self.level = 0
        self.pins[8].edge(0)
        self.assertTrue(self.controller.is_synchronized())
        self.assertEqual(self.controller.get_status()["rejected_edges"], 2)

    def test_bad_interval_latches_fault(self):
        self.start(30)
        self.run_samples(2)
        self.edge(3000)
        self.assertFalse(self.controller.get_status()["enabled"])
        self.assertEqual(self.pins[9].value(), 0)

    def test_non_alternating_edge_fault(self):
        self.start(30)
        self.run_samples(2)
        self.clock.advance(8333)
        self.controller._on_edge(self.pins[8])
        self.assertEqual(self.controller.get_status()["fault"], "INVALID_EDGE")

    def test_frequency_outside_bounds(self):
        self.start(30)
        for _ in range(4):
            self.edge(10000)  # 50 Hz fuera de 55..65.
        self.assertEqual(self.controller.get_status()["fault"], "FREQUENCY")
        self.assertEqual(self.pins[9].value(), 0)

    def test_asymmetric_detector_and_real_cycle_duration(self):
        self.start(1)
        samples = []
        for _ in range(260):
            # Subida sigue a LOW de 7900 us; bajada tras HIGH de 9000 us.
            self.edge(7900 if self.level == 0 else 9000)
            c = self.controller
            if self.level and c._position >= 0:
                samples.append((c._position, self.pins[9].value()))
        self.assertTrue(self.controller.is_synchronized())
        self.assertAlmostEqual(self.controller.get_frequency(), 1000000 / 16900)
        history = self.pins[9].history
        # La fase del bucle PIO de 5 instrucciones aporta hasta 4 us.
        self.assertLessEqual(abs(history[1][0] - history[0][0] - 16900), 5)
        self.assertTrue(all(level == int(position == 0) for position, level in samples))

    def test_sudden_jitter_fault(self):
        self.start(60)
        self.run_samples(3)
        self.edge(9200)
        self.assertEqual(self.controller.get_status()["fault"], "TIMING")
        self.assertEqual(self.controller.get_status()["timing_errors"], 1)

    def test_fifo_backlog_fails_without_blocking(self):
        self.start(30)
        self.run_samples(3)
        self.clock.advance(8333)
        # Inyectar backlog justo antes de la ISR valida.
        self.controller._sm.fifo.append(1)
        self.level = 0
        self.pins[8].edge(0)
        self.assertEqual(self.controller.get_status()["fault"], "TIMING")

    def test_integer_validation_and_configuration(self):
        for value in (-1, 61, 1.0, True, None, "30"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.controller.set_cycles(value)
        _, _, cls = install()
        for kwargs in ({"advance_us": 6000}, {"timeout_us": 5000},
                       {"window_cycles": 30}, {"stop_pin": 9},
                       {"advance_us": 1.5}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                cls(8, 9, **kwargs)

    def test_ticks_wrap_and_counter_wrap(self):
        self.clock.now = TICKS_PERIOD - 40000
        self.start(30)
        samples = self.run_samples(65)
        self.assertTrue(self.controller.is_synchronized())
        self.assertEqual(sum(v for _, _, v in samples[:60]), 30)
        self.controller._raw_edges = 0x0fffffff
        self.edge()
        self.assertEqual(self.controller.get_status()["raw_edges"], 0)

    def test_optional_stop_input_held_and_release_no_restart(self):
        self.controller.close()
        self.clock, self.pins, cls = install()
        self.controller = cls(8, 9, stop_pin=11)
        self.level = 0
        self.start(60)
        self.run_samples(2)
        self.pins[11].edge(0)
        self.assertEqual(self.pins[9].value(), 0)
        with self.assertRaises(RuntimeError):
            self.controller.start()
        self.pins[11].edge(1)
        for _ in range(12):
            self.edge()
        self.assertFalse(self.controller.get_status()["enabled"])

    def test_status_and_close(self):
        self.start(20)
        self.run_samples(2)
        s = self.controller.get_status()
        self.assertEqual(s["active_cycles"], 20)
        self.assertEqual(s["inactive_cycles"], 40)
        self.assertIsNone(s["conducted_cycles"])
        self.assertAlmostEqual(s["power_percent"], 100 / 3)
        self.controller.close()
        self.assertIsNone(self.pins[8].handler)
        self.assertEqual(self.pins[9].value(), 0)
        with self.assertRaises(RuntimeError):
            self.controller.start()

    def test_stop_while_high_is_immediate(self):
        self.start(60)
        self.run_samples(3)
        self.assertEqual(self.pins[9].value(), 1)
        before = self.clock.now
        self.controller.stop()
        self.assertEqual(self.pins[9].history[-1], (before, 0))
        for _ in range(130):
            self.edge()
        self.assertEqual(self.pins[9].value(), 0)

    def test_explicit_restart_after_signal_fault(self):
        self.start(30)
        self.run_samples(2)
        self.clock.advance(25000)
        self.assertEqual(self.controller.get_status()["fault"], "SIGNAL_TIMEOUT")
        self.controller.start()
        self.assertEqual(self.run_samples(1)[0][2], 1)
        self.assertEqual(self.controller.get_status()["fault"], "NONE")

    def test_60_to_59_to_60_at_window_boundaries(self):
        self.start(60)
        self.run_samples(10)
        self.controller.set_cycles(59)
        tail = self.run_samples(50)
        self.assertTrue(all(level == 1 and active == 60 for _, active, level in tail))
        window = self.run_samples(60)
        self.assertEqual([v for _, _, v in window], [1] * 59 + [0])
        self.controller.set_cycles(60)
        following = self.run_samples(120)
        self.assertTrue(all(v == 1 for _, _, v in following))

    def test_late_irq_work_budget_fails_closed(self):
        self.start(30)
        self.run_samples(2)
        self.assertFalse(self.controller._send(1, 7000,
            (self.clock.ticks_us() - 501) % TICKS_PERIOD))
        self.assertEqual(self.controller.get_status()["fault"], "TIMING")
        self.assertEqual(self.pins[9].value(), 0)


if __name__ == "__main__":
    unittest.main()
