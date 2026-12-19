"""Synthetic Web Crypto -> MCP -> Windows DPAPI -> recommendation credential tests."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from radar.model_config import api_key, key_path, ModelError
from radar.key_store import github_token_path, get_github_token
from radar.server import RadarServer
from radar.state import atomic_json


@unittest.skipUnless(os.name == 'nt' and shutil.which('node'), 'Windows and Node.js required')
class KeyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.server = RadarServer(home=self.home)
        self.addCleanup(self.server.close)
        self.start_patch(patch.dict(os.environ, {'TOOL_RADAR_OPENAI_API_KEY':'', 'OPENAI_API_KEY':''}))
        self.start_patch(patch('radar.scheduler.configure_windows_task',return_value={'registered':False}))
        self.settings = {**self.server.snapshot()['settings'], 'model_provider':'openai'}

    def start_patch(self, p):
        self.addCleanup(p.stop)
        return p.start()

    def call(self, name, **args):
        return self.server.dispatch('tools/call', {'name':name, 'arguments':args})['structuredContent']

    def encrypt(self, value, **args):
        jwk = self.call('radar_key_public', **args)['jwk']
        self.assertEqual(set(jwk), {'e','n','kty'})
        script = """
          const {jwk,value}=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
          const subtle=require('node:crypto').webcrypto.subtle;
          (async()=>{
            const k=await subtle.importKey('jwk',jwk,{name:'RSA-OAEP',hash:'SHA-256'},false,['encrypt']);
            const data=await subtle.encrypt({name:'RSA-OAEP'},k,new TextEncoder().encode(value));
            process.stdout.write(Buffer.from(data).toString('base64'));
          })();
        """
        return subprocess.check_output(['node','-e',script], text=True,timeout=15,
                                       input=json.dumps(dict(jwk=jwk,value=value)))

    def test_github_enrollment_isolated_and_single_use(self):
        token = 'github_pat_' + os.urandom(35).hex()
        openai = 'sk-test-' + os.urandom(20).hex()
        self.assertIsNone(get_github_token(self.home))
        self.assertFalse(self.server.snapshot()['github_token_saved'])
        quota = self.home/'tool-radar/github-quota.json'
        atomic_json(quota, {'auth':'anonymous'})
        payload = self.encrypt(token, purpose='github')
        other = self.encrypt(openai)
        self.assertEqual(self.call('radar_github_token', github_token_encrypted=payload),
                         {'github_token_saved':True, 'github_quota':None})
        self.assertFalse(quota.exists())
        self.assertFalse(quota.with_name(quota.name + '.bak').exists())
        self.assertEqual(get_github_token(self.home),token)
        self.assertFalse(key_path(self.home).exists())
        with self.assertRaises(ValueError):
            self.call('radar_github_token', github_token_encrypted=payload)
        self.call('radar_settings', **self.settings, api_key_encrypted=other)
        self.assertEqual(api_key(self.home), openai)
        snapshot = self.server.snapshot()
        self.assertTrue(snapshot['github_token_saved'])
        self.assertEqual(snapshot['api_key_source'], 'saved')
        for secret in (token, openai, payload, other):
            self.assertNotIn(secret, json.dumps(snapshot))
            for file in self.home.rglob('*'):
                if file.is_file():
                    self.assertNotIn(secret.encode(), file.read_bytes())
        replacement = 'ghp_' + os.urandom(18).hex()
        self.call('radar_github_token',github_token_encrypted=self.encrypt(replacement, purpose='github'))
        self.assertEqual(get_github_token(self.home),replacement)
        self.assertFalse(self.call('radar_github_token',remove_github_token=True)['github_token_saved'])
        self.assertIsNone(get_github_token(self.home))
        self.assertEqual(api_key(self.home), openai)

    def test_github_rejects_wrong_envelope_wrong_type_and_corrupt_data(self):
        token = 'ghp_' + os.urandom(18).hex()
        other = self.encrypt(token)
        with self.assertRaises(ValueError):
            self.call('radar_github_token', github_token_encrypted=other)
        with self.assertRaises(ValueError):
            self.call('radar_settings', **self.settings, api_key_encrypted=other)
        for bad in ('sk-test-not-a-github-token', 'ghp_very-short', token+' '):
            with self.assertRaises(ValueError):
                self.call('radar_github_token',github_token_encrypted=self.encrypt(bad, purpose='github'))
        self.assertFalse(github_token_path(self.home).exists())
        self.assertFalse(key_path(self.home).exists())
        path = github_token_path(self.home)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b'broken')
        with self.assertRaises((ValueError, OSError)):
            get_github_token(self.home)
        with patch('radar.key_store._dpapi', side_effect=AssertionError('Snapshot must not unseal')):
            self.assertTrue(self.server.snapshot()['github_token_saved'])

    def test_save_read_replace_delete_and_no_plaintext(self):
        key = 'sk-test-' + os.urandom(20).hex()
        payload = self.encrypt(key)
        result = self.call('radar_settings', **self.settings, api_key_encrypted=payload)
        self.assertEqual(result['api_key_source'], 'saved')
        self.assertNotIn(key, json.dumps(result))
        with self.assertRaises(ValueError):
            self.call('radar_settings', **self.settings, api_key_encrypted=payload)
        with patch.dict(os.environ, {'OPENAI_API_KEY':'environment-test'}):
            self.assertEqual(self.call('radar_snapshot')['api_key_source'],'saved')
            self.assertNotIn(key, json.dumps(self.call('radar_snapshot')))
            self.call('radar_settings', **self.settings)
            self.assertEqual(api_key(self.home), key)
            for file in self.home.rglob('*'):
                if file.is_file():
                    self.assertNotIn(key.encode(), file.read_bytes())
                    self.assertNotIn(payload.encode(), file.read_bytes())
            replacement = 'sk-test-' + os.urandom(20).hex()
            self.call('radar_settings', **self.settings, api_key_encrypted=self.encrypt(replacement))
            self.assertEqual(api_key(self.home), replacement)
            self.assertEqual(self.call('radar_settings', **self.settings, remove_api_key=True)['api_key_source'],'env')
            self.assertFalse(key_path(self.home).exists())
        self.assertFalse(self.server.snapshot()['api_key_configured'])

    def test_invalid_key_or_provider(self):
        for value in ['sk-trailing space', 'invalid']:
            with self.assertRaises(ValueError):
                self.call('radar_settings', **self.settings, api_key_encrypted=self.encrypt(value))
        with self.assertRaises(ValueError):
            self.call('radar_settings', **dict(self.settings,model_provider='codex'),
                      api_key_encrypted=self.encrypt('sk-not-real'))
        with self.assertRaises(ValueError):
            self.call('radar_settings', **self.settings, api_key='sk-not-real')
        self.assertFalse(key_path(self.home).exists())

    def test_failed_settings_write_restores_key(self):
        self.call('radar_settings', **self.settings, api_key_encrypted=self.encrypt('sk-original'))
        def fail(path, data):
            if path.name == 'settings.json':
                raise OSError('simulated failure')
            atomic_json(path, data)
        with patch('radar.scheduler.atomic_json',side_effect=fail):
            with self.assertRaises(OSError):
                self.call('radar_settings', **self.settings, remove_api_key=True)
        self.assertEqual(api_key(self.home),'sk-original')

    def test_damaged_saved_key_does_not_use_environment(self):
        path = key_path(self.home)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b'broken')
        with patch.dict(os.environ, {'OPENAI_API_KEY':'environment-test'}):
            with self.assertRaises(ModelError) as raised:
                api_key(self.home)
        self.assertEqual(raised.exception.code,'saved_key')
