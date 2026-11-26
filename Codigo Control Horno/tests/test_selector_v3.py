import importlib.util
from pathlib import Path
import unittest
import sys
from fake_rp2 import install


class SelectorV3Tests(unittest.TestCase):
    def setUp(self):
        self.clock,self.pins,_=install()
        root=Path(__file__).resolve().parents[1]/'version_3'
        def load(name,file):
            spec=importlib.util.spec_from_file_location(name,root/file)
            module=importlib.util.module_from_spec(spec)
            sys.path.insert(0,str(root))
            try:
                spec.loader.exec_module(module)
            finally:
                sys.path.pop(0)
            return module
        self.mod=load('controller_selector_v3','burst_fire.py')
        self.web=load('web_selector_v3','web_horno.py')
        self.c=self.mod.BurstFireController(8,9)
        self.level=0

    def samples(self,count):
        result=[]
        while len(result)<count:
            self.clock.advance(8333)
            self.level^=1
            self.pins[8].edge(self.level)
            if self.level and self.c._position>=0 and self.c.is_synchronized():
                result.append(self.pins[9].value())
        return result

    def test_all_counts_in_both_modes_and_status_pattern(self):
        for mode in ('constant','variable'):
            for n in range(61):
                with self.subTest(mode=mode,n=n):
                    self.setUp()
                    self.c.set_mode(mode)
                    self.c.set_cycles(n)
                    self.c.start()
                    pattern=[1]*n+[0]*(60-n) if mode=='constant' else self.mod.bresenham_pattern(n)
                    self.assertEqual(self.samples(120),pattern*2)
                    s=self.c.get_status()
                    self.assertEqual(s['cycle_pattern'],pattern)
                    self.assertEqual(s['active_mode'],mode)

    def test_mode_and_cycles_change_together_at_next_boundary(self):
        self.c.set_cycles(5)
        self.c.start()
        first=self.samples(10)
        self.c.set_mode('variable')
        self.c.set_cycles(20)
        self.assertEqual(self.c.get_status()['active_mode'],'constant')
        self.assertEqual(first+self.samples(50),[1]*5+[0]*55)
        self.assertEqual(self.samples(60),[1,0,0]*20)
        self.c.set_mode('constant')
        self.assertEqual(self.samples(60),[1]*20+[0]*40)

    def test_api_mode_does_not_start_and_stale_request_is_rejected(self):
        state=self.web.HornoState(self.c)
        s=state.snapshot()
        auth={'session':s['session'],'revision':s['control_revision'],'mode':'variable'}
        s=state.command('mode',auth)
        self.assertEqual(s['control']['requested_mode'],'variable')
        self.assertFalse(s['control']['enabled'])
        state.command('stop',{})
        with self.assertRaises(self.web.HTTPError) as error:
            state.command('mode',auth)
        self.assertEqual(error.exception.status,409)
        self.assertFalse(self.c.get_status()['output_high'])

    def test_invalid_modes_and_stop_during_change(self):
        for value in ('unknown',0,True,None):
            with self.assertRaises(ValueError):self.c.set_mode(value)
        self.c.set_cycles(60)
        self.c.start()
        self.samples(2)
        self.c.set_mode('variable')
        self.c.stop()
        self.clock.advance(30000)
        self.assertEqual(self.pins[9].value(),0)
        self.assertFalse(self.c.get_status()['enabled'])




    def test_measurements_only_change_with_sensorwatts_time_and_latch_latest_temperature(self):
        state=self.web.HornoState(self.c,clock=lambda:1000)
        sw={"voltage_v":120.0,"current_a":2.0,"power_w":240.0,"time_s":306}
        state.update_temperature({"valid":True,"temperature_c":70.0,"filtered_c":65.0})
        state.update_sensorwatts(sw)
        first=state.snapshot()
        self.assertEqual(first["measurement_id"],1)
        state.update_temperature({"valid":True,"temperature_c":72.0,"filtered_c":66.0})
        state.update_sensorwatts(dict(sw))
        self.assertEqual(state.snapshot()["measurement_id"],1)
        self.assertEqual(state.snapshot()["temperature"]["temperature_c"],70.0)
        sw["power_w"]=241.0
        state.update_sensorwatts(sw)
        self.assertEqual(state.snapshot()["measurement_id"],1)
        self.assertEqual(state.snapshot()["sensorwatts"]["power_w"],240.0)
        sw["time_s"]=307
        state.update_sensorwatts(sw)
        second=state.snapshot()
        self.assertEqual(second["measurement_id"],2)
        self.assertEqual(second["temperature"]["temperature_c"],72.0)
        self.assertEqual(second["temperature"]["filtered_c"],66.0)
        sw["time_s"]=0
        state.update_sensorwatts(sw)
        self.assertEqual(state.snapshot()["measurement_id"],3)
        self.assertEqual(state.snapshot()["sensorwatts"]["time_s"],0)
        state.update_sensorwatts(dict(sw))
        self.assertEqual(state.snapshot()["measurement_id"],3)

    def test_sensorwatts_time_parsing(self):
        import importlib.util
        path=Path(__file__).resolve().parents[1]/'version_3'/'sensorwatts.py'
        spec=importlib.util.spec_from_file_location('sensorwatts_v3_time',path)
        mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
        payload={"voltaje":"120","corriente":"2","potencia":"240","Tiempo":"306"}
        self.assertEqual(mod.extract_sensorwatts(payload)["time_s"],306)
        for bad in (None,True,"abc",-1,1.5):
            payload["Tiempo"]=bad
            with self.assertRaises(ValueError):mod.extract_sensorwatts(payload)
        del payload["Tiempo"]
        with self.assertRaises(ValueError):mod.extract_sensorwatts(payload)


    def test_conditional_status_and_stop_are_independent_of_measurements(self):
        import asyncio,json
        state=self.web.HornoState(self.c)
        server=self.web.HornoWebServer(state)
        class Reader:
            def __init__(self,path):self.data=("GET "+path+" HTTP/1.1\r\nHost: localhost\r\n\r\n").encode()
            async def read(self,n):data,self.data=self.data[:n],self.data[n:];return data
        async def check():
            first=await server._request(Reader('/api/status'))
            token=json.loads(first[2])["update_token"]
            same=await server._request(Reader('/api/status?since='+token))
            self.assertEqual(same[0],204)
            state.stop()
            changed=await server._request(Reader('/api/status?since='+token))
            self.assertEqual(changed[0],200)
        asyncio.run(check())

if __name__=='__main__':unittest.main()
