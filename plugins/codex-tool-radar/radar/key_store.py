"""Local API key enrollment. Windows CNG for transport, user-scoped DPAPI at rest."""
import base64
import ctypes as c
from ctypes import byref, c_void_p, c_ulong, c_wchar_p
import os
from pathlib import Path
import re
import struct

from .state import _replace


_PATTERNS = {
    'openai': rb'sk-[!-~]{1,315}',
    'github': rb'(?:ghp_|github_pat_)[a-zA-Z0-9_]{20,}',
}


def _validate(value, purpose):
    if len(value) > 318 or not re.fullmatch(_PATTERNS[purpose], value):
        raise ValueError('Invalid credential')


def _checked(status):
    if status != 0:
        raise ValueError('Windows key exchange failed')


def _b64url(data):
    return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


class _Oaep(c.Structure):
    _fields_ = [('hash', c_wchar_p), ('label', c_void_p), ('size', c_ulong)]


class Exchange:
    """Short-lived private key kept in a native handle. Only the public key leaves the process."""
    def __init__(self):
        if os.name != 'nt':
            raise OSError('Windows required')
        self.crypto = c.WinDLL('bcrypt.dll')
        self.provider = c_void_p()
        self.key = c_void_p()
        try:
            _checked(self.crypto.BCryptOpenAlgorithmProvider(byref(self.provider), 'RSA', None, 0))
            _checked(self.crypto.BCryptGenerateKeyPair(self.provider, byref(self.key), 3072, 0))
            _checked(self.crypto.BCryptFinalizeKeyPair(self.key, 0))
        except Exception:
            self.close()
            raise

    def public(self):
        size = c_ulong()
        data = c.create_string_buffer(512)
        _checked(self.crypto.BCryptExportKey(self.key, None, 'RSAPUBLICBLOB', data, len(data), byref(size), 0))
        magic, bits, exp, modulus, _, _ = struct.unpack_from('<6I', data)
        if magic != 0x31415352 or bits != 3072 or size.value != 24 + exp + modulus:
            raise ValueError('Invalid public key')
        return {'kty': 'RSA', 'n': _b64url(data[24+exp:size.value]), 'e': _b64url(data[24:24+exp])}

    def seal(self, ciphertext, *, purpose='openai'):
        if not isinstance(ciphertext, str) or len(ciphertext) != 512:
            raise ValueError('Invalid key envelope')
        encrypted = base64.b64decode(ciphertext, validate=True)
        if len(encrypted) != 384:
            raise ValueError('Invalid key envelope')
        size = c_ulong()
        buf = c.create_string_buffer(384)
        try:
            oaep = _Oaep('SHA256', None, 0)
            _checked(self.crypto.BCryptDecrypt(self.key, encrypted, len(encrypted), byref(oaep),
                                               None, 0, buf, len(buf), byref(size), 4))
            _validate(buf[:size.value], purpose)
            return _dpapi(buf, size.value, protect=True)
        finally:
            c.memset(buf, 0, len(buf))

    def close(self):
        if self.key:
            self.crypto.BCryptDestroyKey(self.key)
            self.key = None
        if self.provider:
            self.crypto.BCryptCloseAlgorithmProvider(self.provider, 0)
            self.provider = None


class _Blob(c.Structure):
    _fields_ = [('size', c_ulong), ('data', c_void_p)]


def _dpapi(buf, length, *, protect):
    if os.name != 'nt':
        raise OSError('Windows required')
    api = c.WinDLL('crypt32.dll')
    fn = api.CryptProtectData if protect else api.CryptUnprotectData
    src, dst = _Blob(length, c.addressof(buf)), _Blob()
    # CRYPTPROTECT_UI_FORBIDDEN, without CRYPTPROTECT_LOCAL_MACHINE.
    if not fn(byref(src), None, None, None, None, 1, byref(dst)):
        raise OSError('Windows data protection failed')
    try:
        return c.string_at(dst.data, dst.size)
    finally:
        c.memset(dst.data, 0, dst.size)
        c.WinDLL('kernel32.dll').LocalFree(c_void_p(dst.data))


def unseal(data, *, purpose='openai'):
    if not 0 < len(data) <= 4096:
        raise ValueError('Invalid saved key')
    value = _dpapi(c.create_string_buffer(data), len(data), protect=False)
    _validate(value, purpose)
    return value.decode('ascii')


def github_token_path(home):
    return Path(home)/'tool-radar'/'github-token.dpapi'


def get_github_token(home):
    """A damaged credential must not silently switch the user's GitHub identity."""
    try:
        with github_token_path(home).open('rb') as stream:
            data = stream.read(4097)
    except FileNotFoundError:
        return None
    return unseal(data, purpose='github')


def save_github_token(home, sealed):
    path = github_token_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    if sealed is None:
        path.unlink(missing_ok=True)
    else:
        _replace(path, sealed)
