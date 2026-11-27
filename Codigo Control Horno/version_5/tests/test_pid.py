import asyncio
import json
import unittest
import test_regresion as regression
from test_prueba_control import Controller
from web_horno import HornoState, HTTPError
from pid_horno import PID


class PIDMathTests(unittest.TestCase):
    def test_limits_and_anti_windup(self):
        pid=PID()
        for _ in range(300):
            self.assertEqual(pid.compute(300,25,1),100)
        self.assertEqual(pid.integral,0)
        self.assertEqual(pid.compute(30,300,1),0)
        self.assertTrue(0<=pid.integral<=100)

    def test_derivative_is_on_measurement_and_not_on_setpoint(self):
        pid=PID(kp=0,ki=0,kd=10)
        pid.compute(30,25,1)
        self.assertEqual(pid.compute(300,25,1),0)
        pid.compute(300,20,1)
        self.assertGreater(pid.output,0)

    def test_three_targets_reach_and_hold_in_first_order_thermal_model(self):
        for target in (30,150,300):
            with self.subTest(target=target):
                pid=PID()
                temperature=25.0
                last=[]
                peak=temperature
                for second in range(1800):
                    percent=pid.compute(target,temperature,1)
                    cycles=int(percent*60/100+.5)
                    delivered=cycles*100/60
                    temperature+=(25+4*delivered-temperature)/120
                    peak=max(peak,temperature)
                    if second>=1500:
                        last.append(temperature)
                self.assertLess(max(abs(t-target) for t in last),1.5)
                self.assertLess(peak,target+10)


class PIDExperimentTests(unittest.TestCase):
    def setUp(self):
        self.now=1000
        self.sw_time=1
        self.controller=Controller()
        self.state=HornoState(self.controller,clock=lambda:self.now)
        self.state.wifi_connected=True
        self.temperature(25)
        self.measurement()

    def auth(self,**values):
        return dict(session=self.state.boot_id,revision=self.state.revision,**values)

    def temperature(self,value,valid=True):
        self.state.update_temperature({'valid':valid,'cvd_valid':valid,
            'cvd_filtered_c':value if valid else None,'cvd_temperature_c':value if valid else None})

    def measurement(self):
        self.state.update_sensorwatts({'time_s':self.sw_time,'voltage_v':120.0,'current_a':1.25,'power_w':130.5})

    def start(self,target=100):
        self.state.command('pid_target',self.auth(target_c=target))
        return self.state.command('pid_start',self.auth())

    def advance(self,temperature=25,ack=True):
        self.now=(self.now+1000)%(1<<30)
        self.sw_time+=1
        self.temperature(temperature)
        self.measurement()
        if ack:
            self.state.pid.acknowledge(self.state.pid.run,self.state.pid.total)

    def test_start_and_target_validation(self):
        for value in (0,20,31,299,310,True,100.0,'100',None):
            with self.assertRaises(HTTPError):
                self.state.command('pid_target',self.auth(target_c=value))
        self.controller.mode='constant'
        result=self.start()
        self.assertTrue(result['pid']['active'])
        self.assertEqual(self.controller.mode,'variable')
        self.assertEqual(result['pid']['target_c'],100)
        for action,values in [('power',{'percent':50}),('mode',{'mode':'constant'}),('test_start',{}),('start',{})]:
            with self.assertRaises(HTTPError):
                self.state.command(action,self.auth(**values))
        self.state.command('pid_target',self.auth(target_c=150))
        self.assertEqual(self.state.pid.target,150)

    def test_zero_output_keeps_pid_enabled_and_heats_again_without_manual_start(self):
        self.temperature(50)
        self.start(30)
        self.assertTrue(self.state.pid.active)
        self.assertTrue(self.controller.enabled)
        self.assertEqual(self.controller.requested,0)
        self.assertFalse(self.controller.get_status()['output_high'])
        self.advance(25)
        self.assertTrue(self.state.pid.active)
        self.assertGreater(self.controller.requested,0)

    def test_gains_validate_all_fields_atomically(self):
        self.state.command('pid_gains',self.auth(kp=1.2,ki=0,kd=2.5))
        for key in ('kp','ki','kd'):
            for bad in (None,True,'2',-1,float('nan'),float('inf'),1000001):
                values=dict(kp=3,ki=.2,kd=4)
                values[key]=bad
                with self.subTest(key=key,bad=bad),self.assertRaises(HTTPError):
                    self.state.command('pid_gains',self.auth(**values))
                actual=self.state.pid.snapshot()
                self.assertEqual((actual['kp'],actual['ki'],actual['kd']),(1.2,0,2.5))
        self.state.command('pid_gains',self.auth(kp=0,ki=0,kd=0))
        self.assertFalse(self.controller.enabled)

    def test_live_gains_preserve_pid_state_and_record_the_change(self):
        self.state.command('pid_gains',self.auth(kp=1,ki=.1,kd=3))
        self.start(100);self.advance(30,ack=False)
        run=self.state.pid.run
        algorithm=self.state.pid.algorithm
        previous=(algorithm.integral,algorithm.previous,algorithm.derivative)
        self.state.command('pid_gains',self.auth(kp=.5,ki=.02,kd=1))
        self.assertEqual((algorithm.integral,algorithm.previous,algorithm.derivative),previous)
        self.assertTrue(self.state.pid.active)
        self.assertEqual(self.state.pid.run,run)
        self.assertEqual(self.state.pid.records[0][14:17],(1,.1,3))
        self.advance(30,ack=False)
        self.assertEqual(self.state.pid.records[1][14:17],(.5,.02,1))
        self.assertLess(self.state.pid.output,60)

    def test_stale_gain_change_rejected_and_gains_cannot_restart_stopped_pid(self):
        self.start()
        old=self.auth(kp=8,ki=.1,kd=2)
        self.state.command('stop',{})
        with self.assertRaises(HTTPError):
            self.state.command('pid_gains',old)
        self.state.command('pid_gains',self.auth(kp=8,ki=.1,kd=2))
        self.assertFalse(self.state.pid.active)
        self.assertFalse(self.controller.enabled)
        self.state.control_test.start()
        with self.assertRaises(HTTPError):
            self.state.command('pid_gains',self.auth(kp=1,ki=1,kd=1))

    def test_stop_and_zero_invalidate_pending_start_and_never_restart(self):
        for action,payload in [('stop',{}),('pid_stop',{}),('power',{'percent':0})]:
            with self.subTest(action=action):
                self.setUp();self.start()
                old=self.auth()
                self.advance(25,ack=False)
                self.state.command(action,payload)
                for _ in range(3):
                    self.advance(25)
                    self.state.pid.tick()
                self.assertFalse(self.state.pid.active)
                self.assertFalse(self.controller.enabled)
                self.assertEqual(self.controller.requested,0)
                self.assertEqual(self.state.pid.total,1)
                with self.assertRaises(HTTPError):
                    self.state.command('pid_start',old)

    def test_invalid_stale_and_over_limit_cvd_stop(self):
        for reason in ('invalid','stale','hot'):
            with self.subTest(reason=reason):
                self.setUp();self.start()
                if reason=='invalid': self.temperature(25,valid=False)
                elif reason=='hot': self.temperature(320)
                else: self.now+=1001
                self.state.pid.tick()
                self.assertFalse(self.state.pid.active)
                self.assertFalse(self.controller.enabled)
                self.assertEqual(self.state.pid.status,'error')

    def test_pid_uses_latest_pt100_instead_of_latched_sensorwatts_temperature(self):
        self.start()
        self.now+=1000
        self.temperature(110)
        self.state.pid.tick()
        self.assertEqual(self.state.measurement_temperature['cvd_filtered_c'],25)
        self.assertEqual(self.state.pid.input,110)
        self.assertEqual(self.controller.requested,0)

    def test_log_has_setpoint_error_actual_power_and_one_row_per_sensor_time(self):
        self.start(100)
        self.advance(90,ack=False)
        self.measurement()
        self.assertEqual(self.state.pid.total,1)
        row=self.state.pid.records[0]
        self.assertEqual(row[3:8],(2,120.0,1.25,130.5,90))
        self.assertEqual(row[9],100)
        self.assertEqual(row[10],10)
        self.state.command('pid_stop',{})
        self.assertEqual(len(self.state.pid.records),1)

    def test_wifi_browser_fault_and_sensor_failure_stop(self):
        for reason in ('wifi','browser','sensor','controller'):
            with self.subTest(reason=reason):
                self.setUp();self.start()
                if reason=='wifi': self.state.wifi_connected=False
                elif reason=='controller': self.controller.stop()
                elif reason=='sensor':
                    self.now+=3501;self.temperature(25)
                else:
                    for _ in range(11): self.advance(25,ack=False)
                self.state.pid.tick()
                self.assertFalse(self.state.pid.active)
                self.assertFalse(self.controller.enabled)

    def test_start_requires_fresh_cvd_and_sensor_data_and_preserves_old_record(self):
        self.start();self.advance(30,ack=False);self.state.command('pid_stop',{})
        previous=self.state.pid.run
        self.temperature(25,valid=False)
        with self.assertRaises(HTTPError): self.state.command('pid_start',self.auth())
        self.assertEqual(self.state.pid.run,previous)
        self.assertEqual(len(self.state.pid.records),1)

    def test_clock_wrap(self):
        self.now=(1<<30)-500
        self.temperature(25);self.measurement();self.start()
        self.advance(30,ack=False)
        self.assertTrue(self.state.pid.active)
        self.assertEqual(self.state.pid.records[0][8],1)


class PIDPIOTests(unittest.TestCase):
    def test_zero_regulated_power_keeps_watchdog_and_manual_zero_still_stops(self):
        clock,pins,controller=regression.install()
        c=controller(8,9)
        c.set_cycles(0,stop_on_zero=False);c.start()
        for _ in range(160):
            clock.advance(8333);pins[8].edge(1-pins[8].value())
        self.assertTrue(c.get_status()['enabled'])
        self.assertEqual(pins[9].value(),0)
        c.set_cycles(6,stop_on_zero=False)
        for _ in range(160):
            clock.advance(8333);pins[8].edge(1-pins[8].value())
        self.assertEqual(c.get_status()['active_cycles'],6)
        c.set_cycles(0)
        self.assertFalse(c.get_status()['enabled'])
        self.assertEqual(pins[9].value(),0)
        c.close()


class PIDAPITests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=regression.NetworkV5Tests.asyncSetUp
    asyncTearDown=regression.NetworkV5Tests.asyncTearDown
    request=regression.NetworkV5Tests.request

    async def test_pid_routes_setpoint_record_ack_and_unconditional_stop(self):
        self.state.wifi_connected=True
        self.state.update_temperature({'valid':True,'cvd_valid':True,'cvd_filtered_c':25.0,'cvd_temperature_c':25.0})
        sw={'time_s':1,'voltage_v':120.0,'current_a':1.0,'power_w':95.5}
        self.state.update_sensorwatts(sw)
        async def command(path,**values):
            values.update(session=self.state.boot_id,revision=self.state.revision)
            status,body=await self.request('POST',path,values)
            self.assertEqual(status,200)
            return json.loads(body)
        for target in (30,100,300):
            self.assertEqual((await command('/api/pid/target',target_c=target))['pid']['target_c'],target)
        gains=await command('/api/pid/gains',kp=1.5,ki=.025,kd=8)
        self.assertEqual((gains['pid']['kp'],gains['pid']['ki'],gains['pid']['kd']),(1.5,.025,8))
        self.assertEqual((await self.request('POST','/api/pid/gains',{'kp':-1,'ki':.03,'kd':10,'session':self.state.boot_id,'revision':self.state.revision}))[0],400)
        self.assertEqual((await self.request('POST','/api/pid/target',{'target_c':310,'session':self.state.boot_id,'revision':self.state.revision}))[0],400)
        await command('/api/pid/start')
        run=self.state.pid.run
        self.state.update_sensorwatts(dict(sw,time_s=2))
        status,body=await self.request('GET','/api/pid/records?run='+run+'&after=0')
        self.assertEqual(status,200)
        record=json.loads(body)['records'][0]
        self.assertEqual(record[9],300)
        self.assertEqual(record[7],25.0)
        self.assertEqual((await self.request('POST','/api/pid/ack',{'session':self.state.boot_id,'run':run,'sequence':1}))[0],200)
        self.assertEqual(self.state.pid.records,[])
        self.assertEqual((await self.request('POST','/api/pid/stop',{'session':'old','revision':-1}))[0],200)
        self.assertFalse(self.state.pid.active)
        self.assertFalse(self.state.controller.get_status()['enabled'])


if __name__=='__main__': unittest.main()
