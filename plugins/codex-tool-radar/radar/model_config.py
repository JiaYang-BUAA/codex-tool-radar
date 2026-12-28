"""Shared preferences for the dashboard and both recommendation stages."""
import os
from pathlib import Path
import re

from .state import read_json, atomic_json

# Three extended model calls, GitHub verification, quota wait and startup.
RUN_TIMEOUT = 28 * 60
DEFAULT_MODEL = 'gpt-6.2-sol'
MODEL_DEFAULTS = {'model_provider': 'codex', 'codex_model': DEFAULT_MODEL,
                  'api_model': DEFAULT_MODEL, 'reasoning_effort': 'high'}
STANDARD = ('low', 'medium', 'high', 'xhigh')
EXTENDED = (*STANDARD, 'max')
FIXED = ('none', 'minimal', *EXTENDED)
EFFORTS = ('default', *FIXED)
PROVIDERS = ('codex', 'openai')
PLANNING_FIELDS = {
    'codex': ('codex_planning_model', 'codex_planning_effort'),
    'openai': ('api_planning_model', 'api_planning_effort'),
}

# /v1/models lists IDs, not Responses API reasoning capabilities. Keep this
# table independent of Codex CLI's cache. "default" omits the parameter.
# https://developers.openai.com/api/docs/guides/reasoning
API_EFFORTS = {
    **dict.fromkeys(('gpt-6.3-astra', 'gpt-6.2-astra', 'gpt-6.2-sol', 'gpt-6.1-sol',
                     'gpt-6-astra'), EXTENDED),
    **dict.fromkeys(('gpt-6.1-terra', 'gpt-6-sol', 'gpt-6-luna', 'gpt-5.6', 'gpt-5.6-sol',
                     'gpt-5.6-terra', 'gpt-5.6-luna'), ('none', *EXTENDED)),
    **dict.fromkeys(('gpt-5.5', 'gpt-5.4', 'gpt-5.4-mini', 'gpt-5.4-nano', 'gpt-5.2'),
                    ('none', *STANDARD)),
    **dict.fromkeys(('gpt-5.5-pro', 'gpt-5.4-pro', 'gpt-5.2-pro'), ('medium', 'high', 'xhigh')),
    'gpt-5.3-codex': STANDARD,
    'gpt-5.1': ('none', 'low', 'medium', 'high'),
    'gpt-5': ('minimal', 'low', 'medium', 'high'),
    **dict.fromkeys(('gpt-4.1', 'gpt-4.1-mini', 'gpt-4.1-nano', 'gpt-4o', 'gpt-4o-mini'),
                    ('default',)),
}


def validate_min_stars(value):
    if type(value) is not int or not 0 <= value <= 9_007_199_254_740_991:
        raise ValueError('Minimum stars must be a non-negative safe integer')
    return value


def valid_id(value):
    return (isinstance(value, str) and not re.match(r'(?:sk-|gh[pousr]_|github_pat_)', value, re.I)
            and bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,99}', value)))


def model_options(values, home, *, strict=True, catalog=None):
    options = {k: values.get(k, v) for k, v in MODEL_DEFAULTS.items()}
    if (options['model_provider'] not in PROVIDERS or options['reasoning_effort'] not in EFFORTS
            or not valid_id(options['codex_model']) or not valid_id(options['api_model'])):
        raise ValueError('Invalid model preferences')
    if options['model_provider'] == 'openai':
        model = re.sub(r'-[0-9]{4}-[0-9]{2}-[0-9]{2}$', '', options['api_model'])
        levels = API_EFFORTS.get(model, STANDARD)
    else:
        if catalog is None:
            catalog = codex_catalog(home)
        # A fresh account may not offer the preferred model. An explicit ID
        # (including a custom one) must survive an incomplete or changed cache.
        if 'codex_model' not in values and DEFAULT_MODEL not in catalog and catalog:
            options['codex_model'] = next(iter(catalog))
        levels = catalog.get(options['codex_model'], STANDARD)
        if 'codex_model' not in values and 'reasoning_effort' not in values:
            strict = False
    effort = options['reasoning_effort']
    if effort not in levels:
        if strict:
            raise ValueError('Unsupported reasoning effort for this model')
        # Old settings or a changed catalog must not make the dashboard unreadable.
        target = 'high' if effort == 'default' else effort
        options['reasoning_effort'] = next((v for v in reversed(levels)
                                             if EFFORTS.index(v) <= EFFORTS.index(target)), levels[0])
    return options


def planning_overrides(values, home, *, strict=True, catalog=None):
    """Only persist explicit pairs. Empty pairs clear the override for that provider."""
    result = {}
    for provider, (model_key, effort_key) in PLANNING_FIELDS.items():
        if model_key not in values and effort_key not in values:
            continue
        model, effort = values.get(model_key), values.get(effort_key)
        if model == '' and effort == '':
            continue
        if not valid_id(model) or effort not in EFFORTS:
            if strict:
                raise ValueError('Invalid planning model or effort')
            continue
        key = 'api_model' if provider == 'openai' else 'codex_model'
        checked = model_options({'model_provider':provider, key:model, 'reasoning_effort':effort},
                                home, strict=strict, catalog=catalog)
        result.update({model_key:model, effort_key:checked['reasoning_effort']})
    return result


def planning_options(settings, home):
    """Use the active provider only. Legacy settings follow its primary selection."""
    settings = settings or {}
    provider = settings.get('model_provider', MODEL_DEFAULTS['model_provider'])
    if provider not in PROVIDERS:
        raise ValueError('Invalid model provider')
    model_key, effort_key = PLANNING_FIELDS[provider]
    pair = planning_overrides({k:settings[k] for k in (model_key, effort_key) if k in settings}, home)
    if pair:
        return pair[model_key], pair[effort_key]
    primary = model_options(settings, home)
    return primary['api_model' if provider == 'openai' else 'codex_model'], primary['reasoning_effort']


def codex_catalog(home):
    try:
        rows = read_json(Path(home)/'models_cache.json', {}, max_bytes=4_000_000).get('models')
    except (OSError, ValueError):
        rows = None
    catalog = {}
    if isinstance(rows, list):
        for row in rows:
            if (isinstance(row, dict) and row.get('visibility') == 'list'
                    and valid_id(row.get('slug'))):
                # The isolated CLI job disables delegation and persistent execution.
                raw = row.get('supported_reasoning_levels')
                raw = raw if isinstance(raw, list) else []
                declared = {item['effort'] for item in raw if isinstance(item, dict)
                            and isinstance(item.get('effort'), str)}
                catalog[row['slug']] = tuple(v for v in FIXED if v in declared) or STANDARD
                if len(catalog) >= 100:
                    break
    return catalog or {DEFAULT_MODEL: STANDARD}


def api_models(home, refresh=False):
    """Use only the active credential's catalog. Never forward provider error bodies."""
    import hashlib
    import time
    from .api_transport import catalog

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

    try:
        models = catalog(key, {})
    except ModelError as exc:
        return {'models': ids, 'cached': bool(ids), 'error': str(exc)}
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
    'github_rate_limit': 'GitHub 请求额度已用完或正在限流。请在「调用记录」查看恢复时间，稍后继续。',
    'github_auth': 'GitHub 身份验证失败，请检查已保存的 GitHub Token 或 GitHub CLI 登录状态。',
    'github_preflight': '无法确认 GitHub 可用额度，本轮未调用模型。请检查网络并在「调用记录」刷新额度。',
    'github_search': '未取得 GitHub 搜索结果，请检查网络或 GitHub 请求额度后重试。',
    'github_readme': '找到了候选仓库，但没有取得可核实的说明。请稍后重试。',
    'invalid_plan': '模型未返回安全有效的检索词，本次未查询 GitHub。请重新生成。',
    'invalid_selection': '模型筛选结果格式有误或引用了未核实项目，已停止采用该结果。',
    'batch_expired': '没有可用的候选池，或分析设置已变化。请先生成推荐。',
    'batch_filtered': '剩余候选已不符合当前条件，请重新生成推荐。',
    'resume_invalid': '上次进度已失效或设置已变化，请重新生成推荐。',
    'resume_filtered': '上次保存的候选已不符合条件。已保留上次成功推荐，请重新生成。',
    'diagnosis_timeout': '本次诊断等待超过 10 分钟，已停止等待。请先查看调用记录。',
    'diagnosis_failed': '效率诊断未能完成，请检查本地记录和服务状态。',
    'invalid_diagnosis': '模型返回的建议缺少有效的操作依据，未采用本次结果。请检查调用记录。',
    'diagnosis_history': '无法完整读取诊断所需的本地记录，请稍后重试。本次未调用模型。',
    'run_timeout': f'本次推荐超过 {RUN_TIMEOUT // 60} 分钟，已停止等待。',
    'codex_timeout': 'Codex 分析超时，请稍后重试或降低推理强度。',
    'missing_key': '请在设置中选择 OpenAI API，填写 API Key 并保存。',
    'saved_key': '无法读取已保存的密钥，请在设置中重新填写 API Key。',
    'invalid_key': 'OpenAI API 身份验证失败，请检查密钥。',
    'api_permission': 'OpenAI API 拒绝访问，请检查项目权限和服务可用区域。',
    'api_model': 'OpenAI API 不接受当前模型或参数，请检查模型 ID、推理强度及结构化输出支持。',
    'api_input_limit': '请求内容超出模型限制，请缩短工作分析范围或选择更大上下文的模型。',
    'api_limit': 'OpenAI API 限制了请求（429），请检查账户额度和请求频率。',
    'api_rate_limit': 'OpenAI API 请求过于频繁，请稍后重试。',
    'api_quota': 'OpenAI API 额度不足或已达使用上限，请检查余额及组织、项目和密钥的限额。',
    'api_dns': '无法解析 OpenAI API 域名，请检查网络和 DNS 设置。',
    'api_proxy_config': '代理配置不可用。请使用无需身份验证的 HTTP 代理地址，支持 HTTPS 隧道。',
    'api_proxy': '无法通过代理建立连接，请确认代理正在运行并允许访问 OpenAI API。',
    'api_certificate': 'OpenAI API 证书验证失败，请检查系统时间和证书信任设置。',
    'api_catalog': '未读取到有效的模型列表，请检查密钥权限或稍后重试。',
    'api_catalog_permission': '当前密钥无权读取模型列表。',
    'api_catalog_limit': '模型列表请求过于频繁，请稍后刷新。',
    'run_failed': '推荐任务中断，请检查本机服务和文件访问权限。',
    'save_failed': '本地保存未完成，请检查磁盘空间和文件访问权限。',
    'api_tls': '与 OpenAI API 的安全连接失败，请检查系统时间、证书和代理设置。',
    'api_network': '无法连接 OpenAI API 或连接已中断，请检查网络后重试。',
    'api_timeout': '等待 OpenAI API 响应超时，请稍后重试或降低推理强度。',
    'api_server': 'OpenAI API 服务暂时异常，请稍后重试。',
    'api_redirect': 'OpenAI API 请求遇到重定向，已停止请求，请检查网络或代理。',
    'api_refusal': '模型拒绝回答或内容被过滤，请调整工作分析范围。',
    'api_incomplete': 'OpenAI API 未完成本次生成，请稍后重试。',
    'api_output_limit': '模型达到输出上限，请尝试减少推荐数量或降低推理强度。',
    'api_too_large': 'OpenAI API 响应超过 4 MB 的本地读取上限，请尝试减少推荐数量。',
    'api_format': 'OpenAI API 返回的数据格式异常，无法读取完整的结构化结果。',
    'api_failed': 'OpenAI API 请求失败，未提供可识别的错误原因。',
    'codex_failed': 'Codex 分析失败，请检查 CLI 登录状态、模型权限及推理强度。',
}


class ModelError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(MESSAGES[code])
