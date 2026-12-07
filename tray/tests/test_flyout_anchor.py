"""The flyout is attached to the taskbar on the icon's monitor, in screen pixels."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import flyout_anchor as anchor


class TaskbarEdge(unittest.TestCase):
    def test_uses_real_taskbar_on_all_four_sides_with_negative_coordinates(self):
        monitor = (-1920, -900, 0, 180)
        icon = (-130, -200, -100, -170)
        for bar, expected in [
            ((-1920, 140, 0, 180), ("bottom", 140)),
            ((-1920, -900, 0, -860), ("top", -860)),
            ((-1920, -900, -1880, 180), ("left", -1880)),
            ((-40, -900, 0, 180), ("right", -40)),
        ]:
            with self.subTest(bar=bar):
                self.assertEqual(anchor._dock(icon, monitor, monitor, bar), expected)

    def test_auto_hidden_and_overflow_positions(self):
        monitor = (0, 0, 1920, 1080)
        overflow_icon = (1820, 880, 1850, 910)
        self.assertEqual(anchor._dock(overflow_icon, monitor, monitor, (0, 1078, 1920, 1126)),
                         ("bottom", 1078))
        self.assertEqual(anchor._dock(overflow_icon, monitor, (0, 0, 1920, 1032), None),
                         ("bottom", 1032))
        self.assertEqual(anchor._dock((1850, 5, 1860, 15), monitor, monitor, None),
                         ("top", 0))

    def test_unavailable_icon_uses_click_monitor_and_its_taskbar_dpi(self):
        def cursor(out):
            out._obj.x, out._obj.y = -225, -35
            return True

        def monitor_from_rect(rect, flags):
            self.assertEqual(anchor._rect(rect._obj), (-225, -35, -224, -34))
            return 123

        def monitor_info(handle, out):
            self.assertEqual(handle, 123)
            out._obj.monitor = anchor.wt.RECT(-1600, -900, 0, 0)
            out._obj.work = anchor.wt.RECT(-1600, -900, 0, -60)
            return True

        def bar_rect(handle, out):
            self.assertEqual(handle, 345)
            out._obj.left, out._obj.top, out._obj.right, out._obj.bottom = -1600, -60, 0, 0
            return True

        ui = Mock()
        ui.GetCursorPos.side_effect = cursor
        ui.MonitorFromRect.side_effect = monitor_from_rect
        ui.GetMonitorInfoW.side_effect = monitor_info
        ui.GetWindowRect.side_effect = bar_rect
        ui.GetDpiForWindow.return_value = 144
        with (patch.object(anchor.shell32, "Shell_NotifyIconGetRect", return_value=-1),
              patch.object(anchor, "user32", ui),
              patch.object(anchor, "_taskbar", return_value=345)):
            pos = anchor.get_anchor(789)
        ui.GetDpiForWindow.assert_called_once_with(345)
        self.assertEqual(pos, anchor.Anchor((-225, -35, -224, -34), (-1600, -900, 0, 0),
                                           (-1600, -900, 0, -60), "bottom", -60, 144))
