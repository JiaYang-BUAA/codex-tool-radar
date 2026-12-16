import {App,applyDocumentTheme,applyHostStyleVariables} from '@modelcontextprotocol/ext-apps';
import {OpenAIExtensions} from '@openai/mcp-extensions/app';
const version = '0.9.2';
const app = new App({name: 'codex-tool-radar', version}, {}, {autoResize: false});
new OpenAIExtensions(app);
const defaultModel = 'gpt-6.2-sol';
const efforts = {default:'模型默认', none:'关闭推理', minimal:'最低', low:'低', medium:'中', high:'高', xhigh:'超高', max:'极高（max）'};
const standardEfforts = ['low', 'medium', 'high', 'xhigh'];
const defaultSettings = {
  recommend_hours: 0, updates_hours: 0, use_codex_model: true, recommendation_count: 8, min_stars: 0, work_days: 7, repeat_days: 0,
  model_provider: 'codex', codex_model: defaultModel, api_model: defaultModel, reasoning_effort: 'high',
};
const state = {
  reports: {},
  recommendationRun: null,
  dismissed: new Set(),
  updatingFeedback: false,
  settings: {...defaultSettings},
  codexModels: [],
  effortOptions: {},
  apiKeySource: 'none',
  removeKey: false,
  connected: false,
  busy: false,
  saving: false,
  savingKey: false,
  settingsDirty: false,
  settingsLoaded: false,
  version,
};
const embedded = window.parent !== window;
let snapshotRequest;
let editRevision = 0, saveTimer, saveQueued = false, saveFailed = false;
let validationMessage = '';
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
const statusHelp = {
  update_available: 'GitHub 上有新版本或文件变化。更新前可以先查看改动。',
  local_modified_upstream_changed: '本地和 GitHub 上的文件都变了。请先备份并对比差异，避免覆盖本地修改。',
  local_modified: '本地文件有变化，未发现 GitHub 上有新改动。建议保留本地修改。',
  different_unverified: '本地与 GitHub 内容或版本不同，暂时无法判断哪边更新。请先对比差异。',
  unverifiable: '已识别来源，但缺少可比较的版本或文件。请核对安装版本和来源路径。',
  unknown_source: '缺少可靠的 GitHub 仓库或目录信息。确认安装来源后才能检查更新。',
  check_failed: '本次检查未完成。请查看工具下方的原因，排查后重试。',
  up_to_date: '本地与来源的文件内容或版本一致，暂时无需更新。',
  installed_ahead: '本地版本高于 GitHub 最新发布版，建议保留当前版本。',
};
// Share explanations across rows and keep them outside the scrolling list.
const statusTips = new Map();
let activeTip;
function hideStatusTip() {
  if (activeTip) activeTip.hidden = true;
  activeTip = null;
}
function showStatusTip(node, tip) {
  hideStatusTip();
  activeTip = tip;
  const rect = node.getBoundingClientRect();
  tip.hidden = false;
  const x = rect.left + (rect.width - tip.offsetWidth) / 2;
  const above = rect.top - tip.offsetHeight;
  const y = above >= 8 ? above : rect.bottom;
  tip.style.left = Math.max(8, Math.min(x, document.documentElement.clientWidth - tip.offsetWidth - 8)) + 'px';
  tip.style.top = Math.max(8, Math.min(y, window.innerHeight - tip.offsetHeight - 8)) + 'px';
}
document.addEventListener('keydown', event => { if (event.key === 'Escape') hideStatusTip(); });
document.addEventListener('scroll', hideStatusTip, true);
window.addEventListener('resize', hideStatusTip);
document.addEventListener('pointerdown', event => {
  if (activeTip && !activeTip.contains(event.target)) hideStatusTip();
});

function badge(status) {
  const key = Object.hasOwn(statusHelp,status) ? status : 'unknown';
  const tone = key === 'up_to_date' ? 'good' : key === 'check_failed' ? 'error'
    : key.includes('modified') || key === 'update_available' ? 'warn' : 'muted';
  const node = el('span','badge ' + tone,statuses[key] || '状态待核实');
  let tip = statusTips.get(key);
  if (!tip) {
    tip = el('div','status-tip');
    tip.id = 'tip-' + key;
    tip.hidden = true;
    tip.setAttribute('role','tooltip');
    tip.append(el('span','',statusHelp[key] || '无法识别此状态，请重新检查更新。'));
    tip.onmouseleave = hideStatusTip;
    document.body.append(tip);
    statusTips.set(key,tip);
  }
  node.tabIndex = 0;
  node.setAttribute('aria-describedby',tip.id);
  node.onmouseenter = node.onfocus = node.onclick = () => showStatusTip(node,tip);
  node.onmouseleave = event => {
    if (activeTip === tip && !tip.contains(event.relatedTarget)) hideStatusTip();
  };
  node.onblur = () => { if (activeTip === tip) hideStatusTip(); };
  return node;
}
function setTab(name){
  hideStatusTip();
  if (name !== 'settings') {
    flushPending();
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
  if (name === 'settings') return loadModels();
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

// Only use a validated repository or its exact SKILL.md path. Never copy report prose into a command.
const selectedProjects = new Set();
function installTarget(c) {
  const repo = repoName(c);
  if (!repo || repo.split('/').some(segment => /^\.+$/.test(segment))) return '';
  const root = 'https://github.com/' + repo;
  const url = safeLink(c.skill_url || c.project_url || c.html_url || root);
  if (!url) return '';
  const path = new URL(url).pathname;
  if (path.toLowerCase().replace(/\/$/, '') === '/' + repo.toLowerCase() && !c.skill_url) return root;
  if (!path.toLowerCase().startsWith('/' + repo.toLowerCase() + '/blob/')) return '';
  const file = path.split('/').slice(4);
  if (file.length < 2 || file.at(-1).toLowerCase() !== 'skill.md' ||
      !file.every(segment => /^[\w.%~-]+$/.test(segment))) return '';
  return root + '/blob/' + file.join('/');
}

function updateSelection() {
  const boxes = [...document.querySelectorAll('.install-choice')];
  const visible = new Set(boxes.map(box => box.value));
  for (const url of selectedProjects) if (!visible.has(url)) selectedProjects.delete(url);
  for (const box of boxes) box.checked = selectedProjects.has(box.value);
  const count = selectedProjects.size;
  $('#install-tools').hidden = !boxes.length;
  $('#select-all').checked = count > 0 && count === visible.size;
  $('#select-all').indeterminate = count > 0 && count < visible.size;
  $('#selection-count').textContent = count ? '已选 ' + count + ' 项' : '';
  $('#copy-install').disabled = !count;
  $('#copy-result').hidden = true;
  $('#install-prompt').hidden = true;
  $('#install-prompt').value = '';
}

$('#select-all').onchange = event => {
  selectedProjects.clear();
  if (event.target.checked) for (const box of document.querySelectorAll('.install-choice')) selectedProjects.add(box.value);
  updateSelection();
};

$('#copy-install').onclick = async () => {
  if (!selectedProjects.size) return;
  const field = $('#install-prompt');
  const result = $('#copy-result');
  const prompt = [
    '请在这台电脑上为我安装以下 GitHub 项目，只处理列出的目标。链接指向 SKILL.md 时，只安装对应的 Skill。',
    ...[...selectedProjects].map((url, index) => (index + 1) + '. ' + url),
    '',
    '请先检查系统环境、现有安装和官方安装说明。已可用的项目直接复用，保留已有配置。优先使用用户目录或隔离环境，Skill、MCP 和插件请接入 Codex。',
    '请审查安装脚本，只执行安装所需的操作。若需要管理员权限、覆盖已有文件、提供密钥或付费，请先向我确认。无法在本机安装的项目请说明原因。',
    '完成后逐项验证，告诉我安装位置、验证结果、如何使用，以及是否需要重启 Codex。'
  ].join('\n');
  field.value = prompt;
  let copied = false;
  try {
    await window.navigator.clipboard.writeText(prompt);
    copied = true;
  } catch {
    if (field.value !== prompt) return;
    field.hidden = false;
    field.focus();
    field.select();
    try { copied = document.execCommand('copy'); } catch {}
  }
  if (field.value !== prompt) return;
  field.hidden = copied;
  result.textContent = copied ? '已复制，粘贴到 Codex 即可。' : '请复制下方提示词，粘贴到 Codex。';
  result.hidden = false;
};

const channelLabels = new Map([
  ['recent','近期工作'], ['long_term','长期关注'], ['trending','热门新项目'], ['tools','工具增强'],
]);
const stageLabels = new Map([
  ['selected','已推荐'], ['not_selected','未入选'], ['filtered','已过滤'],
  ['unverified','未核实'], ['queued','待核实'], ['verified','已核实'],
]);
function channelNames(channels) {
  if (!Array.isArray(channels)) return [];
  return [...new Set(channels.map(key => channelLabels.get(key)).filter(Boolean))];
}

function renderDiscoveryLog() {
  const list = $('#discovery-log');
  const log = state.reports.recommend?.discovery_log;
  if (!$('#discovery').open || !Array.isArray(log)) return;
  const search = $('#discovery-query').value.trim().toLowerCase();
  const fragment = document.createDocumentFragment();
  for (const entry of log) {
    if (!nonempty(entry?.repo) || !entry.repo.toLowerCase().includes(search)) continue;
    const row = el('div','discovery-entry');
    const info = [stageLabels.get(entry.stage),...channelNames(entry.channels)].filter(Boolean);
    row.append(el('strong','',entry.repo), el('span','',info.join(' · ')));
    if (nonempty(entry.reason)) row.append(el('p','',entry.reason));
    fragment.append(row);
  }
  if (!fragment.childElementCount) fragment.append(el('p','fineprint','本轮记录中没有匹配的仓库。'));
  list.replaceChildren(fragment);
  list.scrollTop = 0;
}
function renderDiscovery(report) {
  const stats = report?.search_stats;
  const info = [];
  if (Number.isSafeInteger(stats?.titles_analyzed)) info.push('分析了 ' + stats.titles_analyzed + ' 个会话标题');
  if (Number.isSafeInteger(stats?.pool_size)) info.push('候选仓库 ' + stats.pool_size + ' 个');
  const hasLog = Array.isArray(report?.discovery_log) && report.discovery_log.length > 0;
  if (hasLog && Number.isSafeInteger(report.discovery_log_total) && report.discovery_log_total > report.discovery_log.length) {
    info.push('仅显示前 ' + report.discovery_log.length + ' 条记录');
  }
  $('#discovery').hidden = !hasLog && !info.length;
  displayMessage('#discovery-stats',info.join(' · '));
  $('#discovery-search').hidden = !hasLog;
  if (hasLog) renderDiscoveryLog();
  else $('#discovery-log').replaceChildren();
}
$('#discovery').ontoggle = renderDiscoveryLog;
$('#discovery-query').oninput = renderDiscoveryLog;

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
  const target = history ? '' : installTarget(c);
  if (target) {
    const box = el('input','install-choice');
    box.type = 'checkbox';
    box.value = target;
    box.setAttribute('aria-label','选择安装 ' + candidateName(c));
    box.onchange = () => {
      if (box.checked) selectedProjects.add(target);
      else selectedProjects.delete(target);
      updateSelection();
    };
    top.append(box);
  }
  top.append(title,starCount(c));
  row.append(top);
  const description = nonempty(c.project_description) || nonempty(c.skill_description) || (c.skill_name ? '' : nonempty(c.description));
  if (description || !history) {
    const summary = el('p','candidate-description',description || '功能说明待补充');
    const sources = channelNames(c.discovery_channels);
    if (sources.length) {
      const tag = el('span','candidate-source',sources[0]);
      tag.title = sources.join(' · ');
      summary.prepend(tag);
    }
    row.append(summary);
  }
  const actions = el('div','candidate-actions');
  if (history) {
    const info = [repo !== candidateName(c) ? repo : '', c.at ? '上次推荐 '+date(c.at,true) : ''].filter(Boolean);
    const known = Number.isSafeInteger(c.times_recommended) && c.times_recommended > 0;
    const count = el('span','history-count',known ? '推荐 ' + c.times_recommended + ' 次' : '推荐次数未知');
    count.title = '按本机可追溯的推荐轮次统计，同一仓库每轮计一次。旧版记录可能不完整。';
    const meta = el('div','history-info');
    meta.append(count);
    if (info.length) meta.append(el('span','',info.join(' · ')));
    actions.append(meta);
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
    if (history && !dismissed) {
      const accepted = c.feedback === 'accepted';
      const useful = el('button','feedback-button useful'+(accepted ? ' restore' : ''),accepted ? '有用 ✓' : '有用');
      useful.type = 'button';
      useful.setAttribute('aria-pressed',String(accepted));
      useful.setAttribute('aria-label','有用 · '+repo);
      useful.title = accepted ? '撤销有用标记' : '将该项目作为长期关注的参考';
      useful.onclick = () => setFeedback(repo,false,!accepted);
      actions.append(useful);
    }
    button.onclick = () => setFeedback(repo,!dismissed);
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

async function setFeedback(repo,dismissed,useful) {
  if (state.updatingFeedback || state.busy || state.saving || snapshotRequest || !state.connected) return;
  state.updatingFeedback = true;
  updateControls();
  try {
    const args = {repo,dismissed};
    if (useful !== undefined) args.useful = useful;
    const data = await call('radar_feedback',args);
    if (useful !== undefined && data.feedback !== (useful ? 'accepted' : 'shown')) throw new Error('Feedback not confirmed');
    if (!Array.isArray(data.dismissed_repos)) throw new Error('Missing feedback');
    acceptDismissed(data.dismissed_repos);
    if (state.dismissed.has(repo.toLowerCase()) !== dismissed) throw new Error('Feedback not confirmed');
    acceptRecommendationRun(data, true);
    renderCandidates();
    if (useful !== undefined) notice(useful ? '已标记有用，将用于判断长期关注方向。' : '已撤销有用标记。');
    else notice(dismissed ? '已隐藏该仓库，可在推荐历史中恢复。' : '已恢复该仓库。');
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
const recommendationStages = {
  prepare: '读取工作记录', planning: '分析近期工作', search: 'GitHub 检索',
  ranking: 'AI 筛选', extra_search: 'GitHub 补搜', extra_ranking: 'AI 补充筛选', saving: '保存推荐',
};
function recommendationRunning() {
  return ['queued','running'].includes(state.recommendationRun?.status);
}
function acceptRecommendationRun(data, edited = false) {
  // Settings and feedback replies can arrive while a more recent job is polling.
  if (edited && state.busy) return;
  if (Object.hasOwn(data, 'recommendation_run')) {
    state.recommendationRun = isRecord(data.recommendation_run) ? data.recommendation_run : null;
  } else if (edited && state.recommendationRun?.can_resume) {
    state.recommendationRun = {...state.recommendationRun, can_resume:false};
  }
}
function resumeToken() {
  const r = state.recommendationRun;
  return r?.can_resume === true && ['failed','partial'].includes(r.status) &&
    ['search','ranking','extra_search','saving'].includes(r.resume_stage) && nonempty(r.resume_id) ? r.resume_id : null;
}
function renderRecommendationRun() {
  const run = state.recommendationRun;
  const running = recommendationRunning();
  const partial = run?.status === 'partial';
  const failed = run?.status === 'failed' || partial;
  const report = state.reports.recommend;
  const panel = $('#recommend-run');
  panel.hidden = !running && !failed;
  $('.recommend-total').hidden = !panel.hidden && !report;
  $('#candidates').hidden = !panel.hidden && !report;
  const label = running ? '生成中…' : failed ? '重新生成' : '生成推荐';
  if ($('#recommend').textContent !== label) $('#recommend').textContent = label;
  let retained = '';
  if (!panel.hidden && report) {
    const previousPartial = report.partial_error || report.errors?.some(e=>e?.code==='ranking_failed');
    retained = (partial ? '已保留本轮已选项目' : previousPartial ? '当前显示上次的部分结果' : '当前显示上次成功结果') +
      ' · ' + date(report.generated_at, true);
  }
  displayMessage('#retained-result', retained);
  const resume = $('#resume-recommend');
  resume.hidden = !resumeToken();
  if (panel.hidden) return;
  panel.classList.toggle('running', running);
  panel.classList.toggle('failed', failed);
  const stage = Object.hasOwn(recommendationStages, run.stage) ? recommendationStages[run.stage] : '生成推荐';
  const when = failed && run.completed_at ? ' · ' + date(run.completed_at) : '';
  displayMessage('#recommend-stage', running ? stage + '中…' : stage + '失败' + when);
  displayMessage('#recommend-error', failed ? nonempty(run.error) || '本次未记录具体原因，请重新生成。' : '');
  if (!resume.hidden) {
    const title = run.resume_stage === 'saving' ? '仅重试保存' : '从 ' + recommendationStages[run.resume_stage] + '继续';
    if (resume.textContent !== title) resume.textContent = title;
    resume.title = run.resume_stage === 'saving' ? '仅保存已生成的结果，不再调用模型。' :
      (run.resume_stage === 'search' ? '复用上次的工作分析' : '复用已核实的候选项目') +
      (state.settings.model_provider === 'openai' ? '，后续 API 调用按量计费。' : '，后续分析消耗 Codex 额度。');
  }
}
function recommendationStatus(report) {
  const stats = report.search_stats;
  const errors = Array.isArray(report.errors) ? report.errors : [];
  const skipped = errors.filter(e => e?.code === 'readme_unavailable').length;
  const ranking = errors.some(e => e?.code === 'ranking_failed');
  const incomplete = errors.some(e => !['readme_unavailable','ranking_failed'].includes(e?.code))
    || stats?.queries_succeeded < stats?.queries_attempted;
  const notes = [];
  if (incomplete) notes.push('部分检索未完成，结果可能不全。');
  if (ranking) notes.push('部分候选未能完成模型评估。');
  if (skipped) notes.push(skipped + ' 个候选项目的说明无法核实，已跳过。');
  const summary = nonempty(report.summary);
  if (!report.candidates.length && stats?.queries_attempted > 0 && stats.queries_succeeded === 0) {
    return {title:'GitHub 检索失败', detail:'未取得搜索结果，请稍后重试。'};
  }
  if (!report.candidates.length && ranking && !stats?.evaluated) {
    return {title:'模型评估失败', detail:'已找到候选项目，但未能完成筛选，请稍后重试。'};
  }
  if (incomplete || ranking) {
    return {title:incomplete ? '检索结果不完整' : '模型评估未完成',
      detail:summary || '本轮没有可显示的推荐，请稍后重试。', warning:notes.join('')};
  }
  const noCandidates = stats?.queries_succeeded > 0 && stats.verified === 0;
  const title = noCandidates ? '未找到可核实的候选项目'
    : stats?.evaluated > 0 ? '已评估 ' + stats.evaluated + ' 个项目，暂无合适的推荐' : '暂无合适的项目';
  return {title, detail:summary || '可以稍后再次生成推荐。', warning:notes.join('')};
}
function renderCandidates(){
  const report=state.reports.recommend;
  renderDiscovery(report);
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
  else {
    const status = recommendationStatus(report);
    if (!candidates.length) empty(target, status.title, status.detail);
    else {
      target.append(...candidates.map(c => candidateCard(c)));
      if (rows.length > candidates.length) target.append(el('p','fineprint','只显示至少 '+minimum.toLocaleString()+' Star 的项目。'));
    }
    if (status.warning) target.append(el('p','fineprint',status.warning));
  }
  updateSelection();
}
function renderUsage(){const work=state.reports.context;const target=$('#usage');target.replaceChildren();const evidence=(work?.usage_evidence||[]).filter(e=>e.type==='skill_read'&&Number.isFinite(e.count)&&e.count>0).sort((a,b)=>b.count-a.count);if(!work)empty(target,'尚无使用统计','点击“刷新统计”，读取近期实际 Skill 使用证据。',true);else if(!evidence.length)empty(target,'未识别到 Skill 读取','历史覆盖可能不完整；这不代表你没有使用过 Skill。',true);else{const max=Math.max(...evidence.map(e=>e.count));for(const item of evidence.slice(0,8)){const row=el('div','usage-row');row.append(el('span','usage-name',item.name),el('span','usage-count',item.count+' 次'));const track=el('div','usage-track'),bar=el('span');bar.style.width=Math.max(3,item.count/max*100)+'%';track.append(bar);row.append(track);target.append(row)}}const end=work?.generated_at?new Date(work.generated_at):null;const days=Number(work?.days||work?.coverage?.days||14);if(end&&!Number.isNaN(end.valueOf())&&days>0&&days<=365){const start=work?.window_start||work?.coverage?.start||new Date(end.valueOf()-days*86400000).toISOString();$('#coverage-period').textContent=date(start)+' — '+date(end.toISOString())}else $('#coverage-period').textContent='最近 14 天 · 部分调用证据';}
function renderUpdates() {
  hideStatusTip();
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
let apiModels = [], apiRequested = false, catalogRequest = 0, catalogBusy = false;
function modelStatus(text = '') {
  $('#model-status').textContent = text;
  $('#model-status').hidden = !text;
}
function fillEfforts(preferred = $('#reasoning-effort').value) {
  const select = $('#reasoning-effort');
  const provider = $('#model-provider').value;
  const api = provider === 'openai';
  const draft = $(api ? '#api-choice' : '#codex-model').value || $(api ? '#api-model' : '#custom-model').value.trim();
  const model = validModel(draft) ? draft : state.settings[api ? 'api_model' : 'codex_model'];
  const id = api ? model.replace(/-\d{4}-\d{2}-\d{2}$/, '') : model;
  const options = state.effortOptions[provider]?.[id];
  const order = Object.keys(efforts);
  const supported = Array.isArray(options) ? order.filter(level => options.includes(level)) : [];
  const levels = supported.length ? supported : standardEfforts;
  select.title = supported.length ? '' : '通用档位，当前模型的支持情况尚未核实';
  select.replaceChildren(...levels.map(level => {
    const item = el('option', '', efforts[level]);
    item.value = level;
    return item;
  }));
  const target = order.indexOf(preferred && preferred !== 'default' ? preferred : 'high');
  select.value = levels.filter(level => order.indexOf(level) <= target).at(-1) ?? levels[0];
}
function fillModels(api, selected) {
  const select = $(api ? '#api-choice' : '#codex-model');
  const ids = new Set(api ? apiModels : [defaultModel, ...state.codexModels]);
  const option = (id, label = id) => {
    const item = el('option', '', label);
    item.value = id;
    return item;
  };
  select.replaceChildren();
  if (api) {
    for (const id of new Set([state.settings.api_model, selected])) {
      if (id && !ids.has(id)) select.append(option(id, id + (ids.size ? '（未列出）' : '')));
    }
  }
  if (api) {
    const common = new Set(state.codexModels.filter(id => ids.has(id)));
    for (const [title, rows] of [['Codex 同名模型', [...common]], ['其他 API 模型', [...ids].filter(id => !common.has(id))]]) {
      if (!rows.length) continue;
      const group = el('optgroup');
      group.label = title;
      group.append(...rows.map(id => option(id)));
      select.append(group);
    }
  } else select.append(...[...ids].map(id => option(id)));
  select.append(option('', '输入其他模型 ID…'));
  select.value = api || ids.has(selected) ? selected : '';
}
function resetCatalog() {
  catalogRequest++;
  catalogBusy = false;
  apiRequested = false;
  apiModels = [];
  modelStatus();
}
async function loadModels(refresh = false) {
  const provider = $('#model-provider').value;
  const api = provider === 'openai';
  if (catalogBusy || !state.connected || !state.settingsLoaded || state.saving ||
      !$('#use-codex-model').checked || (!refresh && (!api || apiRequested))) return;
  if (api && (state.removeKey || $('#api-key').value.trim() || state.apiKeySource === 'none')) {
    modelStatus('请先保存 API Key，再加载模型列表。');
    return;
  }
  const request = ++catalogRequest;
  catalogBusy = true;
  if (api) apiRequested = true;
  modelStatus('正在读取模型列表…');
  updateControls();
  try {
    const result = await call('radar_models', {provider, refresh});
    if (request !== catalogRequest) return;
    const ids = Array.isArray(result.models) ? [...new Set(result.models.filter(validModel))] : [];
    if (ids.length) {
      if (api) apiModels = ids;
      else {
        state.codexModels = ids;
        if (isRecord(result.efforts)) state.effortOptions.codex = result.efforts;
        const current = $('#codex-model').value;
        if (current && !ids.includes(current)) $('#custom-model').value = current;
      }
      // Read the selection after the request so a new choice or custom draft survives.
      fillModels(api, $(api ? '#api-choice' : '#codex-model').value);
      if (!api) {
        fillEfforts();
        updateModelFields();
        if (!state.settingsDirty && state.settings.reasoning_effort !== $('#reasoning-effort').value) await snapshot();
      }
    }
    const kept = api ? apiModels.length : state.codexModels.length;
    const error = result.error || (!ids.length && '未读取到可用模型。');
    modelStatus(error ? error + (kept ? ' 已保留上次的列表。' : ' 可手动输入模型 ID。')
      : result.warning || (refresh ? '已刷新 ' + ids.length + ' 个模型。' : ''));
  } catch {
    if (request === catalogRequest) modelStatus('读取模型列表失败，已保留原选项。请稍后刷新。');
  } finally {
    if (request === catalogRequest) {
      catalogBusy = false;
      updateControls();
    }
  }
}
function populateModels() {
  fillModels(false, state.settings.codex_model);
  $('#custom-model').value = $('#codex-model').value ? '' : state.settings.codex_model;
  fillModels(true, state.settings.api_model);
  $('#api-model').value = '';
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
  $('#api-model').hidden = Boolean($('#api-choice').value);
  renderKeyField(enabled && api);
  $('#model-cost').textContent = !enabled ? '仅使用本地规则，不消耗模型额度。'
    : api ? '手动和定时生成均按 OpenAI API 用量单独计费，含补搜每次最多调用模型 3 次。'
    : '手动和定时生成均消耗 Codex 额度，含补搜每次最多调用模型 3 次。';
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
const interestModes = new Map([['auto','自动'],['pin','优先'],['off','关闭']]);
const interestDraft = new Map();
let interestSaving = false, interestFailed = false, interestRevision = 0;

function renderInterests(items) {
  const options = Array.isArray(items) ? items.filter(item =>
    nonempty(item?.id) && nonempty(item.label) && interestModes.has(item.mode)) : [];
  $('#interests').hidden = !options.length;
  const list = $('#interest-list');
  // Stable controls keep keyboard focus through autosaves and background refreshes.
  const controls = [...list.querySelectorAll('select')];
  if (controls.length !== options.length || options.some((item,i) => item.id !== controls[i].dataset.interest)) {
    list.replaceChildren(...options.map(item => {
      const label = el('label');
      const select = el('select');
      select.dataset.interest = item.id;
      for (const [value,name] of interestModes) {
        const option = el('option','',name);
        option.value = value;
        select.append(option);
      }
      select.onchange = () => {
        select.dataset.mode = select.value;
        interestDraft.set(item.id,select.value);
        return saveInterests();
      };
      label.append(el('span'),select);
      return label;
    }));
  }
  options.forEach((item,i) => {
    const label = list.children[i];
    label.firstChild.textContent = item.label;
    const control = label.lastChild;
    control.dataset.mode = control.value = interestDraft.get(item.id) || item.mode;
  });
}

async function saveInterests() {
  if (interestSaving || !interestDraft.size) return;
  interestSaving = true;
  interestFailed = false;
  const status = $('#interest-status');
  status.textContent = '正在保存…';
  status.classList.remove('error');
  $('#retry-interests').hidden = true;
  renderSaveStatus();
  updateControls();
  try {
    while (interestDraft.size) {
      const pending = [...interestDraft];
      const response = await call('radar_interests',{modes:Object.fromEntries(pending)});
      const {interests} = response;
      if (!Array.isArray(interests) || pending.some(([id,mode]) =>
          !interests.some(item => item?.id === id && item.mode === mode))) throw new Error('未确认保存');
      interestRevision++;
      acceptRecommendationRun(response, true);
      for (const [id,mode] of pending) {
        if (interestDraft.get(id) === mode) interestDraft.delete(id);
      }
      renderInterests(interests);
    }
    status.textContent = '已自动保存';
  } catch {
    interestFailed = true;
    status.textContent = '未保存，请重试';
    status.classList.add('error');
    $('#retry-interests').hidden = false;
  } finally {
    interestSaving = false;
    renderSaveStatus();
    updateControls();
  }
}
$('#retry-interests').onclick = saveInterests;

function updateControls() {
  updateHistoryControls();
  renderRecommendationRun();
  const pending = state.busy || state.saving || state.updatingFeedback || Boolean(snapshotRequest);
  $('#refresh').disabled = pending || !embedded;
  $('#retry-interests').disabled = !state.connected || interestSaving;
  $('#retry-settings').disabled = state.saving || !state.connected || !state.settingsLoaded;
  for (const button of document.querySelectorAll('[data-model-refresh]')) {
    button.disabled = catalogBusy || state.saving || !state.connected || !state.settingsLoaded;
    button.setAttribute('aria-busy', String(catalogBusy));
  }
  const saveKey = $('#save-api-key');
  const keyChanged = state.removeKey || Boolean($('#api-key').value.trim());
  saveKey.disabled = state.saving || !state.connected || !state.settingsLoaded || Boolean(snapshotRequest) || $('#key-field').hidden || !keyChanged;
  saveKey.textContent = state.savingKey ? '保存中…' : state.removeKey ? '确认移除' : '保存';
  for (const button of document.querySelectorAll('[data-run]')) {
    button.disabled = pending || recommendationRunning() || !state.connected || !lastRead ||
      (button.dataset.run === 'recommend' && (!state.settingsLoaded || state.settingsDirty || interestDraft.size || missingApiKey()));
  }
  $('#resume-recommend').disabled = $('#recommend').disabled || !resumeToken();
  $('#custom-range').hidden = $('#work-days').value !== 'custom';
  for (const control of document.querySelectorAll('#settings-form select, #settings-form input, #remove-api-key')) {
    control.disabled = state.savingKey || !state.settingsLoaded || (control.id === 'api-key' && state.removeKey) || Boolean(control.closest('#settings-form [hidden]'));
  }
}

function renderSettings(keepForm = false) {
  if (state.settingsLoaded && !state.settingsDirty && !keepForm) {
    $('#work-days').value = workPresets.has(state.settings.work_days) ? String(state.settings.work_days) : 'custom';
    $('#custom-days').value = String(state.settings.work_days);
    $('#repeat-days').value = String(state.settings.repeat_days);
    $('#min-stars').value = String(state.settings.min_stars);
    $('#recommendation-count').value = String(state.settings.recommendation_count);
    $('#use-codex-model').checked = state.settings.use_codex_model;
    $('#model-provider').value = state.settings.model_provider;
    populateModels();
    fillEfforts(state.settings.reasoning_effort);
    $('#recommend-hours').value = String(state.settings.recommend_hours);
    $('#updates-hours').value = String(state.settings.updates_hours);
  }
  updateModelFields();
  renderNextMode();
  $('#version').textContent = '工具雷达 ' + state.version;
  renderSaveStatus();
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

function acceptSnapshot(data, readRevision = interestRevision) {
  if (!isRecord(data?.reports)) throw new Error('工作台数据不完整');
  const warnings = Array.isArray(data.warnings) ? data.warnings.filter(nonempty) : [];
  const legacySettingsError = nonempty(data.scheduler?.error);
  if (legacySettingsError) warnings.push(legacySettingsError);
  if (!interestDraft.size && readRevision === interestRevision) renderInterests(data.interests);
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
  state.effortOptions = isRecord(data.effort_options) ? data.effort_options : {};
  const previousKey = state.apiKeySource;
  acceptKeyStatus(data);
  if (previousKey !== state.apiKeySource || state.catalogRevision !== data.catalog_revision) {
    state.catalogRevision = data.catalog_revision;
    resetCatalog();
    if (state.settingsDirty) fillModels(true, $('#api-choice').value);
  }
  state.settingsLoaded = isRecord(settings) && intervals.has(settings.recommend_hours)
    && intervals.has(settings.updates_hours) && !legacySettingsError;
  if (state.settingsLoaded) state.settings = normalizeSettings(settings);
  else if (!warnings.some(text => text.includes('设置'))) warnings.push('暂时无法读取设置，刷新页面后再试。');

  displayMessage('#data-warnings', [...new Set(warnings)].join(' '));
  state.version = data.version || version;
  // Avoid replacing hundreds of list rows on an unchanged background read.
  const changed = !lastRead || dismissedChanged || previousMinimum !== state.settings.min_stars || JSON.stringify(reports) !== JSON.stringify(state.reports);
  state.reports = reports;
  acceptRecommendationRun(data);
  if (changed) render();
  else renderSettings();
  lastRead = Date.now();
  if (!$('[data-panel="settings"]').hidden) void loadModels();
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
  refreshTimer = window.setTimeout(snapshot, delay ?? (recommendationRunning() ? 4000 : scheduled ? 30000 : 60000));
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
  const readRevision = interestRevision;
  const data = await call('radar_snapshot');
  if (!state.connected) throw new Error('连接中断');
  acceptSnapshot(data, readRevision);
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
    if (saveQueued && state.connected && state.settingsLoaded) void saveSettings();
    updateControls();
    queueRefresh(delay);
  });
  updateControls();
  return snapshotRequest;
}

document.addEventListener('visibilitychange', () => {
  window.clearTimeout(refreshTimer);
  if (document.hidden) { flushPending(); return; }
  if (recommendationRunning() || !state.connected || !$('#connection-error').hidden || Date.now() - lastRead >= 15000) void snapshot();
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

async function waitForJob(id, action) {
  // The backend allows up to 15 minutes for a model-based recommendation.
  const deadline = Date.now() + 16 * 60000;
  for (let attempt = 0; ; attempt++) {
    await new Promise(resolve => setTimeout(resolve, attempt < 5 ? 1500 : 4000));
    while (document.hidden) {
      await new Promise(resolve => document.addEventListener('visibilitychange', resolve, {once: true}));
    }
    const job = await call('radar_job', {job_id: id});
    if (job.status === 'completed') return job;
    if (action === 'recommend') {
      if (job.status === 'failed' || job.status === 'partial') return job;
      if (job.stage && job.stage !== state.recommendationRun?.stage) {
        state.recommendationRun = {status:'running', stage:job.stage};
        renderRecommendationRun();
      }
    }
    if (job.status !== 'running' && job.status !== 'queued') {
      throw new Error(job.error || '任务未完成。请刷新页面查看结果。');
    }
    if (Date.now() >= deadline) throw new Error('任务仍在运行，请稍后刷新查看已保存结果。');
  }
}

async function run(action, query, resume = false) {
  if (state.busy || recommendationRunning() || state.saving || state.updatingFeedback || snapshotRequest || !state.connected || !lastRead) return;
  const recommending = action === 'recommend';
  if (recommending && (!state.settingsLoaded || state.settingsDirty || interestDraft.size || missingApiKey())) return;
  const previous = state.recommendationRun;
  const token = resume && resumeToken();
  if (resume && (!recommending || !token)) return;
  state.busy = true;
  if (recommending) state.recommendationRun = {status:'queued',stage:resume ? previous.resume_stage : 'prepare'};
  updateControls();
  notice({
    recommend: '',
    context: '正在读取近期 Skill 使用记录…',
    inventory: '正在扫描本地工具…',
    discover: '正在搜索 GitHub…',
    updates: '正在检查工具更新…',
  }[action]);
  try {
    let response = await call('radar_run', {action, ...(query ? {query} : {}), ...(token ? {resume_id:token} : {})});
    const queuedAction = response.action || action;
    if (response.job_id) response = await waitForJob(response.job_id, queuedAction);
    const completed = response.action || queuedAction;
    if (recommending) {
      if (response.status === 'failed' || response.status === 'partial') {
        if (response.unstarted && response.error) notice(response.error, true);
        state.recommendationRun = response;
        return;
      }
      state.recommendationRun = null;
    }
    const report = response.result || response;
    state.reports = {...state.reports, [completed]: report};
    render();
    if (completed !== action) notice('之前的任务已完成，请重新发起本次检查。');
    else if (!recommending) notice('本次检查已完成。结果保存在本机。');
  } catch (error) {
    // A transport failure does not prove that a recommendation has stopped.
    if (recommending) state.recommendationRun = previous;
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
$('#resume-recommend').onclick = () => run('recommend', undefined, true);
for (const button of document.querySelectorAll('[data-model-refresh]')) button.onclick = () => loadModels(true);
$('#history-filter').onchange = () => loadHistory(0);
$('#history-prev').onclick = () => loadHistory(Math.max(0,historyView.offset-historyPageSize));
$('#history-next').onclick = () => loadHistory(historyView.offset+historyPageSize);
$('#update-filter').onchange = renderUpdates;
function renderSaveStatus() {
  const label = $('#settings-status');
  label.textContent = !state.settingsLoaded ? '尚未读取设置'
    : state.saving || interestSaving ? '正在保存…'
    : interestFailed ? '长期关注方向未保存'
    : saveFailed ? '设置未保存，请重试'
    : validationMessage || (state.settingsDirty ? '等待自动保存…' : editRevision || interestRevision ? '已自动保存' : '更改自动保存');
  label.classList.toggle('error', Boolean(validationMessage || saveFailed || interestFailed));
  $('#retry-settings').hidden = !saveFailed;
  displayMessage('#unsaved-settings', interestFailed ? '长期关注方向未保存，请到「设置」中展开重试。'
    : saveFailed ? '部分设置未保存，请到「设置」重试。'
    : validationMessage ? '请检查「设置」中的输入。' + validationMessage : '');
}

function readForm() {
  const values = {
    recommend_hours: Number($('#recommend-hours').value),
    updates_hours: Number($('#updates-hours').value),
    use_codex_model: $('#use-codex-model').checked,
    recommendation_count: $('#recommendation-count').valueAsNumber,
    min_stars: $('#min-stars').valueAsNumber,
    repeat_days: Number($('#repeat-days').value),
    work_days: $('#work-days').value === 'custom' ? $('#custom-days').valueAsNumber : Number($('#work-days').value),
    model_provider: $('#model-provider').value,
    codex_model: $('#codex-model').value || $('#custom-model').value.trim(),
    api_model: $('#api-choice').value || $('#api-model').value.trim(),
    reasoning_effort: $('#reasoning-effort').value,
  };
  // A partial number or a custom option awaiting input must not block other settings.
  validationMessage = '';
  function check(field, valid, message) {
    if (valid) return;
    values[field] = state.settings[field];
    validationMessage ||= message;
  }
  for (const provider of ['codex','openai']) {
    const field = provider === 'codex' ? 'codex_model' : 'api_model';
    const active = values.use_codex_model && values.model_provider === provider;
    check(field, validModel(values[field]), active ? '请填写有效的模型 ID，切勿输入 API 密钥。' : '');
  }
  check('work_days', Number.isInteger(values.work_days) && values.work_days >= 1 && values.work_days <= 365,
    '工作分析范围需为 1–365 天的整数。');
  check('repeat_days', repeatIntervals.has(values.repeat_days), '请选择重复推荐间隔。');
  check('min_stars', Number.isSafeInteger(values.min_stars) && values.min_stars >= 0, '最低 Star 数需为非负整数，填 0 表示不限。');
  check('recommendation_count', Number.isInteger(values.recommendation_count) && values.recommendation_count >= 1 && values.recommendation_count <= 30,
    '推荐数量需为 1–30 的整数。');
  for (const field of ['recommend_hours','updates_hours']) check(field, intervals.has(values[field]), '请选择支持的巡检周期。');
  return values;
}

function flushPending() {
  if (saveTimer !== undefined) return saveSettings();
}

async function saveSettings(withKey = false) {
  window.clearTimeout(saveTimer);
  saveTimer = undefined;
  if (!state.settingsLoaded) return;
  if (state.saving || snapshotRequest || !state.connected) {
    if (!withKey) saveQueued = true;
    return;
  }
  saveQueued = false;
  const revision = editRevision;
  const values = readForm();
  const changed = Object.keys(values).some(field => values[field] !== state.settings[field]);
  if (!withKey && !changed && !saveFailed) {
    state.settingsDirty = Boolean(validationMessage);
    renderSaveStatus();
    updateControls();
    return;
  }
  // Only the dedicated key button can send or remove credentials.
  const key = withKey ? $('#api-key').value.trim() : '';
  if (withKey) {
    if (state.removeKey) values.remove_api_key = true;
    else if (!/^sk-[!-~]{1,315}$/.test(key)) {
      notice('请填写 sk- 开头的 API Key，不能含空格，最多 318 个字符。', true);
      $('#api-key').focus();
      if (changed) void saveSettings();
      return;
    }
  }
  state.saving = true;
  state.savingKey = withKey;
  renderSaveStatus();
  updateControls();
  try {
    if (key) values.api_key_encrypted = await encryptKey(key);
    const response = await call('radar_settings', values);
    if (!isRecord(response.settings) || (key && response.api_key_source !== 'saved')
      || (values.remove_api_key && !['env','none'].includes(response.api_key_source))) {
      throw new Error('未收到保存确认');
    }
    if (withKey) {
      clearKeyDraft();
      resetCatalog();
      state.catalogRevision = response.catalog_revision;
      notice(key ? 'API Key 已保存。' : '已移除本机保存的 API Key。');
    }
    acceptKeyStatus(response);
    acceptRecommendationRun(response, true);
    const previousMinimum = state.settings.min_stars;
    state.settings = normalizeSettings(response.settings);
    if (previousMinimum !== state.settings.min_stars) renderCandidates();
    saveFailed = false;
    state.settingsDirty = revision !== editRevision || Boolean(validationMessage);
  } catch {
    if (withKey) notice(window.crypto?.subtle ? '密钥保存失败，请重试。' : '当前窗口不支持加密，密钥未发送。请更新客户端或使用本机环境变量。', true);
    if (changed || !withKey) {
      state.settingsDirty = true;
      saveFailed = true;
    }
  } finally {
    state.saving = state.savingKey = false;
    renderSettings(!withKey);
    if (saveQueued) void saveSettings();
    else if (!$('[data-panel="settings"]').hidden && !state.settingsDirty) void loadModels();
    queueRefresh(state.connected ? undefined : nextRetry);
  }
}

window.addEventListener('pagehide', () => { flushPending(); clearKeyDraft(); });
$('#settings-form').onsubmit = event => { event.preventDefault(); return flushPending(); };
$('#retry-settings').onclick = () => saveSettings();
$('#save-api-key').onclick = () => saveSettings(true);
$('#remove-api-key').onclick = () => {
  state.removeKey = !state.removeKey;
  updateModelFields();
  updateControls();
};
$('#api-key').oninput = $('#api-key').onchange = () => {
  renderKeyField(!$('#key-field').hidden);
  updateControls();
};
for (const input of document.querySelectorAll('#settings-form select, #settings-form input:not([type=password])')) {
  function changed(delay) {
    if (!state.settingsLoaded || state.savingKey) return;
    editRevision++;
    state.settingsDirty = true;
    validationMessage = '';
    if (input.id === 'model-provider' || input.id === 'use-codex-model') {
      if (catalogBusy) apiRequested = false;
      catalogRequest++;
      catalogBusy = false;
      modelStatus();
    }
    // Returning to manual entry must not silently save a previous hidden draft.
    if (input.id === 'api-choice' && input.value) $('#api-model').value = '';
    if (input.id === 'codex-model' && input.value) $('#custom-model').value = '';
    if (['model-provider','codex-model','custom-model','api-choice','api-model'].includes(input.id)) {
      fillEfforts();
    }
    updateModelFields();
    renderSaveStatus();
    updateControls();
    window.clearTimeout(saveTimer);
    saveQueued = false;
    if (delay) saveTimer = window.setTimeout(() => saveSettings(), 400);
    else return saveSettings();
  }
  input.onchange = () => changed(false);
  if (input.type === 'number' || input.type === 'text') {
    input.oninput = () => changed(true);
    input.onblur = flushPending;
  }
}

render();
if (embedded) await snapshot();
else {
  updateConnection('预览 · 未连接', false);
  notice('界面预览尚未连接本机服务。请从 Codex 工具雷达入口打开。');
}
