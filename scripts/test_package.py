"""Exercise the Windows release in a private tree, never in the maintainer's out/."""
from hashlib import sha256
import os
import re
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

if __package__:
    from . import package
else:
    import package


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / '工具雷达 release'
        self.plugin = self.root / package.PLUGIN
        self.archive = self.root / 'out' / package.ZIP
        self.checksum = self.root / 'out' / package.CHECKSUM
        ui = ['index.html', 'app.js', 'package.json', 'package-lock.json']
        for name in package.FILES + [package.PLUGIN + 'ui/' + p for p in ui]:
            dest = self.root / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            copyfile(package.ROOT / name, dest)

    def test_reproducible_archive_and_isolated_server(self):
        (self.plugin / '.env').write_bytes(b'not for distribution')
        digest = package.package(self.root)
        data = self.archive.read_bytes()
        self.assertEqual(digest, sha256(data).hexdigest())
        self.assertEqual(self.checksum.read_bytes(), f'{digest}  {package.ZIP}\n'.encode())
        for item in package.FILES:
            os.utime(self.root / item, (1_000_000_000, 1_000_000_000))
        package.package(self.root)
        self.assertEqual(data, self.archive.read_bytes())
        target = self.root / '解压 & 安装'
        with ZipFile(self.archive) as bundle:
            self.assertIsNone(bundle.testzip())
            names = bundle.namelist()
            for name in ('install.cmd', 'check.cmd', 'update.cmd', 'uninstall.cmd',
                         'check.ps1', 'scripts/verify_runtime.py', 'scripts/launch.cmd',
                         '.agents/plugins/marketplace.json'):
                self.assertIn(package.NAME + '/' + name, names)
            self.assertFalse(any(name.endswith(('.env', 'ui/app.js')) for name in names))
            bundle.extractall(target)
        source = target / package.NAME
        version = package.verify_runtime.check_source(source)
        if os.name == 'nt':
            package.verify_runtime.probe(source / package.PLUGIN, version, portable=True)

    def test_packaged_readmes_include_their_screenshots(self):
        package.package(self.root)
        with ZipFile(self.archive) as bundle:
            prefix = package.NAME + '/'
            for document in ('README.md', 'README.en.md'):
                markdown = bundle.read(prefix + document).decode('utf-8')
                images = set(re.findall(r'!\[[^\]]*\]\((docs/images/[^)]+)\)', markdown))
                self.assertTrue(images, document)
                for image in images:
                    self.assertTrue(bundle.read(prefix + image).startswith(b'\x89PNG\r\n\x1a\n'), image)

    def test_license_and_notices_preserve_the_runtime_layout(self):
        package.package(self.root)
        with ZipFile(self.archive) as bundle:
            prefix = package.NAME + '/'
            for name in ('LICENSE', package.PLUGIN + 'THIRD_PARTY_NOTICES.txt'):
                expected = (package.ROOT / name).read_bytes()
                self.assertTrue(expected.strip())
                self.assertEqual(bundle.read(prefix + name), expected)
            runtime = prefix + package.PLUGIN
            self.assertEqual({item.removeprefix(runtime) for item in bundle.namelist()
                              if item.startswith(runtime)}, set(package.verify_runtime.RUNTIME_FILES))
        (self.root / 'LICENSE').unlink()
        with self.assertRaisesRegex(ValueError, 'LICENSE'):
            package.package(self.root)

    def test_unknown_or_missing_module(self):
        future = self.plugin / 'radar/new_feature.py'
        future.touch()
        with self.assertRaisesRegex(ValueError, 'new_feature.py'):
            package.package(self.root)
        future.unlink()
        (self.plugin / 'radar/cli.py').unlink()
        with self.assertRaisesRegex(ValueError, 'cli.py'):
            package.package(self.root)
        self.assertFalse(self.archive.exists())

    def test_reject_nonportable_or_stale_runtime(self):
        for name, before, after in (
                ('.mcp.json', b'"python"', b'"D:/dev/python.exe"'),
                ('.mcp.json', b'"cwd": "."', b'"cwd": "../"'),
                ('radar/__init__.py', b'__version__', b'old_version'),
                ('ui/app.html', b'id="version"', b'id="stale"')):
            with self.subTest(name=name, change=after):
                path = self.plugin / name
                original = path.read_bytes()
                self.assertIn(before, original)
                path.write_bytes(original.replace(before, after))
                with self.assertRaises(ValueError):
                    package.package(self.root)
                path.write_bytes(original)

    def test_preserve_release_on_write_failure(self):
        package.package(self.root)
        previous = self.archive.read_bytes(), self.checksum.read_bytes()
        (self.root / 'README.md').write_bytes(b'Updated release')
        replace = Path.replace

        def locked_checksum(path, target):
            # Windows TEMP can use a short alias while the packager resolves
            # the full path. Match the original file, independent of spelling.
            if target.name == package.CHECKSUM and target.samefile(self.checksum):
                self.assertNotEqual(previous[0], self.archive.read_bytes())
                raise PermissionError('locked checksum')
            return replace(path, target)

        with patch.object(ZipFile, 'writestr', side_effect=OSError('disk full')), self.assertRaises(OSError):
            package.package(self.root)
        self.assertEqual(previous, (self.archive.read_bytes(), self.checksum.read_bytes()))
        with patch.object(Path, 'replace', locked_checksum), self.assertRaises(PermissionError):
            package.package(self.root)
        self.assertEqual(previous, (self.archive.read_bytes(), self.checksum.read_bytes()))


if __name__ == '__main__':
    unittest.main()
