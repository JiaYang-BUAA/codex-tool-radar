"""Synthetic release fixtures. No network, installer execution or user state."""
from hashlib import sha256
from io import BytesIO
import json
import os
import stat
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.request import Request
from zipfile import ZipFile, ZipInfo

from radar import releases as r


VERSION = '1.2.3'
PREFIX = r.NAME+'/plugins/'+r.NAME+'/'


def bundle(*, extra=None, replace=None):
    files = {PREFIX+n:b'test' for n in r.REQUIRED}
    files[r.NAME+'/.agents/plugins/marketplace.json'] = json.dumps({
        'name':'jiayang-tool-radar', 'plugins':[{'name':r.NAME,'source':{
            'source':'local', 'path':'./plugins/'+r.NAME}}]})
    files[PREFIX+'.codex-plugin/plugin.json'] = json.dumps({
        'name':r.NAME,'version':VERSION,'skills':'./skills/','mcpServers':'./.mcp.json'})
    files[PREFIX+'.mcp.json'] = json.dumps({'mcpServers':{'tool-radar':{
        'command':'python','cwd':'.','args':['-I','-S','-B','-X','utf8','./scripts/server.py']}}})
    files[PREFIX+'radar/__init__.py']='__version__ = "1.2.3"'
    files[PREFIX+'ui/app.html']='<span id="version">工具雷达 1.2.3</span>'
    files[r.NAME+'/update.cmd']=b'never execute'
    files.update(replace or {})
    data = BytesIO()
    with ZipFile(data, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
        if extra is not None:
            z.writestr(extra,b'not allowed')
    return data.getvalue()


class ReleaseTests(TestCase):
    def setUp(self):
        self.read = self.enterContext(patch.object(r,'_read'))
        self.info = dict(draft=False,prerelease=False,tag_name='v'+VERSION,assets=[])

    def test_only_latest_stable(self):
        self.read.return_value=json.dumps(self.info)
        self.assertEqual(r.latest(),dict(version=VERSION,digest=None,size=0))
        self.read.assert_called_with('https://api.github.com/repos/JiaYang-BUAA/codex-tool-radar/releases/latest',1_000_000)
        self.info['assets']=[dict(name=r.ARCHIVE,size=12)]
        self.read.return_value=json.dumps(self.info)
        self.assertIsNone(r.latest()['digest'])
        for change in (dict(draft=True),dict(prerelease=True),dict(tag_name='v1.0.1-alpha'),
                       dict(tag_name='1.2.3'),dict(tag_name='v1.2.3/../a'),dict(tag_name='v1.02.3')):
            self.read.return_value=json.dumps(self.info|change)
            with self.subTest(change=change),self.assertRaisesRegex(r.ReleaseError,'unavailable'):
                r.latest()

    def verify(self, raw, *, size=None, digest=None, sums=None):
        checksum = sha256(raw).hexdigest()
        self.read.side_effect=[sums or (checksum+'  '+r.ARCHIVE+'\n').encode(),raw]
        return r.download(dict(version=VERSION,size=size or len(raw),digest=digest or 'sha256:'+checksum))

    def test_existing_client_only_for_release_metadata_and_no_fallback(self):
        client=Mock()
        client.get.return_value=self.info
        self.assertEqual(r.latest(client)['version'],VERSION)
        client.get.assert_called_once_with('/repos/JiaYang-BUAA/codex-tool-radar/releases/latest')
        client.get.side_effect=r.GitHubError('private diagnostic','github_auth')
        with self.assertRaisesRegex(r.ReleaseError,'^network$'):
            r.latest(client)
        self.read.assert_not_called()

    def test_download_only_returns_plugin_files(self):
        raw=bundle()
        asset=dict(name=r.ARCHIVE,size=len(raw),digest='sha256:'+sha256(raw).hexdigest(),
                   browser_download_url='https://not-the-official-release.invalid/')
        self.read.return_value=json.dumps(self.info|dict(assets=[asset]))
        release=r.latest()
        self.assertEqual(release,dict(version=VERSION,size=len(raw),digest=asset['digest']))
        self.assertEqual(set(self.verify(raw)),r.REQUIRED)
        self.assertEqual([call.args[0] for call in self.read.call_args_list[1:]],
                         [r.ASSETS+VERSION+'/'+name for name in ('SHA256SUMS.txt',r.ARCHIVE)])

    def test_invalid_size_or_checksum(self):
        raw=bundle()
        for kw in (dict(size=len(raw)+1),dict(size=r.MAX_ZIP+1),dict(digest='sha256:'+'0'*64),
                   dict(sums=b'bad checksum'),dict(sums=b'bad name')):
            with self.subTest(kw=kw),self.assertRaisesRegex(r.ReleaseError,'integrity'):
                self.verify(raw,**kw)
        self.read.reset_mock()
        with self.assertRaises(r.ReleaseError):
            r.download(dict(version='../../foo',digest=None,size=1))
        self.read.assert_not_called()

    def test_unsafe_archives(self):
        link=ZipInfo(PREFIX+'radar/new.py')
        link.external_attr=(stat.S_IFLNK|0o777)<<16
        for path in (link, PREFIX+'radar/../../evil', PREFIX+'radar/.', PREFIX+'radar/AUX.py',
                     PREFIX+'radar/server.PY',PREFIX+'extra.cmd',
                     '/other', r.NAME+'/docs/C:evil',r.NAME+'/../escape'):
            with self.subTest(path=path),self.assertRaisesRegex(r.ReleaseError,'integrity'):
                self.verify(bundle(extra=path))
        for filename in ('radar/__init__.py','ui/app.html','.mcp.json','.codex-plugin/plugin.json'):
            with self.subTest(filename=filename),self.assertRaisesRegex(r.ReleaseError,'integrity'):
                self.verify(bundle(replace={PREFIX+filename:b'{}'}))
        with self.assertRaisesRegex(r.ReleaseError,'integrity'):
            self.verify(b'not a ZIP')
        # ZipInfo normalizes backslashes on Windows when writing a fixture.
        with self.assertRaisesRegex(r.ReleaseError,'integrity'):
            self.verify(bundle(extra=PREFIX+'radar/bad.py').replace(b'radar/bad.py',b'radar\\bad.py'))

    def test_only_github_cdn_redirects(self):
        redirect=r._AssetRedirects()
        origin=Request(r.ASSETS+VERSION+'/'+r.ARCHIVE)
        cdn='https://release-assets.githubusercontent.com/abc'
        self.assertEqual(redirect.redirect_request(origin,None,302,'',{},cdn).full_url,cdn)
        for dest in ('http://release-assets.githubusercontent.com/abc',cdn.replace('.com/','.com.fake/'),
                     'https://github.com@localhost/private','https://api.github.com/other'):
            with self.assertRaisesRegex(r.ReleaseError,'integrity'):
                redirect.redirect_request(origin,None,302,'',{},dest)
        with self.assertRaises(r.ReleaseError):
            redirect.redirect_request(Request(r.LATEST),None,302,'',{},cdn)


class TransportTests(TestCase):
    def test_anonymous_read_and_limits(self):
        with (patch.dict(os.environ,{'GITHUB_TOKEN':'credential','GH_TOKEN':'credential'}),
              patch.object(r,'proxy_route',return_value=('direct',None)),patch.object(r,'build_opener') as build):
            open_request=build.return_value.open
            response=open_request.return_value.__enter__.return_value
            response.status=200
            response.read.return_value=b'{}'
            self.assertEqual(r._read(r.LATEST,2),b'{}')
            self.assertFalse(open_request.call_args.args[0].has_header('Authorization'))
            with self.assertRaisesRegex(r.ReleaseError,'integrity'):
                r._read(r.LATEST,1)
            open_request.side_effect=TimeoutError()
            with self.assertRaisesRegex(r.ReleaseError,'network'):
                r._read(r.LATEST,200)
