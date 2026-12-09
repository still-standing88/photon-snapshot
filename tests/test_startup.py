"""Exercise the real entry point in isolated Qt processes and databases."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

STARTUP_CHECK = r'''
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

available = sys.argv[1] == 'True'
with_file = len(sys.argv) > 2 and sys.argv[2] == 'True'
sys.argv = ['photon']
import app as photon_app
import app_init
from app_db import base_database, db
from app_config.prefs import prefs
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

original_create = app_init.create_main_window
guard = MagicMock()
guard.is_primary_instance.return_value = True
guard.start_or_forward.return_value = True
guard_patch = patch.object(photon_app, 'LocalAppGuard', return_value=guard)
errors = []
reviewed = []

def create_window(splash=None):
    window = original_create(splash)
    prefs['start_minimized_to_tray'] = True
    def check():
        try:
            assert window.isVisible() == (with_file or not available)
            if with_file:
                assert window.current_file_path == str(image_path)
            assert not splash.isVisible()
            reviewed.append(True)
        except Exception as exc:
            errors.append(exc)
        finally:
            QApplication.instance().quit()
    QTimer.singleShot(50, check)
    return window

with tempfile.TemporaryDirectory() as directory:
    from PIL import Image
    image_path = Path(directory) / 'startup.png'
    if with_file:
        Image.new('RGB', (12, 10), 'red').save(image_path)
        sys.argv.append(str(image_path))
    with patch.object(base_database, 'get_database_path', return_value=str(Path(directory) / 'app.db')), \
         guard_patch, \
         patch.object(photon_app.TaskbarIcon, 'show', return_value=available), \
         patch.object(app_init, 'prefs_check_updates_on_startup', return_value=False), \
         patch.object(app_init, 'create_main_window', side_effect=create_window):
        try:
            photon_app.main()
        except SystemExit as result:
            assert result.code == 0
        assert reviewed and not errors, errors
        assert not db._initialized
        guard.release.assert_called_once()
'''

INSTANCE_CHECK = r'''
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from unittest.mock import patch

import app as photon_app
import app_init
from app_db import base_database
from app_config.prefs import prefs
from PIL import Image
from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

name = 'photon-test-' + uuid.uuid4().hex
original_guard = photon_app.LocalAppGuard
original_create = app_init.create_main_window
errors = []
reviewed = []

secondary = """
import sys
from unittest.mock import patch
import app
name, path = sys.argv[1:]
original_guard = app.LocalAppGuard
sys.argv = ['photon'] + ([path] if path else [])
with patch.object(app, 'LocalAppGuard', side_effect=lambda handle: original_guard(name)):
    app.main()
"""

def create_window(splash=None):
    window = original_create(splash)
    prefs['start_minimized_to_tray'] = True
    stage = 0

    def request():
        nonlocal stage
        try:
            if stage == 0:
                assert not window.isVisible()
                path = ''
            elif stage == 1:
                assert window.isVisible() and not window.isMinimized()
                window.load_file(str(first))
                window.editor.apply_invert()
                window.hide()
                path = str(second)
            else:
                assert window.isVisible() and not window.isMinimized()
                assert window.current_file_path == str(first)
                assert window.editor.is_dirty
                assert reviewed == [True]
                window.editor.mark_saved()
                QApplication.instance().quit()
                return
            child = subprocess.Popen([sys.executable, '-c', secondary, name, path],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            deadline = time.monotonic() + 10
            # Keep the primary event loop alive while the secondary writes
            # to the Windows named pipe.
            while child.poll() is None and time.monotonic() < deadline:
                QApplication.processEvents()
                time.sleep(.01)
            if child.poll() is None:
                child.kill()
            stdout, stderr = child.communicate(timeout=2)
            assert child.returncode == 0, stdout + stderr
            stage += 1
            QTimer.singleShot(200, request)
        except Exception as exc:
            import traceback
            errors.append(traceback.format_exc())
            window.editor.mark_saved()
            QApplication.instance().quit()

    def cancel(*args):
        assert QThread.currentThread() == QApplication.instance().thread()
        assert window.isVisible()
        reviewed.append(True)
        return QMessageBox.StandardButton.Cancel

    window._question_patch = patch.object(QMessageBox, 'question', side_effect=cancel)
    window._question_patch.start()
    QTimer.singleShot(100, request)
    return window

with tempfile.TemporaryDirectory() as directory:
    first, second = (Path(directory) / filename for filename in ('first.png', 'second.png'))
    for path in (first, second):
        Image.new('RGB', (12, 10), 'red').save(path)
    sys.argv = ['photon']
    with patch.object(base_database, 'get_database_path', return_value=str(Path(directory) / 'app.db')), \
         patch.object(photon_app, 'LocalAppGuard', side_effect=lambda handle: original_guard(name)), \
         patch.object(photon_app.TaskbarIcon, 'show', return_value=True), \
         patch.object(app_init, 'prefs_check_updates_on_startup', return_value=False), \
         patch.object(app_init, 'create_main_window', side_effect=create_window):
        try:
            photon_app.main()
        except SystemExit as result:
            assert result.code == 0
        assert reviewed and not errors, errors
'''


class StartupTests(unittest.TestCase):
    def test_secondary_reveals_window_and_forwards_file_on_gui_thread(self):
        root = Path(__file__).resolve().parents[1]
        environment = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=str(root / 'src'))
        result = subprocess.run([sys.executable, '-c', INSTANCE_CHECK],
                                cwd=root, env=environment, capture_output=True, text=True, timeout=35)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_start_minimized_with_and_without_a_tray(self):
        root = Path(__file__).resolve().parents[1]
        environment = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=str(root / 'src'))
        for available in (True, False):
            for with_file in (True, False):
                with self.subTest(tray_available=available, with_file=with_file):
                    result = subprocess.run(
                        [sys.executable, '-c', STARTUP_CHECK, str(available), str(with_file)],
                        cwd=root, env=environment, capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_secondary_forwards_file_and_focus_requests(self):
        import tempfile
        from unittest.mock import patch

        from PySide6.QtCore import QCoreApplication, QTimer

        root = Path(__file__).resolve().parents[1]
        script = """
import sys
from PySide6.QtCore import QCoreApplication
from local_app_guard import LocalAppGuard

app = QCoreApplication([])
guard = LocalAppGuard("photon-test")
assert not guard.start_or_forward(sys.argv[1] or None)
"""
        with tempfile.TemporaryDirectory() as runtime, patch.dict(os.environ, XDG_RUNTIME_DIR=runtime):
            sys.path.insert(0, str(root / 'src'))
            try:
                from local_app_guard import LocalAppGuard
            finally:
                sys.path.pop(0)

            app = QCoreApplication.instance() or QCoreApplication([])
            primary = LocalAppGuard('photon-test')
            self.assertTrue(primary.start_or_forward(None))
            try:
                path = str(Path(runtime) / 'Unicode é image.png')
                environment = dict(os.environ, PYTHONPATH=str(root / 'src'))
                for argument in (path, ''):
                    import time
                    child = subprocess.Popen([sys.executable, '-c', script, argument],
                                             env=environment, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, text=True)
                    deadline = time.monotonic() + 5
                    while child.poll() is None and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(.01)
                    if child.poll() is None:
                        child.kill()
                    stdout, stderr = child.communicate(timeout=2)
                    self.assertEqual(child.returncode, 0, stdout + stderr)

                received = []

                def handle_request(request):
                    received.append(request)
                    if len(received) == 2:
                        app.quit()

                primary.set_handler(handle_request)
                timeout = QTimer()
                timeout.setSingleShot(True)
                timeout.timeout.connect(app.quit)
                timeout.start(1000)
                app.exec()
                self.assertEqual(received, [path, ''])
            finally:
                primary.release()


if __name__ == '__main__':
    unittest.main()
