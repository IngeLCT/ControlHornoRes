"""Cancelacion durante SYN y recuperacion de reintentos, sin hardware."""
import asyncio
import errno
import json
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch
import test_regresion
import sensorwatts


class SensorConnectionTests(unittest.IsolatedAsyncioTestCase):
    def fixture(self, events):
        connection = Mock()
        connection.connect.side_effect = OSError(errno.EINPROGRESS)
        poller = Mock()
        poller.poll.return_value = events
        sockets = types.SimpleNamespace(SOCK_STREAM=1,
                    getaddrinfo=Mock(return_value=[(2, 1, 0, '', ('192.0.2.1', 80))]),
                    socket=Mock(return_value=connection))
        poll = types.SimpleNamespace(POLLOUT=4, POLLERR=8, POLLHUP=16,
                                     poll=Mock(return_value=poller))
        return connection, poller, patch.multiple(sensorwatts, _MICROPYTHON=True,
                                                  socket=sockets, select=poll)

    async def test_repeated_timeouts_close_unreturned_sockets_without_waiting_for_gc(self):
        for _ in range(20):
            connection, poller, runtime = self.fixture([])
            with runtime:
                with self.assertRaises(asyncio.TimeoutError):
                    await sensorwatts.fetch_sensorwatts('192.0.2.1', timeout_ms=5)
            connection.close.assert_called_once()
            poller.unregister.assert_called_once_with(connection)

    async def test_explicit_cancellation_closes_pending_connection(self):
        connection, poller, runtime = self.fixture([])
        with runtime:
            task = asyncio.create_task(sensorwatts._open_sensorwatts('192.0.2.1', 80))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        connection.close.assert_called_once()

    async def test_poll_failure_closes_socket(self):
        connection, poller, runtime = self.fixture([(object(), 8)])
        with runtime:
            with self.assertRaises(OSError):
                await sensorwatts._open_sensorwatts('192.0.2.1', 80)
        connection.close.assert_called_once()

    async def test_success_transfers_socket_ownership_to_stream(self):
        connection, poller, runtime = self.fixture([(object(), 4)])
        stream = object()
        with runtime, patch.object(sensorwatts.asyncio, 'StreamReader', Mock(return_value=stream)):
            reader, writer = await sensorwatts._open_sensorwatts('192.0.2.1', 80)
        self.assertIs(reader, stream)
        self.assertIs(writer, stream)
        connection.close.assert_not_called()
        poller.unregister.assert_called_once_with(connection)

    async def test_connection_refused_closes_socket_before_polling(self):
        connection, poller, runtime = self.fixture([])
        connection.connect.side_effect = OSError(errno.ECONNREFUSED)
        with runtime:
            with self.assertRaises(OSError):
                await sensorwatts._open_sensorwatts('192.0.2.1', 80)
        connection.close.assert_called_once()
        poller.register.assert_not_called()

    async def test_micropython_stream_reads_valid_sensor_payload_and_closes(self):
        connection, poller, runtime = self.fixture([(object(), 4)])
        expected = {'voltaje': '120.8', 'corriente': '2', 'potencia': '190.5', 'Tiempo': '42'}
        body = json.dumps(expected).encode()

        class Stream:
            def __init__(self):
                self.data = b'HTTP/1.1 200 OK\r\nContent-Length: ' + str(len(body)).encode() + b'\r\n\r\n' + body
                self.request = b''

            async def read(self, n):
                data, self.data = self.data[:n], self.data[n:]
                return data

            def write(self, data):
                self.request += data

            async def drain(self):
                pass

            def close(self):
                pass

            async def wait_closed(self):
                connection.close()

        stream = Stream()
        with runtime, patch.object(sensorwatts.asyncio, 'StreamReader', Mock(return_value=stream)):
            payload = await sensorwatts.fetch_sensorwatts('192.0.2.1')
        self.assertEqual(payload, expected)
        values = sensorwatts.extract_sensorwatts(payload)
        self.assertEqual(values['time_s'], 42)
        self.assertEqual(values['power_w'], 190.5)
        self.assertTrue(stream.request.startswith(b'GET /readings HTTP/1.1'))
        connection.close.assert_called_once()

    async def test_errors_back_off_and_success_restores_one_second_period(self):
        state = Mock(wifi_connected=True)
        clock = types.SimpleNamespace(ticks_ms=lambda: 0, ticks_diff=lambda a,b:a-b)
        fetch = AsyncMock(side_effect=[OSError(12), OSError(12), OSError(12), {'ok': True}, OSError(12)])
        sleeps = AsyncMock(side_effect=[None, None, None, None, asyncio.CancelledError])
        with patch.multiple(sensorwatts, time=clock, fetch_sensorwatts=fetch,
                            extract_sensorwatts=Mock(return_value={'time_s': 1})), \
                patch.object(sensorwatts.asyncio, 'sleep', sleeps):
            with self.assertRaises(asyncio.CancelledError):
                await sensorwatts.sensorwatts_task(state)
        self.assertEqual([call.args[0] for call in sleeps.await_args_list], [2,4,8,1,2])
        state.update_sensorwatts.assert_called_once()


if __name__ == '__main__':
    unittest.main()
