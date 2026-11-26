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
            previous = temp if previous is None else 0.5*temp+0.5*previous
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


if __name__=='__main__':unittest.main()
