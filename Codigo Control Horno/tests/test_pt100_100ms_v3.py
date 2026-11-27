import importlib.util
from pathlib import Path
import sys
import unittest
from fake_rp2 import install


class PT100SingleSampleTests(unittest.TestCase):
    def setUp(self):
        install()
        class ADC:
            raw = 30000
            def __init__(self, pin):
                self.calls = 0
            def read_u16(self):
                self.calls += 1
                return self.raw
        sys.modules['machine'].ADC = ADC
        self.path = Path(__file__).resolve().parents[1]/'version_3'/'pt100.py'
        spec = importlib.util.spec_from_file_location('pt100_100ms',self.path)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_one_adc_sample_per_update_and_100ms_period(self):
        reader = self.module.PT100Reader(27)
        self.assertEqual(self.module.PERIODO_MS,100)
        for raw in (30000,31000,35000):
            reader.adc.raw = raw
            before = reader.adc.calls
            result = reader.read()
            self.assertEqual(reader.adc.calls-before,1)
            self.assertEqual(result['raw'],raw)

    def test_temperature_formula_and_exponential_filter(self):
        reader = self.module.PT100Reader(27)
        previous = None
        for raw in (30000,32000,29000):
            reader.adc.raw = raw
            result = reader.read()
            r = (raw*3.3/65535)/14.44/0.00095
            temp = (r-100)/(0.00385*100)
            previous = temp if previous is None else 0.8*temp+0.2*previous
            self.assertAlmostEqual(result['temperature_c'],temp)
            self.assertAlmostEqual(result['filtered_c'],previous)

    def test_invalid_adc_resets_filter_and_unused_parameters_removed(self):
        reader = self.module.PT100Reader(27)
        reader.read()
        reader.adc.raw = 0
        self.assertFalse(reader.read()['valid'])
        reader.adc.raw = 31000
        result = reader.read()
        self.assertEqual(result['temperature_c'],result['filtered_c'])
        text = self.path.read_text(encoding='utf-8')
        for removed in ('offset_raw','CAL_BAJA','CAL_ALTA','ajustar_adc'):
            self.assertNotIn(removed,text)

    def test_cvd_recovers_known_temperatures_from_resistance(self):
        for expected in (0.0, 25.0, 100.0, 200.0, 350.0, 850.0):
            resistance = 100.0 * (1 + 3.9083e-3 * expected - 5.775e-7 * expected ** 2)
            temperature, filtered = self.module.leer_temperatura_cvd(resistance, None)
            self.assertAlmostEqual(temperature, expected, places=8)
            self.assertAlmostEqual(filtered, temperature, places=8)

    def test_both_calculations_share_adc_sample_and_have_independent_filters(self):
        reader = self.module.PT100Reader(27)
        previous = None
        for raw in (30000, 32000, 29000):
            reader.adc.raw = raw
            before = reader.adc.calls
            result = reader.read()
            self.assertEqual(reader.adc.calls - before, 1)
            self.assertTrue(result['cvd_valid'])
            cvd = result['cvd_temperature_c']
            resistance = 100 * (1 + 3.9083e-3 * cvd - 5.775e-7 * cvd ** 2)
            self.assertAlmostEqual(resistance, result['resistance_ohm'])
            previous = cvd if previous is None else 0.8 * cvd + 0.2 * previous
            self.assertAlmostEqual(result['cvd_filtered_c'], previous)
            self.assertNotAlmostEqual(result['filtered_c'], previous)

    def test_cvd_out_of_domain_keeps_linear_reading_and_resets_only_cvd_filter(self):
        reader = self.module.PT100Reader(27)
        reader.read()
        reader.adc.raw = 10000
        negative = reader.read()
        self.assertTrue(negative['valid'])
        self.assertLess(negative['temperature_c'], 0)
        self.assertFalse(negative['cvd_valid'])
        self.assertIsNone(negative['cvd_temperature_c'])
        self.assertIsNone(negative['cvd_filtered_c'])
        reader.adc.raw = 31000
        recovered = reader.read()
        self.assertTrue(recovered['cvd_valid'])
        self.assertEqual(recovered['cvd_temperature_c'], recovered['cvd_filtered_c'])
        self.assertNotEqual(recovered['temperature_c'], recovered['filtered_c'])
        self.assertEqual(self.module.leer_temperatura_cvd(10000, 20), (None, None))

    def test_invalid_adc_resets_both_filters(self):
        reader = self.module.PT100Reader(27)
        for invalid in (0, 65535):
            reader.adc.raw = 30000
            reader.read()
            reader.adc.raw = invalid
            result = reader.read()
            self.assertFalse(result['valid'])
            self.assertFalse(result['cvd_valid'])
            self.assertIsNone(result['cvd_filtered_c'])
            reader.adc.raw = 31000
            result = reader.read()
            self.assertEqual(result['temperature_c'], result['filtered_c'])
            self.assertEqual(result['cvd_temperature_c'], result['cvd_filtered_c'])


if __name__=='__main__':unittest.main()
