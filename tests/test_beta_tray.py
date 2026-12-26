"""No live network, screen capture, native windows or real profile."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.request

from deskmemory import __main__ as cli, config, diagnostics, privacy, tray, web
from tools import beta_desktop as beta


class BetaTray(unittest.TestCase):
    def test_source_billing_marker_is_not_packaged(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with patch.object(web.sys, "frozen", False, create=True):
                self.assertIn(b"<head data-source-run>", web.page_html(folder))
            with patch.object(web.sys, "frozen", True, create=True):
                self.assertNotIn(b"<head data-source-run>", web.page_html(folder))

    def test_cli_dispatches_before_normal_startup(self):
        with patch.object(beta, "run_beta_tray", return_value=0) as start, \
                patch.object(config, "migrate_old_name", side_effect=AssertionError):
            self.assertEqual(cli.main(["tray", "--beta"]), 0)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli.main(["tray", "--beta", "--login"])
            start.assert_called_once_with()

    def test_incomplete_checkout_stops_before_profile(self):
        with patch.object(beta, "_tray_folder", return_value=Path("unused")), \
                patch("importlib.util.find_spec", return_value=True), \
                patch.object(beta.sys, "platform", "darwin"), \
                patch.object(beta.sys, "addaudithook") as hook, \
                patch.object(beta, "check_beta", return_value=False), \
                patch.object(beta, "_start_native") as start, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(beta.run_beta_tray(), 1)
            hook.assert_called_once_with(beta.restrict_requests)
            start.assert_not_called()

    def test_isolated_tray_reopens_and_preserves_preferences(self):
        original = config.DEFAULT_RELAY
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, DESKMEMORY_HOME=tmp):
            folder = Path(tmp) / "DeskMemory-Beta"

            def run(cfg, *, beta_label):
                self.assertTrue(beta_label)
                self.assertEqual(config.default_data_dir(), folder)
                self.assertEqual(cfg.data_dir, folder)
                self.assertEqual(config.DEFAULT_RELAY, beta.BETA)
                self.assertEqual(diagnostics.DEFAULT_RELAY, beta.BETA)
                self.assertFalse(tray.autostart_by_default(folder))
                self.assertIsNone(tray.autostart_enabled())
                page = web.page_html(folder)
                self.assertIn(b"DeskMemory BETA / TEST ONLY", page)
                self.assertIn(b"<html data-beta-tray ", page)
                self.assertNotIn(b"<html data-beta-window ", page)
                ui = web.WebUI(cfg).start()
                try:
                    for window in ("", "&spare=1"):          # also the one that is made ahead of time
                        with urllib.request.urlopen(ui.url + window) as answer:
                            self.assertIn(b"DeskMemory BETA / TEST ONLY", answer.read())
                finally:
                    ui.stop()
                settings = privacy.load_settings(folder)
                self.assertEqual(settings.ai_relay_url, beta.BETA)
                self.assertEqual(settings.ai_provider, "relay")
                self.assertIs(diagnostics.choice(folder), False)
                with self.assertRaises(PermissionError):
                    beta.restrict_requests("urllib.Request", (original + "/v1/me",))
                return 0

            with patch.object(tray, "run_tray", side_effect=run):
                self.assertEqual(beta._start_native(folder), 0)
                settings = privacy.load_settings(folder)
                settings.ui_lang = "zh-Hant"
                privacy.save_settings(folder, settings)
                self.assertEqual(beta._start_native(folder), 0)
                self.assertEqual(privacy.load_settings(folder).ui_lang, "zh-Hant")
            self.assertEqual(config.DEFAULT_RELAY, original)
            self.assertEqual(config.default_data_dir(), Path(tmp))
            self.assertFalse((Path(tmp) / "settings.json").exists())

    def test_existing_unmarked_folder_is_not_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "settings.json").write_text("{}")
            with self.assertRaises(RuntimeError):
                beta._prepare_folder(p)
            self.assertFalse((p / ".beta-relay").exists())
