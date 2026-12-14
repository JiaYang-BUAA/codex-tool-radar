"""Shared preferences for the dashboard and both recommendation stages."""
import os
from pathlib import Path
import re

from .state import read_json, atomic_json

DEFAULT_MODEL = 'gpt-6.2-sol'
MODEL_DEFAULTS = {'model_provider': 'codex', 'codex_model': DEFAULT_MODEL,
                  'api_model': DEFAULT_MODEL, 'reasoning_effort': 'high'}
EFFORTS = ('low', 'medium', 'high', 'xhigh')
PROVIDERS = ('codex', 'openai')


def validate_min_stars(value):
    if type(value) is not int or not 0 <= value <= 9_007_199_254_740_991:
        raise ValueError('Minimum stars must be a non-negative safe integer')
    return value


def valid_id(value):
    return (isinstance(value, str) and not value.lower().startswith('sk-')
            and bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,99}', value)))


def model_options(values):
    options = {k: values.get(k, v) for k, v in MODEL_DEFAULTS.items()}
    if (options['model_provider'] not in PROVIDERS or options['reasoning_effort'] not in EFFORTS
            or not valid_id(options['codex_model']) or not valid_id(options['api_model'])):
        raise ValueError('Invalid model preferences')
    return options


def visible_models(home):
    try:
        rows = read_json(Path(home)/'models_cache.json', {}, max_bytes=4_000_000).get('models')
    except (OSError, ValueError):
        rows = None
    ids = [DEFAULT_MODEL]
    if isinstance(rows, list):
        for row in rows:
            if (isinstance(row, dict) and row.get('visibility') == 'list'
                    and valid_id(row.get('slug')) and row['slug'] not in ids):
                ids.append(row['slug'])
                if len(ids) >= 100:
                    break
    return ids


def api_models(home, refresh=False):
    """Use only the active credential's catalog. Never forward provider error bodies."""
    import hashlib
    import json
    import time
    from http.client import HTTPSConnection, HTTPException

    try:
        key = api_key(home)
    except ModelError as exc:
        return {'models': [], 'error': str(exc)}
    if not key:
        return {'models': [], 'error': MESSAGES['missing_key']}
    identity = hashlib.sha256(key.encode()).hexdigest()
    path = Path(home)/'tool-radar'/'api-models.json'
    try:
        saved = read_json(path, {}, max_bytes=512_000)
    except (ValueError, OSError):
        saved = {}
    ids = saved.get('models')
    if saved.get('identity') != identity or not isinstance(ids, list) or not all(map(valid_id, ids)):
        ids = []
    age = saved.get('timestamp')
    if ids and not refresh and type(age) is int and 0 <= time.time() - age < 86400:
        return {'models': ids, 'cached': True}

    error = '暂时无法读取 API 模型，请稍后刷新。'
    try:
        connection = HTTPSConnection('api.openai.com', timeout=6)
        try:
            connection.request('GET', '/v1/models', headers={'Authorization': 'Bearer ' + key})
            response = connection.getresponse()
            if response.status != 200:
                error = {401: MESSAGES['invalid_key'], 403: '当前密钥无权读取模型列表。',
                         429: '模型列表请求过于频繁，请稍后刷新。'}.get(response.status, error)
                raise ValueError()
            body = response.read(2_000_001)
            if len(body) > 2_000_000:
                raise ValueError()
            payload = json.loads(body)
            if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
                raise ValueError()
            models = sorted({r['id'] for r in payload['data']
                             if isinstance(r, dict) and valid_id(r.get('id'))})
            if not models:
                error = '接口未返回有效模型，请检查密钥权限。'
                raise ValueError()
        finally:
            connection.close()
    except (OSError, HTTPException, ValueError, RecursionError):
        return {'models': ids, 'cached': bool(ids), 'error': error}
    try:
        atomic_json(path, {'identity': identity, 'timestamp': int(time.time()), 'models': models}, backup=False)
    except OSError:
        return {'models': models, 'warning': '列表已加载，本地缓存写入失败。'}
    return {'models': models, 'cached': False}


def without_api_credentials():
    return {k: v for k, v in os.environ.items()
            if k.upper() not in ('TOOL_RADAR_OPENAI_API_KEY', 'OPENAI_API_KEY')}


def key_path(home):
    return Path(home) / 'tool-radar' / 'api-key.dpapi'


def key_status(home):
    try:
        revision = str(key_path(home).stat().st_mtime_ns)
    except OSError:
        revision = None
    source = 'saved' if revision else 'env' if api_key() else 'none'
    return {'api_key_source': source, 'api_key_configured': source != 'none', 'catalog_revision': revision}


def api_key(home=None):
    if home is not None:
        try:
            with key_path(home).open('rb') as stream:
                data = stream.read(4097)
        except FileNotFoundError:
            pass
        except OSError:
            raise ModelError('saved_key') from None
        else:
            from .key_store import unseal
            try:
                return unseal(data)
            except (OSError, ValueError):
                raise ModelError('saved_key') from None
    return (os.environ.get('TOOL_RADAR_OPENAI_API_KEY') or os.environ.get('OPENAI_API_KEY') or '').strip()


# Only known error codes cross the subprocess boundary. Never relay provider bodies or CLI output.
MESSAGES = {
    'github_search': 'GitHub 检索失败，未取得搜索结果。请检查网络或 GitHub 请求额度后重试。已保留上次结果。',
    'github_readme': '找到了候选仓库，但没有取得可核实的说明。请稍后重试。已保留上次结果。',
    'invalid_plan': '模型未返回安全有效的检索词，本次未查询 GitHub。请重新生成。',
    'missing_key': '请在设置中选择 OpenAI API，填写 API Key 并保存。',
    'saved_key': '无法读取已保存的密钥，请在设置中重新填写 API Key。',
    'invalid_key': 'OpenAI API 身份验证失败，请检查密钥。',
    'api_model': 'OpenAI API 不接受当前请求，请检查模型权限、推理强度及结构化输出支持。',
    'api_limit': 'OpenAI API 额度不足或请求受限，请检查 API 账单和速率限制。',
    'api_failed': 'OpenAI API 未返回有效结果，请检查网络或稍后重试。',
    'codex_failed': 'Codex 分析失败，请检查 CLI 登录状态、模型权限及推理强度。',
}


class ModelError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(MESSAGES[code])
