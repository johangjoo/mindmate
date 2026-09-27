"""좌우 보정은 아바타 목표에만 적용하고 수직 방향·거리·회전 제한을 보존한다."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "proactive"
sys.path.insert(0, str(ROOT))
from app.avatar.coordinates import gaze_target


class AvatarCoordinatesTests(unittest.TestCase):
    def setUp(self):
        self.settings = json.loads((ROOT / "config/avatar.json").read_text(encoding="utf-8"))["coordinates"]

    def test_reversing_horizontal_direction_preserves_height_and_distance(self):
        for center in ((.2,.3),(.8,.7)):
            normal = gaze_target(center,4/3,{**self.settings,"mirror_x":False})
            mirrored = gaze_target(center,4/3,{**self.settings,"mirror_x":True})
            self.assertAlmostEqual(normal[0],-mirrored[0])
            self.assertEqual(normal[1:],mirrored[1:])

    def test_current_display_configuration_corrects_left_and_right(self):
        left = gaze_target((.25,.5),4/3,self.settings)
        right = gaze_target((.75,.5),4/3,self.settings)
        self.assertGreater(left[0],0)
        self.assertLess(right[0],0)

    def test_center_stays_centered_and_up_stays_above_down(self):
        self.assertEqual(gaze_target((.5,.5),4/3,self.settings)[0],0)
        self.assertGreater(gaze_target((.5,.2),4/3,self.settings)[1],gaze_target((.5,.8),4/3,self.settings)[1])


if __name__ == "__main__":
    unittest.main()
