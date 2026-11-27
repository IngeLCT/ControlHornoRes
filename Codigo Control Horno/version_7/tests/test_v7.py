"""Pruebas de transporte real en localhost, sin GPIO ni red del horno."""
import asyncio
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'pc'), str(ROOT/'pico')]
import wire
from service import Service
from tcp_server import Server
from web_horno import HornoState


class Controller:
    def __init__(self):
        self.enabled = False
        self.cycles = self.starts = 0
        self.mode = 'variable'

    def get_status(self):
        return dict(enabled=self.enabled, fault='OK' if self.enabled else 'STOP',
                    requested_cycles=self.cycles, active_cycles=self.cycles if self.enabled else 0,
                    active_mode=self.mode, requested_mode=self.mode, synchronized=self.enabled)

    def set_cycles(self, n, **kwargs):
        self.cycles = n
        if not n:
            self.stop()

    def stop(self):
        self.enabled = False
        self.cycles = 0

    def start(self):
        self.enabled = True
        self.starts += 1

    def set_mode(self, mode):
        self.mode = mode


class Transport(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.c = Controller()
        self.state = HornoState(self.c)
        self.state.wifi_connected = True
        self.app = Server(self.state)
        self.control = await asyncio.start_server(self.app.client, '127.0.0.1', 0)
        self.stop = await asyncio.start_server(self.app.stop_client, '127.0.0.1', 0)
        self.port = self.control.sockets[0].getsockname()[1]
        self.enterContext(patch.object(wire, 'STOP_PORT', self.stop.sockets[0].getsockname()[1]))
        temp = self.enterContext(tempfile.TemporaryDirectory())
        sensor = httpx.MockTransport(lambda r: httpx.Response(200, json=dict(Tiempo=1, voltaje=120, corriente=2, potencia=240)))
        self.s = Service(f'tcp://127.0.0.1:{self.port}', 'http://sensor', Path(temp)/'test.db', transports={'sensor':sensor})

    async def asyncTearDown(self):
        if self.s.running:
            await self.s.shutdown()
        else:
            await self.s.clients['sensor'].aclose()
            self.s.store.close()
        for server in (self.control, self.stop):
            server.close()
            await server.wait_closed()
        await asyncio.sleep(.05)

    async def until(self, predicate):
        async with asyncio.timeout(5):
            while not predicate():
                await asyncio.sleep(.02)

    async def test_experiment_reconnect_and_priority_stop(self):
        await self.s.startup()
        await self.until(self.state.host_ready)
        self.state.update_temperature(dict(valid=True, cvd_valid=True, cvd_filtered_c=25, cvd_temperature_c=25))
        await self.s.start('pid')
        self.assertTrue(self.state.pid.active)
        sid = self.s.link.sid
        self.s.link.out.writer.close()
        await self.until(lambda: not self.c.enabled)
        self.assertTrue(self.s.pid_recording)
        self.s.record_sensor(dict(time_s=2, voltage_v=120, current_a=2, power_w=240), reused=False)
        await self.s.queue.join()
        rows = list(csv.DictReader(io.StringIO((await self.s.export('pid')).decode('utf-8-sig'))))
        self.assertEqual(rows[-1]['cvd_filtered_c'], '')
        self.assertEqual(rows[-1]['power_w'], '240')
        await self.until(lambda: self.s.link.sid and self.s.link.sid != sid and self.s.pico_ready)
        self.assertFalse(self.state.pid.active)
        self.assertEqual(self.c.cycles, 0)
        await self.s.command('stop')
        self.assertFalse(self.s.pid_recording)

    async def test_duplicates_and_stop_channel(self):
        frames,out,sid,boot = await self.s.link.connect(self.port)
        try:
            msg = await frames.read()
            await out.send('heartbeat', sid, sample=msg['sample'], ready=True, storage_ready=True)
            await frames.read()
            for action, cid, extra in [('power','p',dict(percent=40)), ('start','s',{}), ('start','s',{})]:
                if action == 'power' or not self.c.enabled:
                    revision = self.state.revision
                await out.send('command', sid, id=cid, action=action, payload=dict(revision=revision, **extra))
                while (ack := await frames.read())['type'] != 'ack':
                    pass
                self.assertTrue(ack['accepted'])
            self.assertEqual(self.c.starts, 1)
            with self.assertRaises(ValueError):
                await self.s.link.stop('start', dict(command_id='bad'))
            await self.s.link.stop('stop', dict(command_id='off'))
            self.assertFalse(self.c.enabled)
            await out.send('command','previous-session',action='start',id='old',payload={})
            self.assertEqual((await frames.read())['type'],'error')
        finally:
            await wire.close(out.writer)

    async def test_supervision_wrap_and_frozen_confirmation(self):
        now = 0x3ffffff0
        self.state.clock = lambda: now
        self.app.session = 's'
        self.app.previous_tick = self.app.progress = now
        self.c.start()
        now = (now + wire.SAFE_MS) & 0x3fffffff
        self.state.host_at = now
        self.app.supervise()
        self.assertFalse(self.c.enabled)
        self.assertFalse(self.app.session)
        self.assertEqual(self.app.uptime, wire.SAFE_MS)

    async def test_framing(self):
        reader = asyncio.StreamReader()
        frames = wire.Frames(reader)
        def encode(n):
            return (json.dumps(dict(v=7,type='hello',session='',seq=n))+'\n').encode()
        first = encode(1)
        reader.feed_data(first[:7])
        task = asyncio.create_task(frames.read())
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        reader.feed_data(first[7:]+encode(2))
        self.assertEqual((await task)['seq'],1)
        self.assertEqual((await frames.read())['seq'],2)
        for data in [b'malformed\n', b'[]\n', b'x'*(wire.MAX_FRAME+1), b'partial', encode(2)]:
            stream = asyncio.StreamReader()
            stream.feed_data(data)
            stream.feed_eof()
            fr = wire.Frames(stream)
            fr.seq = 2
            with self.assertRaises((ValueError,OSError)):
                await fr.read()

    async def test_lost_ack_retries_same_start(self):
        original = wire.Output.send
        dropped = []
        async def lose_first(out, kind, sid, **fields):
            if kind == 'ack' and fields.get('state', {}).get('control', {}).get('enabled') and not dropped:
                dropped.append(fields['id'])
                return
            await original(out, kind, sid, **fields)
        self.enterContext(patch.object(wire.Output, 'send', lose_first))
        await self.s.startup()
        await self.until(self.state.host_ready)
        await self.s.command('power', percent=30)
        result = await self.s.command('start')
        self.assertEqual(self.c.starts, 1)
        self.assertEqual(dropped, [result['command']['id']])
        self.assertTrue(result['command']['duplicate'])

    async def test_blocked_telemetry_does_not_block_stop(self):
        original = wire.Output.send
        blocked = asyncio.Event()
        async def stall(out, kind, sid, **fields):
            if kind == 'telemetry' and self.c.enabled:
                blocked.set()
                async with out.lock:
                    await wire.bounded(asyncio.Event().wait(), wire.ACK_TIMEOUT)
            else:
                await original(out, kind, sid, **fields)
        self.enterContext(patch.object(wire.Output, 'send', stall))
        await self.s.startup()
        await self.until(self.state.host_ready)
        await self.s.command('power', percent=30)
        await self.s.command('start')
        await asyncio.wait_for(blocked.wait(), 2)
        await self.s.command('stop')
        self.assertFalse(self.c.enabled)
        await self.until(lambda: self.s.link.stats['reconnections'] > 0)

    async def test_no_host_heartbeat(self):
        fr,out,sid,boot = await self.s.link.connect(self.port)
        try:
            await fr.read()
            self.c.set_cycles(20)
            self.c.start()
            await self.until(lambda: not self.c.enabled)
            self.assertEqual(self.c.cycles,0)
        finally:
            await wire.close(out.writer)

    async def test_cvd_factor_command(self):
        await self.s.startup()
        await self.until(self.state.host_ready)
        self.assertEqual(self.s.state['cvd_factor'], 1.075)
        result = await self.s.command('cvd_factor', factor=1.025)
        self.assertEqual(result['cvd_factor'], 1.025)
        with self.assertRaises(ValueError):
            await self.s.command('cvd_factor', factor=0)
        self.assertEqual(self.state.cvd_factor, 1.025)
