import {App,applyDocumentTheme,applyHostStyleVariables} from '@modelcontextprotocol/ext-apps';
import {OpenAIExtensions} from '@openai/mcp-extensions/app';
const version = '0.7.1';
const app = new App({name: 'codex-tool-radar', version}, {}, {autoResize: false});
new OpenAIExtensions(app);
const defaultModel = 'gpt-6.2-sol';
const efforts = {low:'低', medium:'中', high:'高', xhigh:'超高'};
const defaultSettings = {
  recommend_hours: 0, updates_hours: 0, use_codex_model: true, recommendation_count: 8, min_stars: 0, work_days: 7, repeat_days: 0,
  model_provider: 'codex', codex_model: defaultModel, api_model: defaultModel, reasoning_effort: 'high',
};
const state = {
  reports: {},
  dismissed: new Set(),
  updatingFeedback: false,
  settings: {...defaultSettings},
  codexModels: [],
  apiKeySource: 'none',
  removeKey: false,
  connected: false,
  busy: false,
  saving: false,
  settingsDirty: false,
  settingsLoaded: false,
  version,
};
const embedded = window.parent !== window;
let snapshotRequest;
let refreshTimer;
let nextRetry = 2000;
let lastRead = 0;
let stopResize;
const $=selector=>document.querySelector(selector);
const statuses={up_to_date:'无新增变化',update_available:'发现更新',different_unverified:'差异待核实',local_modified:'本地有修改',local_modified_upstream_changed:'本地及上游变化',unknown_source:'尚未核实',unverifiable:'暂无法核实',check_failed:'检查失败',installed_ahead:'安装版本较新'};
const workPresets = new Set([1, 3, 7, 14, 30]);
const repeatIntervals = new Set([0, 7, 30, 90, -1]);
const historyPageSize = 30;
const historyView = {offset: 0, total: 0, revision: 0, loading: false};
const intervals=new Set([0,6,12,24,72,168]);
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=String(text);return n}
function date(value,full=false){if(!value)return '时间未记录';const d=new Date(value);if(Number.isNaN(d.valueOf()))return '时间未核实';return d.toLocaleString('zh-CN',full?{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}:{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'})}
function unpack(response){if(response?.isError)throw new Error(response.content?.find(c=>c.type==='text')?.text||'工具执行失败');if(response?.structuredContent)return response.structuredContent;for(const c of response?.content||[])if(c.type==='text'){try{return JSON.parse(c.text)}catch{}}return response||{}}
function notice(text,error=false){$('#notice').hidden=!text;$('#notice').textContent=text;$('#notice').classList.toggle('error',error)}
function empty(target,title,detail,compact=false){target.replaceChildren();const box=el('div','empty'+(compact?' compact':''));box.append(el('strong','',title),el('span','',detail));target.append(box)}
function safeLink(value){try{const u=new URL(value);return u.protocol==='https:'&&u.hostname==='github.com'?u.href:null}catch{return null}}
function badge(status){return el('span','badge '+(status==='up_to_date'?'good':status==='check_failed'?'error':nonempty(status).includes('modified')||status==='update_available'?'warn':'muted'),statuses[status]||'状态待核实')}
function setTab(name){
  if (name !== 'settings') {
    clearKeyDraft();
    updateModelFields();
    updateControls();
  }
  document.querySelectorAll('[data-panel]').forEach(n => n.hidden = n.dataset.panel !== name);
  for (const button of document.querySelectorAll('[data-tab]')) {
    const active = button.dataset.tab === name;
    button.classList.toggle('active', active);
    button.setAttribute('aria-pressed', String(active));
  }
  if (name === 'history') return loadHistory(0);
}
function textValue(value){if(typeof value==='string')return value;if(Array.isArray(value))return value.filter(v=>typeof v==='string').join('；');return ''}
function firstSentence(value){const text=textValue(value).trim();if(!text)return '';return text.match(/^.*?(?:[。！？!?]|[.](?=\s|$)|$)/s)?.[0]?.trim()||text}
function nonempty(value){return typeof value==='string'?value.trim():''}
function candidateName(c){return nonempty(c.project_name)||nonempty(c.skill_name)||nonempty(c.full_name)}
function starCount(c){const known=Number.isSafeInteger(c.stargazers_count)&&c.stargazers_count>=0;const count=c.stargazers_count;const node=el('span','candidate-stars');node.append(el('span','star-symbol','☆'),el('span','star-value',known?new Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:1}).format(count):'—'));const repository=nonempty(c.full_name);const collection=Boolean(c.skill_name||c.skill_url||c.is_collection||c.collection_repository);node.title=(repository?'仓库 '+repository:'项目仓库')+' 的 Stars：'+(known?count.toLocaleString('zh-CN'):'尚未核实')+(collection?'。这是仓库总数，不代表单个 Skill。':'。');node.setAttribute('aria-label',node.title);return node}
function repoName(item) {
  const id = nonempty(item.full_name);
  return /^[\w.-]+\/[\w.-]+$/.test(id) ? id : '';
}

function candidateCard(c, history = false) {
  const row = el('article','candidate');
  const repo = repoName(c);
  const url = safeLink(c.project_url || c.skill_url || c.html_url || (repo ? 'https://github.com/'+repo : ''));
  const title = el(url ? 'a' : 'span', 'candidate-title', candidateName(c));
  if (url) {
    title.href = url;
    title.target = '_blank';
    title.rel = 'noopener noreferrer';
  }
  const top = el('div','candidate-heading');
  top.append(title,starCount(c));
  row.append(top);
  const description = nonempty(c.project_description) || nonempty(c.skill_description) || (c.skill_name ? '' : nonempty(c.description));
  if (description || !history) row.append(el('p','candidate-description',description || '功能说明待补充'));
  const actions = el('div','candidate-actions');
  if (history) {
    const info = [repo !== candidateName(c) ? repo : '', c.at ? '上次推荐 '+date(c.at,true) : ''].filter(Boolean);
    if (info.length) actions.append(el('span','history-info',info.join(' · ')));
  } else {
    const scenario = firstSentence(c.existing_tools_comparison ? (c.use_case || c.reason) : c.reason);
    if (scenario) {
      const detail = el('div','candidate-scenario');
      detail.append(el('span','','适用场景'),document.createTextNode(scenario));
      actions.append(detail);
    }
  }
  if (repo) {
    const dismissed = history && c.feedback === 'rejected';
    const button = el('button',dismissed ? 'feedback-button restore' : 'feedback-button',dismissed ? '恢复推荐' : '不感兴趣');
    button.type = 'button';
    button.title = (dismissed ? '恢复推荐仓库 ' : '不再推荐仓库 ') + repo;
    button.setAttribute('aria-label',button.textContent+' · '+repo);
    button.onclick = () => setDismissed(repo,!dismissed);
    actions.append(button);
  }
  if (actions.childElementCount) row.append(actions);
  return row;
}

function historyVisible() {
  return !$('[data-panel="history"]').hidden;
}

function updateHistoryControls() {
  const {offset, total, loading} = historyView;
  const pending = state.updatingFeedback || !state.connected;
  $('#history-filter').disabled = pending || loading;
  $('#history-prev').disabled = pending || loading || offset === 0;
  $('#history-next').disabled = pending || loading || offset + historyPageSize >= total;
  for (const button of document.querySelectorAll('.feedback-button')) {
    button.disabled = pending || state.busy || state.saving || Boolean(snapshotRequest) || (historyVisible() && loading);
  }
}

async function loadHistory(offset = historyView.offset) {
  const filter = $('#history-filter').value;
  const revision = ++historyView.revision;
  const target = $('#history-list');
  historyView.loading = true;
  target.setAttribute('aria-busy','true');
  updateHistoryControls();
  try {
    const data = await call('radar_history',{offset,limit:historyPageSize,filter});
    if (revision !== historyView.revision) return;
    if (!Array.isArray(data.items) || !Number.isSafeInteger(data.total) || data.total < 0) {
      throw new Error('Incomplete history');
    }
    if (offset > 0 && offset >= data.total) return loadHistory(Math.max(0,offset-historyPageSize));
    historyView.offset = offset;
    historyView.total = data.total;
    const items = data.items.filter(item => isRecord(item) && repoName(item));
    target.replaceChildren(...items.map(item => candidateCard(item,true)));
    if (!items.length) {
      if (filter === 'dismissed') empty(target,'没有标为“不感兴趣”的项目','工作台上隐藏的仓库可在这里恢复。');
      else empty(target,'还没有推荐历史','生成推荐后，项目会保存在这里。');
    }
    $('#history-pager').hidden = data.total <= historyPageSize;
    $('#history-page').textContent = '第 '+(1+offset/historyPageSize)+' / '+Math.ceil(data.total/historyPageSize)+' 页';
  } catch {
    if (revision !== historyView.revision) return;
    empty(target,'暂时无法读取推荐历史','请点击“刷新页面”重试。');
    $('#history-pager').hidden = true;
  } finally {
    if (revision === historyView.revision) {
      historyView.loading = false;
      target.setAttribute('aria-busy','false');
      updateHistoryControls();
    }
  }
}

function acceptDismissed(repos) {
  const next = new Set(repos.map(repo => nonempty(repo).toLowerCase()).filter(Boolean));
  const changed = state.dismissed.size !== next.size || [...next].some(repo => !state.dismissed.has(repo));
  state.dismissed = next;
  return changed;
}

async function setDismissed(repo,dismissed) {
  if (state.updatingFeedback || state.busy || state.saving || snapshotRequest || !state.connected) return;
  state.updatingFeedback = true;
  updateControls();
  try {
    const data = await call('radar_feedback',{repo,dismissed});
    if (!Array.isArray(data.dismissed_repos)) throw new Error('Missing feedback');
    acceptDismissed(data.dismissed_repos);
    if (state.dismissed.has(repo.toLowerCase()) !== dismissed) throw new Error('Feedback not confirmed');
    renderCandidates();
    notice(dismissed ? '已隐藏该仓库，可在推荐历史中恢复。' : '已恢复该仓库。');
    if (historyVisible()) await loadHistory();
  } catch {
    notice('未确认偏好修改，请刷新页面核对。',true);
  } finally {
    state.updatingFeedback = false;
    updateControls();
    queueRefresh();
  }
}

function modeLabel(provider, model, effort) {
  if (provider !== 'codex' && provider !== 'openai') return '本地规则';
  const label = provider === 'codex' ? 'Codex 模型分析' : 'OpenAI API';
  const strength = Object.hasOwn(efforts, effort) ? '推理强度 ' + efforts[effort] : '';
  return [label, nonempty(model), strength].filter(Boolean).join(' · ');
}
function renderCandidates(){
  const report=state.reports.recommend;
  const target=$('#candidates');
  const minimum = state.settings.min_stars;
  const original = (report?.candidates || []).filter(c => candidateName(c));
  const rows = original.filter(c => !state.dismissed.has(repoName(c).toLowerCase()));
  const candidates = rows.filter(c => !minimum ||
    (Number.isSafeInteger(c.stargazers_count) && c.stargazers_count >= minimum));
  $('#project-total').textContent=report?String(candidates.length):'—';
  target.replaceChildren();
  if(!report) empty(target,'从近期工作开始','点击“生成推荐”，查找适合你的工具项目。');
  else if(!rows.length && original.length) empty(target,'本轮项目均已隐藏','可在推荐历史中恢复，或重新生成推荐。');
  else if(!candidates.length && rows.length) empty(target, '当前列表没有达到 '+minimum.toLocaleString()+' Star 的项目', '可降低最低 Star 数，或重新生成推荐。');
  else if(!candidates.length) empty(target,'暂无合适的项目',report.errors?.length?'本次查询未完整完成，可以稍后重试。':(report.summary||'可以稍后再次生成推荐。'));
  else {
    target.append(...candidates.map(c => candidateCard(c)));
    if (rows.length > candidates.length) target.append(el('p','fineprint','只显示至少 '+minimum.toLocaleString()+' Star 的项目。'));
    if(report.errors?.length) {
      const skipped=Array.isArray(report.errors) && report.errors.every(e=>e?.repo && e?.code==='readme_unavailable');
      target.append(el('p','fineprint',skipped
        ? '另有 '+report.errors.length+' 个候选项目的说明无法核实，已跳过。'
        : '部分检索未完成，已保留本次核实的推荐。'));
    }
  }
}
function renderUsage(){const work=state.reports.context;const target=$('#usage');target.replaceChildren();const evidence=(work?.usage_evidence||[]).filter(e=>e.type==='skill_read'&&Number.isFinite(e.count)&&e.count>0).sort((a,b)=>b.count-a.count);if(!work)empty(target,'尚无使用统计','点击“刷新统计”，读取近期实际 Skill 使用证据。',true);else if(!evidence.length)empty(target,'未识别到 Skill 读取','历史覆盖可能不完整；这不代表你没有使用过 Skill。',true);else{const max=Math.max(...evidence.map(e=>e.count));for(const item of evidence.slice(0,8)){const row=el('div','usage-row');row.append(el('span','usage-name',item.name),el('span','usage-count',item.count+' 次'));const track=el('div','usage-track'),bar=el('span');bar.style.width=Math.max(3,item.count/max*100)+'%';track.append(bar);row.append(track);target.append(row)}}const end=work?.generated_at?new Date(work.generated_at):null;const days=Number(work?.days||work?.coverage?.days||14);if(end&&!Number.isNaN(end.valueOf())&&days>0&&days<=365){const start=work?.window_start||work?.coverage?.start||new Date(end.valueOf()-days*86400000).toISOString();$('#coverage-period').textContent=date(start)+' — '+date(end.toISOString())}else $('#coverage-period').textContent='最近 14 天 · 部分调用证据';}
function renderUpdates() {
  const report=state.reports.updates;
  const summary=$('#update-summary');
  summary.replaceChildren();
  const all=report?.results||[];
  const priority=['update_available','local_modified_upstream_changed','check_failed','local_modified',
    'different_unverified','unverifiable','up_to_date','installed_ahead','unknown_source'];
  const rank=status=>priority.includes(status)?priority.indexOf(status):priority.length;
  const counts=new Map();
  for(const r of all) counts.set(r.status,(counts.get(r.status)||0)+1);
  for(const [status,count] of [...counts].sort(([a],[b])=>rank(a)-rank(b))){
    const n=badge(status);
    n.textContent+=' '+count;
    summary.append(n);
  }
  const filter=$('#update-filter').value;
  const shown=all.filter(r=>filter==='all'||(filter==='updates'
    ? ['update_available','local_modified_upstream_changed'].includes(r.status)
    : filter==='unknown' ? ['unknown_source','unverifiable','different_unverified','check_failed'].includes(r.status)
    : !['up_to_date','installed_ahead','unknown_source'].includes(r.status)))
    .sort((a,b)=>rank(a.status)-rank(b.status));
  const target=$('#updates-list');
  target.replaceChildren();
  if(!report) empty(target,'还没有检查结果','点击“检查更新”，查看常用工具是否有新变化。',true);
  else if(!shown.length) empty(target,all.length?'此筛选下没有项目':'没有可检查条目',all.length?'可切换“全部结果”查看本次检查。':'请先扫描本地工具。',true);
  else for(const r of shown) {
    const row=el('div','update-row'),left=el('div');
    left.append(el('div','update-name',r.name||r.id),
      el('div','update-sub',[nonempty(r.kind).toUpperCase(),r.installed_version?'本地 '+r.installed_version:'',
        r.upstream_version?'上游 '+r.upstream_version:'',r.checked_this_run===false?'上次结果':''].filter(Boolean).join(' · ')));
    let issue='';
    if(r.error_type==='SourcePathMissing') issue='GitHub 上找不到原目录，请核对安装来源。';
    else if(r.error_type==='ScanLimitError') issue='文件数量或体积超过检查上限，未作部分比较。';
    else if(r.error_type==='GitHubError') issue='暂时无法读取 GitHub，请检查连接或访问权限。';
    else if(r.status==='check_failed') issue='检查未成功，请稍后重试。';
    if(issue) left.append(el('div','update-sub',issue));
    row.append(left,badge(r.status));
    target.append(row);
  }
  const deferred = report?.deferred_ids?.length;
  displayMessage('#updates-note', deferred ? '还有 '+deferred+' 项待检查。' : '');
}
function renderInventory(){const inv=state.reports.inventory;const items=inv?.items||[];const values=[['Skill',inv?items.filter(i=>i.kind==='skill').length:'—'],['MCP',inv?items.filter(i=>i.kind==='mcp').length:'—'],['插件缓存',inv?items.filter(i=>i.kind==='plugin').length:'—']];$('#inventory-summary').replaceChildren(...values.map(([name,count])=>{const n=el('div','inventory-stat');n.append(el('strong','',count),el('span','',name));return n}))}
function normalizeSettings(value) {
  const settings = {...defaultSettings, ...value};
  const count = settings.recommendation_count;
  if (!Number.isInteger(count) || count < 1 || count > 30) settings.recommendation_count = 8;
  if (!Number.isInteger(settings.work_days) || settings.work_days < 1 || settings.work_days > 365) settings.work_days = 7;
  if (!repeatIntervals.has(settings.repeat_days)) settings.repeat_days = 0;
  return settings;
}
function validModel(id) {
  return typeof id === 'string' && /^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$/.test(id) && !/^sk-/i.test(id);
}
function populateModels() {
  const ids = new Set([defaultModel, ...state.codexModels]);
  const select = $('#codex-model');
  const options = [...ids].map(id => {
    const option = el('option', '', id);
    option.value = id;
    return option;
  });
  const custom = el('option', '', '输入其他模型 ID…');
  custom.value = '';
  select.replaceChildren(...options, custom);
  $('#api-suggestions').replaceChildren(...options.map(option => option.cloneNode(true)));
  select.value = ids.has(state.settings.codex_model) ? state.settings.codex_model : '';
  $('#custom-model').value = select.value ? '' : state.settings.codex_model;
}
function acceptKeyStatus(data) {
  state.apiKeySource = data.api_key_configured === true
    ? (data.api_key_source === 'saved' ? 'saved' : 'env') : 'none';
  if (state.apiKeySource !== 'saved') state.removeKey = false;
}
function clearKeyDraft() {
  $('#api-key').value = '';
  state.removeKey = false;
}
function renderKeyField(visible) {
  const field = $('#api-key');
  const remove = $('#remove-api-key');
  $('#key-field').hidden = !visible;
  if (!visible) clearKeyDraft();
  const saved = state.apiKeySource === 'saved';
  remove.hidden = !saved || !visible || Boolean(field.value);
  remove.textContent = state.removeKey ? '撤销移除' : '移除密钥';
  const configured = {none: '未配置', env: '使用环境变量', saved: '已在本机保存'};
  $('#api-info').textContent = state.removeKey ? '保存后移除，已设置的环境变量将生效'
    : field.value ? (saved ? '保存后替换' : '保存后使用') : configured[state.apiKeySource];
  field.placeholder = state.removeKey ? '待移除' : saved ? '留空保留，输入新密钥可替换'
    : state.apiKeySource === 'env' ? '留空使用环境变量' : '输入 sk- 开头的密钥';
}
async function encryptKey(value) {
  const crypto = window.crypto?.subtle;
  if (!crypto) throw new Error('Web Crypto unavailable');
  const {jwk} = await call('radar_key_public');
  const key = await crypto.importKey('jwk', jwk, {name:'RSA-OAEP',hash:'SHA-256'}, false, ['encrypt']);
  const encrypted = await crypto.encrypt({name:'RSA-OAEP'}, key, new TextEncoder().encode(value));
  return btoa(String.fromCharCode(...new Uint8Array(encrypted)));
}
function updateModelFields() {
  const enabled = $('#use-codex-model').checked;
  const api = $('#model-provider').value === 'openai';
  $('.toggle-state').textContent = enabled ? '开启' : '关闭';
  $('#model-options').hidden = !enabled;
  $('#codex-field').hidden = api;
  $('#custom-model').hidden = Boolean($('#codex-model').value);
  $('#api-field').hidden = !api;
  renderKeyField(enabled && api);
  $('#model-cost').textContent = !enabled ? '仅使用本地规则，不消耗模型额度。'
    : api ? '手动和定时生成推荐均按 OpenAI API 用量单独计费。'
    : '手动和定时生成推荐都会消耗 Codex 额度。';
}
function missingApiKey() {
  return state.settings.use_codex_model && state.settings.model_provider === 'openai' && state.apiKeySource === 'none';
}
function renderNextMode() {
  const settings = state.settings;
  const provider = settings.use_codex_model ? settings.model_provider : 'local';
  const model = provider === 'openai' ? settings.api_model : settings.codex_model;
  const label = modeLabel(provider, model, settings.reasoning_effort);
  const report = state.reports.recommend;
  const lastLabel = report && modeLabel(report.recommendation_mode, report.model, report.reasoning_effort);
  const missing = missingApiKey();
  const cost = provider === 'openai' ? ' · 按量计费' : provider === 'codex' ? ' · 消耗 Codex 额度' : '';
  const next = $('#next-recommend-mode');
  $('#recommend-heading').textContent = '为近 ' + settings.work_days + ' 天工作推荐';
  // Reports saved before 0.7 used a fixed 14-day window.
  const lastDays = report?.work_days ?? 14;
  const changedRange = report && lastDays !== settings.work_days;
  const same = label === lastLabel && !missing && !changedRange;
  const last = $('#last-recommend-mode');
  last.textContent = report ? '上一份推荐：' + lastLabel + (changedRange ? ' · 近 ' + lastDays + ' 天' : '') : '';
  next.textContent = missing ? '请在设置中填写 OpenAI API Key。' : (same ? '上次和下次生成：' : '下次生成：') + label + cost;
  next.hidden = !state.settingsLoaded;
  last.hidden = !report || (state.settingsLoaded && same);
}
function updateControls() {
  updateHistoryControls();
  const pending = state.busy || state.saving || state.updatingFeedback || Boolean(snapshotRequest);
  $('#refresh').disabled = pending || !embedded;
  $('#save-settings').disabled = pending || !state.connected || !state.settingsLoaded;
  const saveKey = $('#save-api-key');
  const keyChanged = state.removeKey || Boolean($('#api-key').value.trim());
  saveKey.disabled = $('#save-settings').disabled || $('#key-field').hidden || !keyChanged;
  saveKey.textContent = state.saving && keyChanged ? '保存中…' : state.removeKey ? '确认移除' : '保存';
  for (const button of document.querySelectorAll('[data-run]')) {
    button.disabled = pending || !state.connected || !lastRead ||
      (button.dataset.run === 'recommend' && (!state.settingsLoaded || missingApiKey()));
  }
  $('#custom-range').hidden = $('#work-days').value !== 'custom';
  for (const control of document.querySelectorAll('#settings-form select, #settings-form input, #remove-api-key')) {
    control.disabled = state.saving || !state.settingsLoaded || (control.id === 'api-key' && state.removeKey) || Boolean(control.closest('#settings-form [hidden]'));
  }
}

function renderSettings() {
  if (state.settingsLoaded && !state.settingsDirty) {
    $('#work-days').value = workPresets.has(state.settings.work_days) ? String(state.settings.work_days) : 'custom';
    $('#custom-days').value = String(state.settings.work_days);
    $('#repeat-days').value = String(state.settings.repeat_days);
    $('#min-stars').value = String(state.settings.min_stars);
    $('#recommendation-count').value = String(state.settings.recommendation_count);
    $('#use-codex-model').checked = state.settings.use_codex_model;
    $('#model-provider').value = state.settings.model_provider;
    populateModels();
    $('#api-model').value = state.settings.api_model;
    $('#reasoning-effort').value = state.settings.reasoning_effort;
    $('#recommend-hours').value = String(state.settings.recommend_hours);
    $('#updates-hours').value = String(state.settings.updates_hours);
  }
  updateModelFields();
  renderNextMode();
  $('#version').textContent = '工具雷达 ' + state.version;
  if (!state.settingsLoaded) $('#settings-status').textContent = '尚未读取设置';
  else if (!state.saving) $('#settings-status').textContent = state.settingsDirty ? '有未保存的更改' : '设置已同步';
  updateControls();
}

function render() {
  renderCandidates();
  renderUsage();
  renderUpdates();
  renderInventory();
  renderSettings();
}

function displayMessage(selector, text) {
  const box = $(selector);
  box.hidden = !text;
  if (box.textContent !== text) box.textContent = text;
}

function isRecord(value) {
  return value && typeof value === 'object' && !Array.isArray(value);
}

function acceptSnapshot(data) {
  if (!isRecord(data?.reports)) throw new Error('工作台数据不完整');
  const warnings = Array.isArray(data.warnings) ? data.warnings.filter(nonempty) : [];
  const legacySettingsError = nonempty(data.scheduler?.error);
  if (legacySettingsError) warnings.push(legacySettingsError);
  const reports = {...data.reports};
  const collections = {
    recommend: 'candidates',
    context: 'usage_evidence',
    updates: 'results',
    inventory: 'items',
  };
  for (const [key, field] of Object.entries(collections)) {
    const report = reports[key];
    if (report == null) continue;
    if (!isRecord(report) || !Array.isArray(report[field])) {
      reports[key] = null;
      warnings.push('部分记录格式异常，可在对应栏目重新检查。');
      continue;
    }
    reports[key] = {...report, [field]: report[field].filter(isRecord)};
  }

  // A failed settings read must not let the form write back its defaults.
  const previousMinimum = state.settings.min_stars;
  const dismissedChanged = Array.isArray(data.dismissed_repos) && acceptDismissed(data.dismissed_repos);
  const settings = data.settings;
  state.codexModels = Array.isArray(data.codex_models) ? data.codex_models.filter(validModel) : [];
  acceptKeyStatus(data);
  state.settingsLoaded = isRecord(settings) && intervals.has(settings.recommend_hours)
    && intervals.has(settings.updates_hours) && !legacySettingsError;
  if (state.settingsLoaded) state.settings = normalizeSettings(settings);
  else if (!warnings.some(text => text.includes('设置'))) warnings.push('暂时无法读取设置，刷新页面后再试。');

  displayMessage('#data-warnings', [...new Set(warnings)].join(' '));
  state.version = data.version || version;
  // Avoid replacing hundreds of list rows on an unchanged background read.
  const changed = !lastRead || dismissedChanged || previousMinimum !== state.settings.min_stars || JSON.stringify(reports) !== JSON.stringify(state.reports);
  state.reports = reports;
  if (changed) render();
  else renderSettings();
  lastRead = Date.now();
}

function theme(context) {
  if (context?.theme) {
    applyDocumentTheme(context.theme);
    document.documentElement.dataset.theme = context.theme;
  }
  if (context?.styles?.variables) applyHostStyleVariables(context.styles.variables);
}

function queueRefresh(delay) {
  window.clearTimeout(refreshTimer);
  if (!embedded || document.hidden || state.busy || state.saving || snapshotRequest) return;
  const scheduled = state.settings.recommend_hours || state.settings.updates_hours;
  refreshTimer = window.setTimeout(snapshot, delay ?? (scheduled ? 30000 : 60000));
}

function updateConnection(label, online) {
  $('#connection').classList.toggle('online', online);
  $('#connection-label').textContent = label;
  updateControls();
}

app.addEventListener('hostcontextchanged', theme);
app.ontoolresult = result => {
  // Legacy hosts may send a complete initial snapshot. New hosts only send the version.
  if (lastRead) return;
  try {
    const data = unpack(result);
    if (data?.reports && 'settings' in data) acceptSnapshot(data);
  } catch (error) {
    notice(error.message, true);
  }
};
app.onclose = () => {
  stopResize?.();
  stopResize = undefined;
  state.connected = false;
  updateConnection('连接中断', false);
  displayMessage('#connection-error', '与 Codex 的连接中断，正在重试。');
  queueRefresh(nextRetry);
};

async function call(name, args = {}) {
  if (!state.connected) throw new Error('与 Codex 的连接中断，请刷新页面。');
  const timeout = name === 'radar_settings' ? 45000 : 15000;
  const response = await app.callServerTool({name, arguments: args}, {timeout});
  return unpack(response);
}

async function readSnapshot() {
  if (!state.connected) {
    const previousRead = lastRead;
    updateConnection('正在连接', false);
    await app.connect(undefined, {timeout: 10000});
    state.connected = true;
    if (typeof ResizeObserver !== 'undefined') stopResize = app.setupSizeChangedNotifications();
    theme(app.getHostContext());
    if (lastRead !== previousRead) return;
  }
  const data = await call('radar_snapshot');
  if (!state.connected) throw new Error('连接中断');
  acceptSnapshot(data);
}

function snapshot() {
  if (snapshotRequest) return snapshotRequest;
  if (!embedded || state.saving || state.busy || state.updatingFeedback) return Promise.resolve(false);
  window.clearTimeout(refreshTimer);
  let delay;
  snapshotRequest = readSnapshot().then(async () => {
    if (historyVisible()) await loadHistory();
    nextRetry = 2000;
    displayMessage('#connection-error', '');
    updateConnection('本地服务已连接', true);
    return true;
  }).catch(async error => {
    // The SDK automatically closes failed initializations. A timed-out message
    // transport can also outlive its host, so re-handshake on the next read.
    if (state.connected && (error?.code === -32000 || error?.code === -32001)) {
      await app.close();
    }
    const label = state.connected ? '读取失败' : '连接中断';
    updateConnection(label, false);
    displayMessage('#connection-error', label + '，将自动重试，也可以点击“刷新页面”。');
    delay = nextRetry;
    nextRetry = Math.min(nextRetry * 2, 60000);
    return false;
  }).finally(() => {
    snapshotRequest = undefined;
    updateControls();
    queueRefresh(delay);
  });
  updateControls();
  return snapshotRequest;
}

document.addEventListener('visibilitychange', () => {
  window.clearTimeout(refreshTimer);
  if (document.hidden) return;
  if (!state.connected || !$('#connection-error').hidden || Date.now() - lastRead >= 15000) void snapshot();
  else queueRefresh();
});

$('#refresh').onclick = async () => {
  const label = $('#refresh span');
  label.textContent = '刷新中…';
  try {
    if (await snapshot()) notice('页面已刷新。');
    else notice('');
  } finally {
    label.textContent = '刷新页面';
  }
};

async function waitForJob(id) {
  // The backend allows up to 15 minutes for a model-based recommendation.
  const deadline = Date.now() + 16 * 60000;
  for (let attempt = 0; ; attempt++) {
    await new Promise(resolve => setTimeout(resolve, attempt < 5 ? 1500 : 4000));
    while (document.hidden) {
      await new Promise(resolve => document.addEventListener('visibilitychange', resolve, {once: true}));
    }
    const job = await call('radar_job', {job_id: id});
    if (job.status === 'completed') return job;
    if (job.status !== 'running' && job.status !== 'queued') {
      throw new Error(job.error || '任务未完成。请刷新页面查看结果。');
    }
    if (Date.now() >= deadline) throw new Error('任务仍在运行，请稍后刷新查看已保存结果。');
  }
}

async function run(action, query) {
  if (state.busy || state.saving || state.updatingFeedback || snapshotRequest || !state.connected || !lastRead) return;
  if (action === 'recommend' && (!state.settingsLoaded || missingApiKey())) return;
  state.busy = true;
  updateControls();
  notice({
    recommend: '正在根据近期工作推荐工具项目…',
    context: '正在读取近期 Skill 使用记录…',
    inventory: '正在扫描本地工具…',
    discover: '正在搜索 GitHub…',
    updates: '正在检查工具更新…',
  }[action]);
  try {
    let response = await call('radar_run', {action, ...(query ? {query} : {})});
    const queuedAction = response.action || action;
    if (response.job_id) response = await waitForJob(response.job_id);
    const completed = response.action || queuedAction;
    const report = response.result || response;
    state.reports = {...state.reports, [completed]: report};
    render();
    notice(completed === action ? '本次检查已完成。结果保存在本机。' : '之前的任务已完成，请重新发起本次检查。');
  } catch (error) {
    notice(error.message || '检查未完成，请刷新页面查看结果。', true);
  } finally {
    state.busy = false;
    updateControls();
    // Fetch the authoritative stored results, including updated recovery warnings.
    if (!document.hidden) await snapshot();
  }
}

for (const button of document.querySelectorAll('[data-tab]')) {
  button.onclick = () => setTab(button.dataset.tab);
}
for (const button of document.querySelectorAll('[data-run]')) {
  button.onclick = () => run(button.dataset.run);
}
$('#history-filter').onchange = () => loadHistory(0);
$('#history-prev').onclick = () => loadHistory(Math.max(0,historyView.offset-historyPageSize));
$('#history-next').onclick = () => loadHistory(historyView.offset+historyPageSize);
$('#update-filter').onchange = renderUpdates;
window.addEventListener('pagehide', clearKeyDraft);
$('#save-api-key').onclick = () => $('#settings-form').requestSubmit();
$('#remove-api-key').onclick = () => {
  state.removeKey = !state.removeKey;
  state.settingsDirty = true;
  renderSettings();
};
for (const input of document.querySelectorAll('#settings-form select, #settings-form input')) {
  const changed = () => {
    updateModelFields();
    updateControls();
    state.settingsDirty = true;
    $('#settings-status').textContent = '有未保存的更改';
  };
  input.onchange = changed;
  if (input.type === 'number' || input.type === 'text' || input.type === 'password') input.oninput = changed;
}

$('#settings-form').onsubmit = async event => {
  event.preventDefault();
  if ($('#save-settings').disabled) return;
  const settings = {
    recommend_hours: Number($('#recommend-hours').value),
    updates_hours: Number($('#updates-hours').value),
    use_codex_model: $('#use-codex-model').checked,
    recommendation_count: Number($('#recommendation-count').value),
    min_stars: $('#min-stars').valueAsNumber,
    repeat_days: Number.parseInt($('#repeat-days').value,10),
    work_days: $('#work-days').value === 'custom' ? $('#custom-days').valueAsNumber : Number($('#work-days').value),
    model_provider: $('#model-provider').value,
    codex_model: $('#codex-model').value || $('#custom-model').value.trim(),
    api_model: $('#api-model').value.trim(),
    reasoning_effort: $('#reasoning-effort').value,
  };
  for (const provider of ['codex','openai']) {
    const field = provider === 'codex' ? 'codex_model' : 'api_model';
    if (validModel(settings[field])) continue;
    if (!settings.use_codex_model || settings.model_provider !== provider) {
      settings[field] = state.settings[field];
      continue;
    }
    notice('请填写有效的模型 ID，切勿输入 API 密钥。', true);
    $(provider === 'codex' ? '#custom-model' : '#api-model').focus();
    return;
  }
  if (!Number.isInteger(settings.work_days) || settings.work_days < 1 || settings.work_days > 365) {
    notice('工作分析范围需为 1–365 天的整数。', true);
    $('#custom-days').focus();
    return;
  }
  if (!repeatIntervals.has(settings.repeat_days)) {
    notice('请选择重复推荐间隔。', true);
    return;
  }
  if (!Number.isSafeInteger(settings.min_stars) || settings.min_stars < 0) {
    notice('最低 Star 数需为非负整数，填 0 表示不限。', true);
    $('#min-stars').focus();
    return;
  }
  if (!Number.isInteger(settings.recommendation_count) || settings.recommendation_count < 1 || settings.recommendation_count > 30) {
    notice('推荐数量需为 1–30 的整数。', true);
    $('#recommendation-count').focus();
    return;
  }
  if (!intervals.has(settings.recommend_hours) || !intervals.has(settings.updates_hours)) {
    notice('请选择支持的巡检周期。', true);
    return;
  }
  const api = settings.use_codex_model && settings.model_provider === 'openai';
  const key = api ? $('#api-key').value.trim() : '';
  if (key && !/^sk-[!-~]{1,315}$/.test(key)) {
    notice('请填写 sk- 开头的 API Key，不能含空格，最多 318 个字符。', true);
    $('#api-key').focus();
    return;
  }
  if (api && !key && state.removeKey) settings.remove_api_key = true;
  state.saving = true;
  renderSettings();
  $('#settings-status').textContent = '正在保存…';
  try {
    if (key) settings.api_key_encrypted = await encryptKey(key);
    const response = await call('radar_settings', settings);
    if (!isRecord(response.settings) || (key && response.api_key_source !== 'saved')
      || (settings.remove_api_key && !['env','none'].includes(response.api_key_source))) {
      throw new Error('未收到保存确认，请刷新页面核对。');
    }
    clearKeyDraft();
    acceptKeyStatus(response);
    state.settings = normalizeSettings(response.settings);
    renderCandidates();
    state.settingsDirty = false;
    notice(key ? 'API Key 和运行设置已保存。' : settings.remove_api_key ? '已移除本机保存的 API Key。' : '运行设置已保存。');
  } catch (error) {
    if (key) {
      notice(window.crypto?.subtle ? '密钥保存失败，请刷新后重试。' : '当前窗口不支持加密，密钥未发送。请更新客户端或使用本机环境变量。', true);
    } else notice(error.message || '设置保存失败，请重试。', true);
  } finally {
    state.saving = false;
    renderSettings();
    queueRefresh(state.connected ? undefined : nextRetry);
  }
};

render();
if (embedded) await snapshot();
else {
  updateConnection('预览 · 未连接', false);
  notice('界面预览尚未连接本机服务。请从 Codex 工具雷达入口打开。');
}
