"""Guard rails for installer state transitions. No real Codex profile or network."""
from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from . import verify_runtime as installer
else:
    import verify_runtime as installer


@unittest.skipUnless(os.name == 'nt', 'Windows installation manager')
class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home)))
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.object(installer, 'find_cli', return_value='codex.exe'))
        self.enterContext(patch.object(installer, 'command'))
        self.cli = self.enterContext(patch.object(installer, 'plugin'))
        self.cli.return_value = {'installed': []}
        self.probe = self.enterContext(patch.object(installer, 'probe'))

    def test_check_is_read_only(self):
        installer.manage('Check')
        self.probe.assert_called_once()
        self.assertFalse(list(self.home.iterdir()))
        self.assertTrue(all(c.args[1] == 'list' for c in self.cli.call_args_list))
        with self.assertRaises(installer.InstallError):
            installer.manage('Check', github=True)
        self.assertTrue(all(c.args[1] == 'list' for c in self.cli.call_args_list))

    def test_no_silent_downgrade_or_source_change(self):
        # The installed fixture must remain newer when the real package is bumped.
        major, minor, patch_number = installer.numeric_version(installer.check_source(installer.ROOT))
        newer = f'{major}.{minor}.{patch_number + 1}'
        current = {'enabled':True, 'name':installer.NAME, 'version':newer,
                   'marketplaceSource':{'sourceType':'local','source':str(self.home/'tool-radar-source')}}
        for root, error in ((self.home/'tool-radar-source','降级'), (self.home/'user project','本地来源')):
            current['marketplaceSource']['source'] = str(root)
            with self.subTest(root=root), patch.object(installer,'installed',side_effect=[current,None,None]):
                with self.assertRaisesRegex(installer.InstallError, error):
                    installer.manage('Update')
        self.cli.assert_not_called()
        self.assertFalse(list(self.home.iterdir()))

    def test_protect_unmanaged_directory(self):
        source = self.home/'tool-radar-source'
        source.mkdir()
        note = source/'personal.txt'
        note.write_bytes(b'personal')
        with self.assertRaisesRegex(installer.InstallError, '不属于'):
            with installer.stage(self.home, '0.9.6'):
                self.fail('unmanaged directory changed')
        self.assertEqual(list(source.iterdir()), [note])
        self.assertEqual(note.read_bytes(), b'personal')

    def test_preserve_previous_source_on_failure(self):
        version = installer.check_source(installer.ROOT)
        with installer.stage(self.home, version) as source:
            previous = source/'plugins'/installer.NAME/'ui/app.html'
            previous.write_bytes(b'old version')
        with self.assertRaisesRegex(RuntimeError, 'locked'):
            with installer.stage(self.home, version):
                self.assertNotEqual(previous.read_bytes(), b'old version')
                raise RuntimeError('locked')
        self.assertEqual(previous.read_bytes(), b'old version')

    def test_no_duplicate_legacy_source(self):
        with patch.object(installer,'installed',side_effect=[None,{'enabled':True}]):
            with self.assertRaisesRegex(installer.InstallError, 'jiayang-local'):
                installer.manage('Install')
        self.cli.assert_not_called()

    def test_invalid_git_interpreter_does_not_register(self):
        with patch.object(installer,'require_path_python',side_effect=installer.InstallError('python')):
            with self.assertRaisesRegex(installer.InstallError,'python'):
                installer.manage('Install', github=True)
        self.assertTrue(all(c.args[1]=='list' for c in self.cli.call_args_list))


if __name__ == '__main__':
    unittest.main()
