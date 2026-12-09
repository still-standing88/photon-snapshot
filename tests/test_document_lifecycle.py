from pathlib import Path
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QMessageBox

import test_app_regressions as regressions
from test_animation_io import sample_document
from taskbar_icon import TaskbarIcon


class DocumentLifecycleTests(regressions.AppRegressionTests):
    def tearDown(self):
        for window in self.widgets:
            if hasattr(window, 'jobs'):
                window.jobs.cancel_all()
                for job in list(window.jobs.jobs):
                    job.wait(3000)
        self.app.processEvents()
        super().tearDown()

    def images(self):
        paths = [str(Path(self.directory.name) / name) for name in ('first.png', 'second.png')]
        for path, color in zip(paths, ('red', 'blue')):
            Image.new('RGB', (12, 10), color).save(path)
        return paths

    def test_close_image_clears_document_history_and_canvas(self):
        window = self.window()
        self.assertFalse(window.close_image_action.isEnabled())
        self.assertEqual(window.close_image_action.shortcut().toString(), 'Ctrl+W')
        window.editor.load_document(sample_document())
        window.editor.apply_invert()
        window.playback.start()
        self.assertTrue(window.close_image_action.isEnabled())
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Discard):
            window.close_image_action.trigger()
        self.assertIsNone(window.editor.document)
        self.assertIsNone(window.editor.state.baseline)
        self.assertIsNone(window.current_file_path)
        self.assertFalse(window.editor.is_dirty)
        self.assertFalse(window.editor.can_undo())
        self.assertFalse(window.editor.can_redo())
        self.assertFalse(window.playback.playing)
        self.assertIsNone(window.viewer.original_pixmap)
        self.assertTrue(window.viewer.image_label.pixmap().isNull())
        self.assertEqual(window.animation_panel.model.rowCount(), 0)
        self.assertFalse(window.animation_panel.isVisible())
        self.assertFalse(window.scope_row.isVisible())
        self.assertEqual(window.image_info_label.text(), '')
        self.assertFalse(window.close_image_action.isEnabled())
        self.assertFalse(window.save_action.isEnabled())
        self.assertFalse(window.undo_action.isEnabled())
        for name in ('Import Frames', 'Export Animation', 'Export Frames'):
            self.assertFalse(window.workspace_actions[name].isEnabled())
        window.load_file(self.images()[0])
        self.assertTrue(window.close_image_action.isEnabled())

    def test_close_and_replacement_preserve_edits_on_cancel_or_failed_save(self):
        window = self.window()
        first, second = self.images()
        window.load_file(first)
        window.editor.apply_invert()
        document = window.editor.document
        for operation in (window.close_image, lambda: window.load_file(second)):
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Cancel):
                operation()
            self.assertIs(window.editor.document, document)
            with (patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Save),
                  patch.object(window, 'save_file')):
                operation()
            self.assertIs(window.editor.document, document)
            self.assertEqual(window.current_file_path, first)
            self.assertTrue(window.editor.is_dirty)

    def test_save_before_closing_or_replacing_writes_edited_pixels(self):
        window = self.window()
        first, second = self.images()
        for replace in (False, True):
            window.load_file(first)
            window.editor.apply_invert()
            pixels = window.editor.current_image.current.getpixel((0, 0))
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Save):
                window.load_file(second) if replace else window.close_image()
            with Image.open(first) as saved:
                self.assertEqual(saved.getpixel((0, 0)), pixels)
            self.assertEqual(window.current_file_path, second if replace else None)
            self.assertFalse(window.editor.is_dirty)

    def test_incoming_file_reveals_window_before_prompt(self):
        window = self.window()
        first, second = self.images()
        window.load_file(first)
        window.editor.apply_invert()
        window.hide()
        threads = []

        def cancel(*args):
            threads.append(QThread.currentThread())
            self.assertTrue(window.isVisible())
            self.assertFalse(window.isMinimized())
            return QMessageBox.StandardButton.Cancel

        with patch.object(QMessageBox, 'question', side_effect=cancel):
            window.open_from_instance(second)
        self.assertEqual(threads, [self.app.thread()])
        self.assertEqual(window.current_file_path, first)
        self.assertTrue(window.editor.is_dirty)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Discard):
            window.open_from_instance(second)
        self.assertEqual(window.current_file_path, second)

    def test_activation_without_file_and_tray_restore_maximized_window(self):
        window = self.window()
        first, _ = self.images()
        window.load_file(first)
        window.showMaximized()
        window.showMinimized()
        window.open_from_instance('')
        self.app.processEvents()
        self.assertTrue(window.isVisible())
        self.assertFalse(window.isMinimized())
        self.assertTrue(window.isMaximized())
        self.assertEqual(window.current_file_path, first)
        tray = TaskbarIcon(window)
        tray.hide_window()
        tray.show_window()
        self.assertTrue(window.isVisible())
        self.assertTrue(window.isMaximized())


# Reuse the isolated Qt/database fixture without rerunning its test methods.
for _name in dir(regressions.AppRegressionTests):
    if _name.startswith('test_'):
        setattr(DocumentLifecycleTests, _name, None)
