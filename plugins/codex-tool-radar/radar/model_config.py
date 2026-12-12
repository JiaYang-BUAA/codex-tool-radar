"""Shared preferences for the dashboard and both recommendation stages."""
import os
from pathlib import Path
import re

from .state import read_json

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


def without_api_credentials():
    return {k: v for k, v in os.environ.items()
            if k.upper() not in ('TOOL_RADAR_OPENAI_API_KEY', 'OPENAI_API_KEY')}


def key_path(home):
    return Path(home) / 'tool-radar' / 'api-key.dpapi'


def key_status(home):
    source = 'saved' if key_path(home).is_file() else 'env' if api_key() else 'none'
    return {'api_key_source': source, 'api_key_configured': source != 'none'}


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
