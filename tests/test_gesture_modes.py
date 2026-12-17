import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from gesture.worker import HandControl, HandInference


class HandModeTests(unittest.TestCase):
    def test_pi_hold_override_survives_mode_change(self):
        processor = Mock()
        processor.process_rgb.return_value = {'landmarks': [1], 'stop': {'detected': True}}
        with patch.dict(os.environ, MINDMATE_GESTURE_HOLD_SECONDS='0.2'):
            hands = HandInference(lambda: processor)
        for epoch, start in ((1, 10), (2, 20)):
            stops = []
            for offset in (0, .1, .21):
                at = start + offset
                with patch('gesture.worker.time.monotonic', return_value=at):
                    stops.append(hands.process('frame', at, True, epoch)[2])
            self.assertEqual(stops, [False, False, True])
        hands.close()

    def test_invalid_hold_override_rejected(self):
        for value in ('nan', 'inf', '-1', '0', '4'):
            with patch.dict(os.environ, MINDMATE_GESTURE_HOLD_SECONDS=value):
                with self.assertRaises(ValueError):
                    HandInference(Mock())

    def test_idle_does_not_load_model_and_one_second_hold_resets_on_mode(self):
        processor=Mock()
        processor.process_rgb.return_value={'landmarks':[1],'stop':{'detected':True}}
        factory=Mock(return_value=processor)
        hands=HandInference(factory)
        for _ in range(3):
            self.assertEqual(hands.process('frame',10,False,0),(False,False,False))
        factory.assert_not_called()
        stops=[]
        for i in range(15):
            at=10+i/10
            with patch('gesture.worker.time.monotonic',return_value=at):
                stops.append(hands.process('frame',at,True,1)[2])
        self.assertEqual(stops,[False]*10+[True]+[False]*4)
        with patch('gesture.worker.time.monotonic',return_value=11.5):
            self.assertFalse(hands.process('frame',11.5,True,2)[2])
        hands.process('frame',11.6,False,3)
        processor.close.assert_called_once()
        with patch('gesture.worker.time.monotonic',return_value=12):
            self.assertFalse(hands.process('frame',12,True,4)[2])
        self.assertEqual(factory.call_count,2)
        hands.close()

    def test_stale_frames_cannot_satisfy_hold(self):
        processor=Mock()
        processor.process_rgb.return_value={'landmarks':[1],'stop':{'detected':True}}
        hands=HandInference(lambda:processor)
        with patch('gesture.worker.time.monotonic',return_value=50):
            for at in (10,10.4,10.8,11.2,11.6):
                self.assertFalse(hands.process('frame',at,True,1)[2])
        hands.close()

    def test_old_mode_commands_cannot_reenable_hands(self):
        control=HandControl()
        control.read(io.StringIO('\n'.join(json.dumps(row) for row in (
            dict(type='hands',enabled=False,mode_id=2),
            dict(type='hands',enabled=True,mode_id=1),
            dict(type='hands',enabled=True,mode_id=True),
        ))))
        self.assertEqual(control.snapshot(),(False,2))


if __name__=='__main__':unittest.main()
