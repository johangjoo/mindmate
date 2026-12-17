"""Test the packaged window launcher without opening apps or audio devices."""
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from mindmate_app import app, launch


class LaunchTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_instance_waits_for_the_product_window(self):
        window = AsyncMock()
        with patch.object(app, 'product_environment'), patch.object(app, 'ProductWindow', return_value=window), \
                patch.object(launch, 'open_window') as open_window:
            await launch.run()
        window.start.assert_awaited_once_with(18779)
        open_window.assert_called_once_with('http://127.0.0.1:18779/')
        window.serve_window.assert_awaited_once()

    async def test_reuse_only_the_verified_product_not_another_service(self):
        for content in (b'mindmate-product-1', b'test-console'):
            window = AsyncMock()
            window.start.side_effect = OSError('in use')
            response = MagicMock()
            response.geturl.return_value = 'http://127.0.0.1:18779/product'
            response.read.return_value = content
            with patch.object(app, 'product_environment'), patch.object(app, 'ProductWindow', return_value=window), \
                    patch.object(launch.urllib.request, 'build_opener') as opener, \
                    patch.object(launch, 'open_window') as browser:
                opener.return_value.open.return_value.__enter__.return_value = response
                if content.startswith(b'mindmate'):
                    await launch.run()
                    browser.assert_called_once()
                else:
                    with self.assertRaises(OSError):
                        await launch.run()
                    browser.assert_not_called()
            window.serve_window.assert_not_called()

    async def test_no_orphan_on_failed_launch(self):
        window = AsyncMock()
        with patch.object(app, 'product_environment'), patch.object(app, 'ProductWindow', return_value=window), \
                patch.object(launch, 'open_window', side_effect=OSError('no browser')):
            with self.assertRaises(OSError):
                await launch.run()
        window.close.assert_awaited_once()

    def test_window_is_local_and_has_its_own_browser_profile(self):
        with patch.dict(launch.os.environ, {'ProgramFiles(x86)': 'Example'}), \
                patch.object(launch.Path, 'is_file', return_value=True), \
                patch.object(launch.subprocess, 'Popen') as popen:
            launch.open_window('http://127.0.0.1:18779/')
        args = popen.call_args.args[0]
        self.assertIn('--app=http://127.0.0.1:18779/', args)
        self.assertIn('--user-data-dir='+str(launch.STATE/'window'), args)
        self.assertIn('--start-maximized', args)
