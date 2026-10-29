"""
test_weather.py — the weather line on the lock screen (weather.py, and its use in kyphone_os).

A reading comes from Open-Meteo over Wi-Fi only; it is kept across a restart, shown with its age once an hour old,
and dropped after six hours. fetch() never raises. No test touches the network: the opener is a fake.

    KYPHONE_DATA_DIR=$(mktemp -d) python3 -m pytest spi_bridge/tests/test_weather.py -v
"""

import io
import json
import os
import socket
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

sys.argv = ['test', '--sim']
for _name in ('spidev', 'gpiod', 'input_handler', 'evdev'):
    sys.modules.setdefault(_name, MagicMock())
_faked = [name for name in ('pygame', 'simulator') if name not in sys.modules]
for _name in _faked:
    sys.modules[_name] = MagicMock()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import kyphone_os  # noqa: E402
import network_control as nc  # noqa: E402
import weather  # noqa: E402
for _name in _faked:
    if isinstance(sys.modules.get(_name), MagicMock):
        del sys.modules[_name]

SEP = '\xb7'
ANSWER = {'current': {'time': '2026-10-29T08:45', 'temperature_2m': 51.7, 'weather_code': 3, 'is_day': 1},
          'daily': {'time': ['2026-10-29'], 'temperature_2m_max': [66.4], 'temperature_2m_min': [49.6]}}


class FakeReply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_for(answer, seen=None):
    def opener(url, timeout=None):
        if seen is not None:
            seen.append((url, timeout))
        if isinstance(answer, Exception):
            raise answer
        return FakeReply(answer if isinstance(answer, bytes) else json.dumps(answer).encode())
    return opener


class TestFetch(unittest.TestCase):
    def test_a_reading_is_whole_degrees_the_sky_and_today_s_high_and_low(self):
        seen = []
        r = weather.fetch(37.844, -122.251, opener=opener_for(ANSWER, seen), now=lambda: 1000.0)
        self.assertEqual(r, {'temp': 52, 'sky': 'CLOUDY', 'hi': 66, 'lo': 50, 'at': 1000.0})
        url, timeout = seen[0]
        self.assertTrue(url.startswith(weather.URL + '?'))
        for part in ('latitude=37.844', 'longitude=-122.251', 'temperature_unit=fahrenheit'):
            self.assertIn(part, url)
        self.assertEqual(timeout, weather.TIMEOUT)

    def test_no_network_a_timeout_a_server_error_or_an_odd_answer_is_no_reading_never_an_error(self):
        for answer in (urllib.error.URLError('no route'), socket.timeout('slow'),
                       urllib.error.HTTPError(weather.URL, 503, 'busy', {}, None), b'not json', b'{}',
                       {'current': {'temperature_2m': 'warm'}, 'daily': ANSWER['daily']},
                       {'current': ANSWER['current'], 'daily': {'temperature_2m_max': []}}):
            self.assertIsNone(weather.fetch(1, 2, opener=opener_for(answer)), answer)

    def test_the_sky_has_a_word_for_every_kind_of_weather_and_sunny_turns_clear_at_night(self):
        words = {code: weather.sky_word(code) for code in (0, 1, 2, 3, 45, 48, 51, 61, 65, 71, 80, 85, 95, 99)}
        self.assertEqual(words, {0: 'SUNNY', 1: 'SUNNY', 2: 'PARTLY CLOUDY', 3: 'CLOUDY', 45: 'FOG', 48: 'FOG',
                                 51: 'DRIZZLE', 61: 'RAIN', 65: 'RAIN', 71: 'SNOW', 80: 'SHOWERS', 85: 'SNOW',
                                 95: 'STORM', 99: 'STORM'})
        self.assertEqual(weather.sky_word(0, is_day=False), 'CLEAR')
        self.assertEqual(weather.sky_word(42), '')                                     # unknown: no word


class TestLockField(unittest.TestCase):
    R = {'temp': 52, 'sky': 'CLOUDY', 'hi': 66, 'lo': 50, 'at': 10000.0}

    def test_fresh_then_hours_old_then_gone(self):
        self.assertEqual(weather.lock_field(self.R, 10000 + 59 * 60), SEP.join(['52', 'CLOUDY', '66', '50', '0']))
        self.assertEqual(weather.lock_field(self.R, 10000 + 3 * 3600 + 5), SEP.join(['52', 'CLOUDY', '66', '50', '3']))
        self.assertEqual(weather.lock_field(self.R, 10000 + weather.HIDE_AFTER + 1), '')
        self.assertEqual(weather.lock_field(self.R, 10000 - 3600), '')                 # from the future: the clock was wrong
        self.assertEqual(weather.lock_field(None, 10000), '')

    def test_anything_unexpected_saved_in_the_file_is_never_sent(self):
        for bad in ({}, [], {**self.R, 'temp': 52.5}, {**self.R, 'sky': 'CLOUDY|LOCK'}, {**self.R, 'sky': 'rain'},
                    {**self.R, 'hi': True}, {**self.R, 'at': 'now'}, {**self.R, 'sky': 'X' * 20}):
            self.assertFalse(weather.valid(bad), bad)
            self.assertEqual(weather.lock_field(bad, 10000), '')


class TestOnThePhone(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.file = os.path.join(self.tmp.name, 'weather.json')
        for p in (patch.object(kyphone_os, 'WEATHER_FILE', self.file), patch.object(kyphone_os, 'push_screen')):
            self.ps = p.start()
            self.addCleanup(p.stop)
        kyphone_os.state['weather'] = None
        kyphone_os.state['screen'] = 'lock'
        self.addCleanup(kyphone_os.state.__setitem__, 'weather', None)

    def wifi(self, on):
        return patch.object(kyphone_os.netctl, 'wifi_status', return_value=nc.WifiStatus(on, 'Home' if on else None))

    def test_only_over_wifi_never_the_sim_s_data(self):
        fetch = MagicMock(return_value={'temp': 52, 'sky': 'CLOUDY', 'hi': 66, 'lo': 50, 'at': 1.0})
        with self.wifi(False), patch.object(weather, 'fetch', fetch):
            self.assertFalse(kyphone_os._weather_once())
        fetch.assert_not_called()
        with self.wifi(True), patch.object(weather, 'fetch', fetch):
            self.assertTrue(kyphone_os._weather_once())
        fetch.assert_called_once_with(weather.HOME['lat'], weather.HOME['lon'])

    def test_a_new_reading_is_saved_kept_across_a_restart_and_redraws_the_lock_screen(self):
        reading = {'temp': 52, 'sky': 'CLOUDY', 'hi': 66, 'lo': 50, 'at': 1000.0}
        with self.wifi(True), patch.object(weather, 'fetch', return_value=reading):
            kyphone_os._weather_once()
        self.assertTrue(self.ps.call_args[0][0].startswith('LOCK|'))                  # redrawn at once
        kyphone_os.state['weather'] = None                                            # a restart
        kyphone_os.load_weather()
        self.assertEqual(kyphone_os.state['weather'], reading)
        with open(self.file, 'w') as f:                                               # a damaged file: no weather
            f.write('{"temp": "hot"}')
        kyphone_os.load_weather()
        self.assertIsNone(kyphone_os.state['weather'])

    def test_a_failed_reading_keeps_the_last_one(self):
        kyphone_os.state['weather'] = {'temp': 52, 'sky': 'CLOUDY', 'hi': 66, 'lo': 50, 'at': 1000.0}
        with self.wifi(True), patch.object(weather, 'fetch', return_value=None):
            self.assertFalse(kyphone_os._weather_once())
        self.assertEqual(kyphone_os.state['weather']['temp'], 52)

    def test_the_lock_command_carries_the_weather_field_and_none_without_a_reading(self):
        kyphone_os.push_lock()
        self.assertEqual(self.ps.call_args[0][0].split('|')[9], '')
        kyphone_os.state['weather'] = {'temp': 52, 'sky': 'CLOUDY', 'hi': 66, 'lo': 50, 'at': kyphone_os.time.time()}
        kyphone_os.push_lock()
        wire = self.ps.call_args[0][0]
        self.assertEqual(wire.split('|')[9], SEP.join(['52', 'CLOUDY', '66', '50', '0']))
        self.assertLessEqual(len(wire), kyphone_os.MAX_COMMAND_CHARS)

    def test_the_loop_waits_longer_after_a_reading_than_after_a_miss(self):
        naps = []

        def sleep(seconds):
            naps.append(seconds)
            if len(naps) == 2:
                kyphone_os.state['running'] = False
        results = iter([True, False])
        self.addCleanup(kyphone_os.state.__setitem__, 'running', kyphone_os.state['running'])
        kyphone_os.state['running'] = True
        with patch.object(kyphone_os, '_weather_once', lambda: next(results)), \
                patch.object(kyphone_os.time, 'sleep', sleep):
            kyphone_os.weather_loop()
        self.assertEqual(naps, [weather.EVERY, weather.RETRY])


if __name__ == '__main__':
    unittest.main()
