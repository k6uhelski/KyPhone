"""
test_power.py — turning the phone off by holding the red circle button (Kyle, 2026-12-13; the red 0 key until 0.13.0).

input_handler.HoldWatcher sends KEY_POWER once the button has been held for HOLD_SECONDS (a tap still locks);
kyphone_os asks TURN KYPHONE OFF? (opening on CANCEL) and on TURN OFF saves what is open, leaves a screen saying the
phone is off and how to turn it on, and shuts the small computer down. Nothing here shuts anything down: the command is replaced by a recorder.

    KYPHONE_DATA_DIR=$(mktemp -d) python3 -m pytest spi_bridge/tests/test_power.py -v
"""

import importlib.util
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.argv = ['test', '--sim']
for _name in ('spidev', 'gpiod', 'input_handler', 'evdev'):
    sys.modules.setdefault(_name, MagicMock())
_faked = [name for name in ('pygame', 'simulator') if name not in sys.modules]
for _name in _faked:
    sys.modules[_name] = MagicMock()
sys.path.insert(0, os.path.join(HERE, '..'))
import kyphone_os  # noqa: E402
for _name in _faked:
    if isinstance(sys.modules.get(_name), MagicMock):
        del sys.modules[_name]

# The real input_handler (the other suites put a stand-in in its place), with evdev faked.
_spec = importlib.util.spec_from_file_location('input_handler_real', os.path.join(HERE, '..', 'input_handler.py'))
input_handler = importlib.util.module_from_spec(_spec)
with patch.dict(sys.modules, {'evdev': MagicMock()}):
    _spec.loader.exec_module(input_handler)


class FakeTimer:
    """threading.Timer, but it only runs when the test says the time is up."""
    made = []

    def __init__(self, seconds, fn, args=()):
        self.seconds, self.fn, self.args, self.cancelled, self.daemon = seconds, fn, args, False, False
        FakeTimer.made.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def elapse(self):
        if not self.cancelled:
            self.fn(*self.args)


class TestHoldingTheKey(unittest.TestCase):
    def setUp(self):
        FakeTimer.made = []
        self.sent = []
        self.w = input_handler.HoldWatcher(self.sent.append, timer=FakeTimer)

    def test_held_for_three_seconds_it_sends_power_once(self):
        self.w.down('KEY_CAPSLOCK')
        self.assertEqual(FakeTimer.made[0].seconds, input_handler.HOLD_SECONDS)
        self.assertEqual(input_handler.HOLD_SECONDS, 3.0)
        self.w.down('KEY_CAPSLOCK')                                  # the keyboard repeating the press: still one timer
        self.assertEqual(len(FakeTimer.made), 1)
        FakeTimer.made[0].elapse()
        self.assertEqual(self.sent, ['KEY_POWER'])
        self.w.up('KEY_CAPSLOCK')                                    # letting go afterwards changes nothing
        self.assertEqual(self.sent, ['KEY_POWER'])

    def test_a_tap_or_a_short_hold_sends_nothing_extra(self):
        self.w.down('KEY_CAPSLOCK')
        self.w.up('KEY_CAPSLOCK')                                    # released before the time is up
        FakeTimer.made[0].elapse()
        self.assertEqual(self.sent, [])
        self.w.down('KEY_CAPSLOCK')                                  # and a new hold starts its own count
        self.assertEqual(len(FakeTimer.made), 2)

    def test_other_keys_never_count_as_a_hold(self):
        for key in ('KEY_0', 'KEY_A', 'KEY_ENTER', 'KEY_BACK'):
            self.w.down(key)
        self.assertEqual(FakeTimer.made, [])


class TestTurningOff(unittest.TestCase):
    def setUp(self):
        self.ps = patch.object(kyphone_os, 'push_screen').start()
        self.addCleanup(patch.stopall)
        self.ran, self.waiting = [], []
        patch.object(kyphone_os.subprocess, 'run', lambda cmd, **kw: self.ran.append(cmd)).start()
        patch.object(kyphone_os, '_run_async', self.waiting.append).start()
        patch.object(kyphone_os.time, 'sleep', lambda s: None).start()
        kyphone_os.state['screen'] = 'lock'

    def wire(self):
        return self.ps.call_args[0][0]

    def test_holding_asks_first_and_opens_on_cancel(self):
        kyphone_os.handle_key('KEY_POWER')
        self.assertEqual(kyphone_os.state['screen'], 'confirm')
        self.assertTrue(self.wire().startswith('CONFIRM|TURN OFF|TURN KYPHONE OFF?'))
        self.assertTrue(self.wire().endswith('|TURN OFF|CANCEL|K'))                       # CANCEL selected
        kyphone_os.handle_key('KEY_ENTER')                                                  # Enter on CANCEL
        self.assertEqual(kyphone_os.state['screen'], 'lock')
        kyphone_os.handle_key('KEY_POWER')
        kyphone_os.handle_key('KEY_ESC')                                                    # Esc cancels too
        self.assertEqual(kyphone_os.state['screen'], 'lock')
        self.assertEqual((self.ran, self.waiting), ([], []))

    def test_turn_off_says_it_is_off_then_shuts_down(self):
        with patch.object(kyphone_os, 'SIM_MODE', False):
            kyphone_os.handle_key('KEY_POWER')
            kyphone_os.handle_key('KEY_LEFT')
            kyphone_os.handle_key('KEY_ENTER')
        self.assertEqual(self.wire(), 'STUB|KYPHONE IS OFF|TO TURN IT ON, UNPLUG ITS POWER AND PLUG IT BACK IN.')
        self.assertEqual(self.ran, [])                         # not before the screen has had time to draw
        self.waiting.pop()()
        self.assertEqual(self.ran, [['systemctl', 'poweroff']])

    def test_holding_again_while_asked_changes_nothing(self):
        kyphone_os.handle_key('KEY_POWER')
        kyphone_os.handle_key('KEY_LEFT')
        kyphone_os.handle_key('KEY_POWER')
        self.assertEqual(kyphone_os.state['confirm_sel'], 'go')

    def test_a_call_is_left_alone(self):
        for screen in ('outgoing', 'incoming', 'in_call'):
            kyphone_os.state['screen'] = screen
            kyphone_os.handle_key('KEY_POWER')
            self.assertEqual(kyphone_os.state['screen'], screen)
        self.assertEqual((self.ran, self.waiting), ([], []))

    def test_the_emulator_never_shuts_the_computer_down(self):
        kyphone_os.handle_key('KEY_POWER')                     # the tests run as the emulator (--sim)
        kyphone_os.handle_key('KEY_LEFT')
        kyphone_os.handle_key('KEY_ENTER')
        self.assertTrue(self.wire().startswith('STUB|KYPHONE IS OFF'))
        self.assertEqual((self.ran, self.waiting), ([], []))


if __name__ == '__main__':
    unittest.main()
