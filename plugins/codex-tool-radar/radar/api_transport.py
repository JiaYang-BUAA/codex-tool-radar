"""OpenAI transport. Authenticate only after TLS, never replay a Responses POST."""
import http.client as http
import json
import socket
import ssl
import time
import urllib.request as proxies
from urllib.parse import urlsplit

from .model_config import ModelError

HOST = 'api.openai.com'


def proxy_route(host=HOST):
    # On Windows getproxies() can skip the registry when NO_PROXY alone is set.
    env = proxies.getproxies_environment()
    if proxies.proxy_bypass_environment(host, env) or proxies.proxy_bypass_environment(host + ':443', env):
        return 'direct', None
    value = env.get('https') or env.get('all')
    if value:
        return 'environment', value
    system = getattr(proxies, 'getproxies_registry', dict)()
    value = system.get('https')
    if value and not proxies.proxy_bypass_registry(host):
        return 'system', value
    return 'direct', None


def _connection(proxy, timeout):
    if not proxy:
        return http.HTTPSConnection(HOST, timeout=timeout)
    try:
        url = urlsplit(proxy if '://' in proxy else 'http://' + proxy)
        if (url.scheme != 'http' or not url.hostname or url.username is not None
                or url.path not in ('', '/') or url.query or url.fragment
                or any(c.isspace() or ord(c) < 32 for c in proxy)
                or url.port == 0):
            raise ValueError()
        conn = http.HTTPSConnection(url.hostname, url.port or 80, timeout=timeout)
        # CONNECT carries neither the API key nor the user's work summary.
        # HTTPSConnection checks the certificate and SNI of the tunnel target.
        conn.set_tunnel(HOST, 443)
        return conn
    except (ValueError, http.InvalidURL):
        raise ModelError('api_proxy_config') from None


def _problem(exc, proxy, phase):
    if isinstance(exc, ssl.SSLCertVerificationError):
        return 'api_certificate'
    if isinstance(exc, ssl.SSLError):
        return 'api_tls'
    if isinstance(exc, TimeoutError):
        return 'api_timeout'
    if proxy and phase == 'connect':
        return 'api_proxy'
    if isinstance(exc, socket.gaierror):
        return 'api_dns'
    return 'api_network'


def _read_events(response, sock, deadline):
    """Use only the final Responses event. Never assemble a decision from partial deltas."""
    frame, size, total = [], 0, 0
    last_timeout = None
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise ModelError('api_timeout')
        if int(left) != last_timeout:
            sock.settimeout(left)
            last_timeout = int(left)
        line = response.readline(4_000_001)
        if not line:
            raise ModelError('api_network')
        total += len(line)
        if total > 32_000_000 or len(line) > 4_000_000:
            raise ModelError('api_too_large')
        line = line.rstrip(b'\r\n')
        if line:
            if line.startswith(b'data:'):
                size += len(line)
                if size > 4_000_000:
                    raise ModelError('api_too_large')
                frame.append(line[5:].lstrip(b' '))
            continue  # event names, comments and keepalives carry no answer
        if not frame:
            continue
        data = b'\n'.join(frame)
        frame, size = [], 0
        if data == b'[DONE]':
            raise ModelError('api_incomplete')
        event = json.loads(data)
        if not isinstance(event, dict):
            raise ModelError('api_format')
        kind = event.get('type')
        if kind == 'error':
            return json.dumps({'status':'failed', 'error':event.get('error') or event}).encode()
        if kind not in ('response.completed','response.incomplete','response.failed'):
            continue
        result = event.get('response')
        if not isinstance(result,dict) or result.get('status') != kind.partition('.')[2]:
            raise ModelError('api_format')
        return json.dumps(result, ensure_ascii=False).encode()


def exchange(key, stats, *, body=None, usage=None, timeout=6, response_timeout=240):
    """Only GET /models or POST /responses. No redirects or direct fallback."""
    post = body is not None
    stats.update(route='unknown', phase='connect', attempts=0)
    try:
        route, proxy = proxy_route()
    except (ValueError, OSError):
        raise ModelError('api_proxy_config') from None
    stats['route'] = route
    if not key or not key.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in key):
        raise ModelError('invalid_key')
    for attempt in (1, 2):
        stats.update(attempts=attempt, phase='connect')
        conn = None
        try:
            conn = _connection(proxy, timeout)
            conn.connect()
            if post:
                sock = conn.sock
                sock.settimeout(response_timeout)
                deadline = time.monotonic() + response_timeout
            stats['phase'] = 'send'
            headers = {'Authorization': 'Bearer ' + key}
            if post:
                if usage:
                    usage.start()
                headers['Content-Type'] = 'application/json'
                conn.request('POST', '/v1/responses', body=body, headers=headers)
            else:
                conn.request('GET', '/v1/models', headers=headers)
            stats['phase'] = 'receive'
            if post:
                stats['response_part'] = 'headers'
            response = conn.getresponse()
            status = response.status
            if status != 200:
                stats['phase'] = 'http'
                raw = b''
                if post and status in (400, 403, 422, 429):
                    try:
                        raw = response.read(64_000)
                    except (OSError, http.HTTPException):
                        pass  # The known HTTP status still matters.
                return status, raw
            size = 4_000_000 if post else 2_000_000
            if post:
                stats['response_part'] = 'body'
                media = response.getheader('Content-Type', '')
                if isinstance(media, str) and media.partition(';')[0].strip().lower() == 'text/event-stream':
                    stats['response_part'] = 'stream'
                    try:
                        return status, _read_events(response, sock, deadline)
                    finally:
                        response.close()
            raw = response.read(size + 1)
            if len(raw) > size:
                raise ModelError('api_too_large' if post else 'api_catalog')
            return status, raw
        except (OSError, http.HTTPException) as exc:
            code = _problem(exc, proxy, stats['phase'])
            # No request bytes were sent by connect(). The catalog GET alone
            # may be repeated after a dropped connection during send/read.
            if (attempt == 2 or code == 'api_certificate'
                    or (post and stats['phase'] != 'connect')
                    or isinstance(exc, http.InvalidURL)):
                raise ModelError(code) from None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
        time.sleep(.35)


def catalog(key, stats, *, timeout=6):
    from .model_config import valid_id
    status, raw = exchange(key, stats, timeout=timeout)
    if status != 200:
        raise ModelError({401: 'invalid_key', 403: 'api_catalog_permission',
                          429: 'api_catalog_limit'}.get(status, 'api_redirect' if 300 <= status < 400
                                                       else 'api_server' if status >= 500 else 'api_catalog'))
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get('data'), list):
            models = sorted({row['id'] for row in data['data']
                             if isinstance(row, dict) and valid_id(row.get('id'))})
            if models:
                return models
    except (ValueError, RecursionError, TypeError):
        pass
    raise ModelError('api_catalog')


def check_connection(home):
    """Online, uncached metadata GET. No model invocation, cache writes or history."""
    from .model_config import api_key
    started = time.monotonic()
    stats = dict(route='unknown', attempts=0)
    try:
        key = api_key(home)
        if not key:
            raise ModelError('missing_key')
        catalog(key, stats, timeout=3)
        result = dict(ok=True, message='连接成功，密钥可读取模型列表。未调用模型。')
    except ModelError as exc:
        result = dict(ok=False, code=exc.code, message=str(exc))
    return dict(result, **stats, elapsed_ms=round((time.monotonic()-started)*1000))
