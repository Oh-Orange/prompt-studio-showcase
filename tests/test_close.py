import threading
import unittest
from unittest.mock import Mock

from desktop import DesktopApi


class CloseTests(unittest.TestCase):
    def test_close_callback_returns_while_webview_is_waiting(self):
        entered, release = threading.Event(), threading.Event()
        api = DesktopApi(Mock())
        api._window = Mock()
        api._runtime = Mock()
        api._phase = 'ready'

        def wait_for_webview(_script):
            entered.set()
            release.wait(2)

        api._runtime.send_message.side_effect = wait_for_webview
        try:
            self.assertFalse(api.on_closing())
            self.assertTrue(entered.wait(1))
            self.assertFalse(api.on_closing())
            self.assertEqual(api._runtime.send_message.call_count, 1)
            api._window.evaluate_js.assert_not_called()
        finally:
            api.close_completed(api._close_id, False)
            release.set()

    def test_failed_close_can_be_requested_again(self):
        api = DesktopApi(Mock())
        api._close_pending = True
        api.cancel_close()
        self.assertFalse(api._close_pending)
        self.assertFalse(api._allow_close)

    def test_finish_close_does_not_wait_for_window_destruction(self):
        entered, release = threading.Event(), threading.Event()
        api = DesktopApi(Mock())
        api._window = Mock()

        def wait_for_close():
            entered.set()
            release.wait(2)

        api._window.destroy.side_effect = wait_for_close
        try:
            self.assertTrue(api.finish_close()['ok'])
            self.assertTrue(entered.wait(1))
            self.assertTrue(api.on_closing())
        finally:
            release.set()

    def test_starting_and_failed_windows_can_close_without_renderer(self):
        for phase in ('starting', 'failed'):
            api = DesktopApi(Mock())
            api._phase = phase
            api._window = Mock()
            self.assertTrue(api.on_closing())
            api._window.evaluate_js.assert_not_called()

    def test_renderer_timeout_is_bounded_by_native_event(self):
        api = DesktopApi(Mock())
        api._phase = 'ready'
        api._runtime = Mock()
        api._close_timeout = .03
        api._close_pending = True
        api._dispatch_close()
        self.assertFalse(api._close_pending)
        api._runtime.show_close_failure.assert_called_once()

    def test_late_close_acknowledgement_cannot_close_a_new_request(self):
        api = DesktopApi(Mock())
        api._close_pending = True
        api._close_id = 2
        self.assertFalse(api.close_completed(1, True)['ok'])
        self.assertFalse(api._close_event.is_set())
        self.assertTrue(api.close_completed(2, True)['ok'])

    def test_failed_initialization_cannot_be_marked_ready_later(self):
        api = DesktopApi(Mock())
        api.ui_failed('timeout')
        self.assertFalse(api.ui_ready()['ok'])
        self.assertEqual(api._phase, 'failed')


if __name__ == '__main__':
    unittest.main()
