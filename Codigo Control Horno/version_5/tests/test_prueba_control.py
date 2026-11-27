"""Barrido completo con reloj simulado, sin conectar carga ni esperar cinco minutos."""
import collections
import unittest
import test_regresion as regression
from web_horno import HornoState, HTTPError


class Controller:
    def __init__(self):
        self.enabled = False
        self.requested = self.active = 0
        self.mode = "variable"
        self.fault = "STOP"
        self.synchronized = False
        self.auto_commit = True

    def get_status(self):
        return {"enabled": self.enabled, "fault": self.fault,
                "synchronized": self.synchronized, "requested_cycles": self.requested,
                "active_cycles": self.active, "requested_mode": self.mode,
                "active_mode": self.mode, "output_high": self.enabled and self.active > 0}

    def set_cycles(self, n, stop_on_zero=True):
        self.requested = n
        if self.enabled and self.auto_commit:
            self.commit()
        if n == 0 and stop_on_zero:
            self.stop()

    def set_mode(self, mode):
        self.mode = mode

    def start(self):
        self.enabled = self.synchronized = True
        self.fault = "NONE"
        self.commit()

    def commit(self):
        self.active = self.requested

    def stop(self):
        self.enabled = self.synchronized = False
        self.active = 0
        self.fault = "STOP"


class ControlTestTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.time_s = 0
        self.controller = Controller()
        self.state = HornoState(self.controller, clock=lambda: self.now)
        self.state.wifi_connected = True
        self.measure()
        self.test = self.state.control_test

    def auth(self, **values):
        return dict(session=self.state.boot_id, revision=self.state.revision, **values)

    def measure(self):
        self.state.update_temperature({"valid": True,
                                       "cvd_valid": True, "cvd_filtered_c": 102.5})
        self.state.update_sensorwatts({"time_s": self.time_s, "voltage_v": 120.8,
                                      "current_a": 2.0, "power_w": 190.5})

    def start(self):
        self.state.command("test_start", self.auth())
        self.test.tick()

    def sample(self, seconds=1, ack=True):
        self.now = (self.now + seconds * 1000) % (1 << 30)
        self.time_s += 1
        self.measure()
        rows = list(self.test.records)
        if ack:
            self.test.acknowledge(self.test.run, self.test.total)
        return rows

    def test_complete_sweep_has_30_rows_per_percentage_and_stops_after_100(self):
        self.start()
        rows = []
        for percent in range(10, 101, 10):
            cycles=percent*60//100
            self.test.tick()
            self.assertEqual(self.test.cycles, cycles)
            step_at = self.now
            for index in range(30):
                rows.extend(self.sample())
                if index < 29:
                    self.assertEqual(self.test.cycles, cycles)
                    self.assertTrue(self.test.active)
            self.assertEqual((self.now - step_at) % (1 << 30), 30000)
        self.assertEqual(self.test.total, 300)
        self.assertEqual(collections.Counter(row[1] for row in rows), dict.fromkeys(range(6, 61, 6), 30))
        self.assertEqual([row[0] for row in rows], list(range(1, 301)))
        self.assertEqual(self.test.status, "completed")
        self.assertFalse(self.controller.enabled)
        self.assertEqual(rows[-1][1], 60)
        self.assertEqual(rows[-1][2], 100.0)

    def test_rows_have_actual_power_and_only_filtered_cvd(self):
        self.start()
        row = self.sample()[0]
        self.assertEqual(row[1], 6)
        self.assertEqual(row[2], 10)
        self.assertEqual(row[4:8], (120.8, 2.0, 190.5, 102.5))
        self.assertNotEqual(row[6], row[4] * row[5])

    def test_same_sensorwatts_time_never_creates_extra_rows(self):
        self.start()
        self.sample()
        for _ in range(10):
            self.state.update_sensorwatts(dict(self.state.sensorwatts))
        self.assertEqual(self.test.total, 1)
        self.assertEqual(self.test.samples, 1)

    def test_30_early_samples_still_wait_until_30_seconds(self):
        self.start()
        for index in range(30):
            self.now += 500
            self.time_s += 1
            self.measure()
            self.test.acknowledge(self.test.run, self.test.total)
        self.assertEqual(self.test.samples, 30)
        self.assertEqual(self.test.cycles, 6)
        for _ in range(15):
            self.sample()
        self.assertEqual(self.test.cycles, 12)
        self.assertEqual(self.test.total, 30)

    def test_missing_new_sensor_data_stops_without_fabricating_records(self):
        self.start()
        self.sample()
        self.now += 3501
        self.state.update_sensorwatts(dict(self.state.sensorwatts))
        self.test.tick()
        self.assertEqual(self.test.status, "error")
        self.assertFalse(self.controller.enabled)
        self.assertEqual(self.test.total, 1)

    def test_browser_timeout_stops_and_keeps_unacknowledged_rows(self):
        self.start()
        for _ in range(11):
            self.sample(ack=False)
        self.assertEqual(self.test.status, "error")
        self.assertFalse(self.controller.enabled)
        self.assertEqual(len(self.test.records), 10)

    def test_buffer_is_bounded_if_browser_heartbeats_without_saving_records(self):
        self.start()
        for _ in range(40):
            self.sample(ack=False)
            self.test.acknowledge(self.test.run, 0)
            self.test.tick()
            if not self.test.active:
                break
        self.assertEqual(self.test.status, "error")
        self.assertEqual(len(self.test.records), 32)
        self.assertEqual(self.test.total, 32)
        self.assertFalse(self.controller.enabled)

    def test_new_run_replaces_only_its_queue_and_has_a_new_identifier(self):
        self.start()
        self.sample(ack=False)
        old = self.test.run
        self.state.command("stop", {})
        self.start()
        self.assertNotEqual(self.test.run, old)
        self.assertEqual(self.test.total, 0)
        self.assertEqual(self.test.records, [])
        self.assertEqual(self.test.cycles, 6)

    def test_stop_and_zero_have_priority_over_old_requests(self):
        for action, payload in (("stop", {}), ("power", {"percent": 0})):
            with self.subTest(action=action):
                self.setUp()
                self.start()
                self.sample(ack=False)
                old = self.auth()
                self.state.command(action, payload)
                self.assertFalse(self.test.active)
                self.assertFalse(self.controller.enabled)
                self.assertEqual(len(self.test.records), 1)
                with self.assertRaises(HTTPError):
                    self.state.command("test_start", old)

    def test_manual_commands_cannot_modify_running_test(self):
        self.start()
        for action, values in (("start", {}), ("power", {"percent": 30}),
                               ("mode", {"mode": "constant"}), ("test_start", {})):
            with self.assertRaises(HTTPError) as error:
                self.state.command(action, self.auth(**values))
            self.assertEqual(error.exception.status, 409)
        self.assertEqual(self.controller.requested, 6)

    def test_pending_cycle_is_not_recorded_until_controller_commits_it(self):
        self.controller.auto_commit = False
        self.start()
        for _ in range(30):
            self.sample()
        self.assertEqual(self.test.cycles, 12)
        self.assertEqual(self.controller.active, 6)
        self.sample()
        self.assertEqual(self.test.total, 30)
        self.controller.commit()
        self.test.tick()
        row = self.sample()[0]
        self.assertEqual(row[1], 12)

    def test_invalid_cvd_is_recorded_as_empty_temperature(self):
        self.start()
        self.now += 1000
        self.state.update_temperature({"valid": False, "cvd_valid": False})
        self.state.update_sensorwatts(dict(self.state.sensorwatts, time_s=1))
        row = self.test.records[0]
        self.assertIsNone(row[7])
        self.assertEqual(len(row), 9)
        self.assertEqual(row[8], 1.0)

    def test_acknowledgement_is_idempotent_and_does_not_require_latest_control_revision(self):
        self.start()
        old = self.auth(run=self.test.run, sequence=0)
        self.state._changed()
        self.state.command("test_ack", old)
        self.state.command("test_ack", old)
        self.sample(ack=False)
        self.assertEqual(len(self.test.records), 1)
        self.state.command("test_ack", self.auth(run=self.test.run, sequence=1))
        self.assertEqual(self.test.records, [])
        for values in ({"run": "other", "sequence": 1}, {"run": self.test.run, "sequence": 3}):
            with self.assertRaises(HTTPError):
                self.state.command("test_ack", self.auth(**values))

    def test_clock_wrap_does_not_change_step_duration(self):
        self.now = (1 << 30) - 5000
        self.measure()
        self.start()
        for _ in range(30):
            self.sample()
        self.assertEqual(self.test.cycles, 12)

    def test_start_requires_fresh_sensorwatts_and_stopped_controller(self):
        self.state.sensorwatts_failed("sin datos")
        with self.assertRaises(HTTPError):
            self.state.command("test_start", self.auth())
        self.measure()
        self.controller.start()
        with self.assertRaises(HTTPError):
            self.state.command("test_start", self.auth())

    def test_controller_fault_and_wifi_loss_stop_the_test(self):
        for cause in ("fault", "wifi"):
            with self.subTest(cause=cause):
                self.setUp()
                self.start()
                if cause == "fault":
                    self.controller.stop()
                    self.controller.fault = "SIGNAL_TIMEOUT"
                else:
                    self.state.wifi_connected = False
                self.test.tick()
                self.assertFalse(self.test.active)
                self.assertFalse(self.controller.enabled)


class VariableDefaultTests(unittest.TestCase):
    def test_real_controller_boots_in_variable_mode_but_stopped(self):
        _, _, controller = regression.install()
        control = controller(8, 9)
        status = control.get_status()
        self.assertEqual(status["requested_mode"], "variable")
        self.assertEqual(status["active_mode"], "variable")
        self.assertFalse(status["enabled"])
        self.assertEqual(status["requested_cycles"], 0)
        control.close()


if __name__ == "__main__":
    unittest.main()
