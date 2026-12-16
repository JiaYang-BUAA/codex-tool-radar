import assert from 'node:assert/strict';
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {JSDOM} from 'jsdom';
import {webcrypto} from 'node:crypto';
const html=await readFile('index.html','utf8');
const dom=new JSDOM(html,{url:'https://local-ui.invalid'});
const calls=[];
const timers = new Map();
let timerId = 0;
const firstWindow = dom.window;
Object.defineProperty(firstWindow.crypto,'subtle',{value:webcrypto.subtle, configurable:true});
Object.defineProperty(firstWindow, 'parent', {value: {}});
Object.defineProperty(firstWindow.document, 'hidden', {value: false, writable: true});
firstWindow.setTimeout = (fn, delay) => {
  timers.set(++timerId, {fn, delay});
  return timerId;
};
firstWindow.clearTimeout = id => timers.delete(id);

let savedSettings={recommend_hours:24,updates_hours:72};
const reports={recommend:{generated_at:'2026-11-19T04:00:00Z',candidates:[{skill_name:'sample-skill',skill_url:'https://github.com/example/tool/blob/main/skills/sample/SKILL.md',full_name:'example/tool',html_url:'https://github.com/example/tool',stargazers_count:42,description:'Repository description must not appear',skill_description:'<script>evil()</script> 帮助处理文档。',reason:'适合处理最近的文档修订。第二句不应显示。',checked_at:'2026-11-19T04:00:00Z'}]},context:{generated_at:'2026-11-19T04:00:00Z',coverage:{db_threads_examined:5},usage_evidence:[{type:'skill_read',name:'fluent-simulation',count:4},{type:'skill_read_failed_attempt',name:'failed-skill',count:99},{type:'mcp_tool',name:'mcp',count:5}]},updates:{results:[{name:'test',status:'update_available',kind:'skill'},{name:'broken',status:'check_failed',kind:'mcp'}]}};
const historyItems = [
  {full_name:'example/tool',project_name:'Research Assistant',times_recommended:3,project_description:'提取论文表格并整理成可编辑的工作簿。',project_url:'https://github.com/example/tool',at:'2026-12-12T09:30:00Z',stargazers_count:42,feedback:'shown'},
  {full_name:'example/workflow',project_name:'Local Workflow Assistant',times_recommended:1,project_description:'在本机批量整理文件。',project_url:'https://github.com/example/workflow',at:'2026-12-11T03:10:00Z',stargazers_count:1200,feedback:'shown'},
  {full_name:'example/science',project_name:'Simulation Toolkit',times_recommended:2,project_description:'绘制仿真结果，对比多组计算数据。',at:'2026-12-09T02:10:00Z',stargazers_count:550,feedback:'accepted'},
  {full_name:'example/large',project_name:'Large Project',project_description:'大型项目资料管理。',at:null,stargazers_count:12345,feedback:'shown'}
];
const modelInfo = {dismissed_repos:[],api_key_source:'none',codex_models:['gpt-6.2-sol','gpt-6.3-astra','gpt-6.3-astra','<invalid>'],api_key_configured:false};
modelInfo.effort_options = {
  openai:{'gpt-6.3-astra':['low','medium','high','xhigh','max'], 'gpt-5.1':['none','low','medium','high'], 'gpt-4.1':['default']},
  codex:{'gpt-6.3-astra':['low','medium','high']},
};
let privateKey;
class FakeApp{addEventListener(){}getHostContext(){return {theme:'light'}}async connect(){}async callServerTool(args){calls.push(args);let data;if(args.name==='radar_snapshot')data={reports,settings:savedSettings,version:'0.9.2',...modelInfo};else if(args.name==='radar_run')data={job_id:'job',status:'running',action:args.arguments.action};else if(args.name==='radar_job')data={status:'completed',action:'recommend',result:reports.recommend};else if(args.name==='radar_key_public'){
  const pair=await webcrypto.subtle.generateKey({name:'RSA-OAEP',modulusLength:3072,
    publicExponent:new Uint8Array([1,0,1]),hash:'SHA-256'},true,['encrypt','decrypt']);
  const {kty,n,e}=await webcrypto.subtle.exportKey('jwk',pair.publicKey);
  privateKey=pair.privateKey;
  data={jwk:{kty,n,e}};
}else if(args.name==='radar_models'){
  data={models:args.arguments.provider==='openai'?['gpt-6.3-astra','api-only','api-only','sk-private','<invalid>']:['gpt-6.3-astra']};
}else if(args.name==='radar_interests'){
  const modes=args.arguments.modes;
  modelInfo.interests=modelInfo.interests.map(item=>({...item,mode:modes[item.id] ?? item.mode}));
  data={interests:modelInfo.interests};
}else if(args.name==='radar_history'){
  const {offset,limit,filter}=args.arguments;
  const matching=historyItems.filter(item => filter==='all' || item.feedback==='rejected');
  data={items:matching.slice(offset,offset+limit),total:matching.length};
}else if(args.name==='radar_feedback'){
  const {repo,dismissed}=args.arguments;
  const row=historyItems.find(item => item.full_name.toLowerCase()===repo.toLowerCase());
  assert.ok(row);
  row.feedback=dismissed?'rejected':args.arguments.useful?'accepted':'shown';
  modelInfo.dismissed_repos=historyItems.filter(item=>item.feedback==='rejected').map(item=>item.full_name.toLowerCase());
  data={dismissed_repos:modelInfo.dismissed_repos,feedback:row.feedback};
}else if(args.name==='radar_settings'){
  const {api_key_encrypted,remove_api_key,...rest}=args.arguments;
  if(api_key_encrypted) Object.assign(modelInfo,{api_key_source:'saved',api_key_configured:true});
  if(remove_api_key) Object.assign(modelInfo,{api_key_source:'none',api_key_configured:false});
  savedSettings=rest;
  data={settings:savedSettings,...modelInfo};
}
return {structuredContent:data}}}
reports.recommend.work_days=7;
reports.recommend.candidates.push(
 {project_name:'Local Workflow Assistant',project_url:'https://github.com/example/workflow',project_description:'在本机整理工作资料并执行重复处理，提供可检查的操作记录。',reason:'适合日常批量整理工作资料。后面的句子不显示。',stargazers_count:0,full_name:'example/workflow'},
 {project_name:'Scientific-Data-Processing-and-Validation-Toolkit-With-A-Long-Name',project_url:'https://github.com/example/science',project_description:'用于处理科学计算输出、检查表格和绘制研究图形。',reason:'适合处理仿真输出。',stargazers_count:null,full_name:'example/science'},
 {project_name:'Large Project',project_url:'javascript:evil()',project_description:'测试未知链接被阻止，较大 Star 数按紧凑格式显示。',stargazers_count:12345,full_name:'example/large'},
 {project_name:' ',skill_name:'',full_name:''}
);
const raw=(await readFile('app.js','utf8')).replace(/^import .*;\r?\n/gm,'');
const AsyncFunction=Object.getPrototypeOf(async function(){}).constructor;
const harness=new AsyncFunction('window','document','App','OpenAIExtensions','applyDocumentTheme','applyHostStyleVariables','setTimeout','setInterval',raw+'\nreturn {state,render,snapshot,run,app};');
const api=await harness(dom.window,dom.window.document,FakeApp,class{},()=>{},()=>{},resolve=>{resolve();return 0},()=>0);
assert.equal(api.state.connected, true);
assert.equal(calls.filter(c => c.name === 'radar_snapshot').length, 1);
assert.equal(timers.size, 1);
const d=dom.window.document;
const settled = () => new Promise(resolve=>setImmediate(resolve));
assert.equal(d.querySelector('#save-settings'),null);
assert.equal(d.querySelector('#coverage-detail'),null);
assert.equal(d.querySelector('#updates-note').hidden,true);
assert.doesNotMatch(d.body.textContent,/未核实不等于没有更新|按实际 Skill 读取次数统计|插件缓存包含历史版本/);
reports.updates.deferred_ids=['demo','demo2'];
await api.snapshot();
assert.match(d.querySelector('#updates-note').textContent,/2 项待检查/);
delete reports.updates.deferred_ids;
await api.snapshot();
assert.equal(d.querySelector('#updates-note').hidden,true);
assert.equal(d.querySelector('#key-field').hidden,true);
assert.equal(d.querySelector('#api-key').disabled,true);
assert.equal(d.querySelector('#use-codex-model').checked,true);
assert.equal(api.state.settings.use_codex_model,true);
assert.equal(d.querySelector('#model-provider').value,'codex');
assert.equal(d.querySelector('#codex-model').value,'gpt-6.2-sol');
assert.deepEqual(Array.from(d.querySelector('#codex-model').options,o=>o.value),['gpt-6.2-sol','gpt-6.3-astra','']);
assert.equal(d.querySelector('#reasoning-effort').value,'high');
assert.match(d.querySelector('#next-recommend-mode').textContent,/gpt-6.2-sol.*推理强度 高.*Codex 额度/);
assert.equal(api.state.settings.recommendation_count,8);
assert.equal(d.querySelector('#recommendation-count').value,'8');
assert.match(d.querySelector('#recommendation-count-help').textContent,/手动和定时生成均适用/);
assert.match(d.querySelector('#recommendation-count-help').textContent,/较少时会少于设置值/);
assert.equal(d.querySelector('#last-recommend-mode').textContent,'上一份推荐：本地规则');
assert.match(d.querySelector('#model-cost').textContent,/手动和定时.*消耗 Codex 额度/);
assert.match(d.querySelector('#model-data').textContent,/近期对话标题/);
assert.match(d.querySelector('#model-data').textContent,/GitHub.*通用关键词/);
assert.match(d.querySelector('#model-data').textContent,/刷新页面和检查更新不调用模型/);
reports.recommend.recommendation_mode='codex';await api.snapshot();
assert.equal(d.querySelector('#last-recommend-mode').textContent,'上一份推荐：Codex 模型分析');
assert.equal(d.querySelector('#use-codex-model').checked,true);
delete reports.recommend.recommendation_mode;await api.snapshot();
assert.equal(d.querySelector('.candidate-title').textContent,'sample-skill');
assert.equal(d.querySelector('.candidate-title').href,reports.recommend.candidates[0].skill_url);
assert.equal(d.querySelector('.candidate-footer'),null);
assert.equal(d.querySelector('#search-form'),null);
assert.equal(d.querySelector('#recommend-time'),null);
assert.equal(d.querySelector('#recommend-basis'),null);
assert.ok(d.querySelector('.candidate-description').textContent.includes('帮助处理文档'));
assert.ok(!d.querySelector('#candidates').textContent.includes('Repository description'));
assert.ok(!d.querySelector('#candidates').textContent.includes('example/tool'));
assert.ok(!d.querySelector('#candidates').textContent.includes('Stars'));
assert.ok(!d.querySelector('#candidates').textContent.includes('11/19'));
assert.ok(d.querySelector('.candidate-scenario').textContent.includes('适合处理最近的文档修订。'));
assert.ok(!d.querySelector('.candidate-scenario').textContent.includes('第二句'));
assert.equal(d.querySelectorAll('.candidate script').length,0);
const cards=[...d.querySelectorAll('.candidate')];
assert.equal(cards.length,4);
const copyInstall = d.querySelector('#copy-install');
const selectAll = d.querySelector('#select-all');
const promptField = d.querySelector('#install-prompt');
const beforeCopy = calls.length;
assert.equal(copyInstall.disabled,true);
assert.equal(cards[3].querySelector('.install-choice'),null);
cards[0].querySelector('.install-choice').click();
cards[1].querySelector('.install-choice').click();
assert.equal(selectAll.indeterminate,true);
assert.equal(d.querySelector('#selection-count').textContent,'已选 2 项');
let clipboardText = '';
Object.defineProperty(firstWindow.navigator,'clipboard',{value:{writeText:async text=>{clipboardText=text}}});
await copyInstall.onclick();
assert.ok(clipboardText.includes(reports.recommend.candidates[0].skill_url));
assert.ok(clipboardText.includes('https://github.com/example/workflow'));
assert.doesNotMatch(clipboardText,/example\/science|example\/large|javascript:|evil|文档修订/);
assert.equal(promptField.hidden,true);
assert.match(d.querySelector('#copy-result').textContent,/已复制/);
selectAll.click();
assert.equal(selectAll.checked,true);
firstWindow.navigator.clipboard.writeText=async()=>{throw new Error('restricted')};
await copyInstall.onclick();
assert.equal(promptField.hidden,false);
assert.ok(promptField.value.includes('https://github.com/example/science'));
assert.equal(promptField.selectionEnd,promptField.value.length);
assert.equal(calls.length,beforeCopy);
selectAll.click();
assert.equal(promptField.value,'');
assert.equal(copyInstall.disabled,true);
assert.equal(cards[0].querySelector('.star-value').textContent,'42');
assert.match(cards[0].querySelector('.candidate-stars').title,/仓库 example\/tool.*不代表单个 Skill/);
assert.equal(cards[1].querySelector('.candidate-title').textContent,'Local Workflow Assistant');
assert.equal(cards[1].querySelector('.candidate-title').href,'https://github.com/example/workflow');
assert.ok(cards[1].querySelector('.candidate-description').textContent.includes('在本机整理工作资料'));
assert.equal(cards[1].querySelector('.star-value').textContent,'0');
assert.ok(!cards[1].querySelector('.candidate-stars').title.includes('尚未核实'));
assert.equal(cards[2].querySelector('.star-value').textContent,'—');
assert.match(cards[2].querySelector('.candidate-stars').title,/尚未核实/);
assert.equal(cards[3].querySelector('.star-value').textContent,'12.3K');
assert.match(cards[3].querySelector('.candidate-stars').title,/12,345/);
assert.equal(cards[3].querySelector('.candidate-title').tagName,'SPAN');
assert.equal(d.querySelectorAll('.usage-row').length,1);
assert.equal(d.querySelector('.usage-count').textContent,'4 次');
assert.match(d.querySelector('#coverage-period').textContent,/11\/05|11-05/);
assert.match(d.querySelector('#updates-list').textContent,/发现更新/);
assert.match(d.querySelector('#updates-list').textContent,/检查失败/);
reports.updates.results.push({name:'retired',status:'unverifiable',kind:'skill',error_type:'SourcePathMissing',checked_this_run:false});
await api.snapshot();
assert.match(d.querySelector('#updates-list').textContent,/找不到原目录/);
assert.match(d.querySelector('#updates-list').textContent,/上次结果/);
reports.updates.results.unshift(...Array.from({length:284},(_,i)=>({name:'unknown-'+i,status:'unknown_source',kind:'skill'})));
reports.recommend.errors=[{repo:'test/missing',code:'readme_unavailable'}];
await api.snapshot();
const filter=d.querySelector('#update-filter');
assert.equal(d.querySelectorAll('.update-row').length,3);
assert.match(d.querySelector('.update-row').textContent,/发现更新/);
assert.match(d.querySelector('#candidates').textContent,/1 个候选项目的说明无法核实/);
const projectReport = reports.recommend;
const resultBox = d.querySelector('#candidates');
const readmeIssue = {repo:'test/missing',code:'readme_unavailable'};
const stats = {queries_attempted:12,queries_succeeded:12,verified:31,evaluated:31,rounds:2};
const showResult = async (errors, search_stats, candidates=[]) => {
  reports.recommend = {...projectReport, candidates, errors, search_stats, summary:'本轮没有符合工作需求的项目。<img src=x>'};
  await api.snapshot();
  assert.equal(resultBox.querySelector('img'),null);
  return resultBox.textContent;
};
const legacyResult = await showResult([readmeIssue]);
assert.match(legacyResult,/暂无合适的项目.*本轮没有符合工作需求的项目。.*1 个候选项目的说明无法核实/);
assert.doesNotMatch(legacyResult,/失败|未完成|未完整|稍后重试/);
assert.match(await showResult([],stats),/已评估 31 个项目.*暂无合适的推荐/);
assert.match(await showResult([readmeIssue],{...stats,verified:0,evaluated:0}),/未找到可核实的候选项目.*已跳过/);
assert.match(await showResult([{code:'search_failed'}],{...stats,queries_succeeded:0,verified:0,evaluated:0}),/GitHub 检索失败/);
assert.match(await showResult([{code:'ranking_failed'}],{...stats,evaluated:0}),/模型评估失败/);
assert.match(await showResult([{error:'legacy'}]),/检索结果不完整/);
assert.match(await showResult([{code:'network_budget'},readmeIssue],stats),/部分检索未完成.*已跳过/);
assert.match(await showResult([{code:'search_incomplete'},{code:'ranking_failed'}],stats,projectReport.candidates),/部分检索未完成.*部分候选未能完成模型评估/);
assert.equal(resultBox.querySelectorAll('.candidate').length,4);
reports.recommend = projectReport;
await api.snapshot();
for(const [value,length] of [['updates',1],['all',287],['unknown',286],['attention',3]]){
  filter.value=value;
  filter.onchange();
  assert.equal(d.querySelectorAll('.update-row').length,length);
}
reports.updates.results.splice(0,284);
const extraStatuses=['up_to_date','different_unverified','local_modified','local_modified_upstream_changed','installed_ahead','unknown_source'];
reports.updates.results.push(...extraStatuses.map(status=>({name:status,status,kind:'skill'})));
filter.value='all';
await api.snapshot();
const visibleTips=()=>d.querySelectorAll('.status-tip:not([hidden])');
for (const where of ['#update-summary','#updates-list']) {
  const labels=d.querySelectorAll(where+' .badge');
  assert.equal(labels.length,9);
  for (const label of labels) {
    const tip=d.getElementById(label.getAttribute('aria-describedby'));
    assert.equal(tip.getAttribute('role'),'tooltip');
    assert.doesNotMatch(tip.textContent,/无法识别此状态/);
    label.dispatchEvent(new firstWindow.MouseEvent('mouseenter'));
    assert.equal(visibleTips().length,1);
    assert.equal(tip.hidden,false);
    label.dispatchEvent(new firstWindow.MouseEvent('mouseleave'));
    assert.equal(tip.hidden,true);
  }
}
assert.equal(d.querySelectorAll('.status-tip').length,9);
const statusLabel=d.querySelector('#update-summary .badge');
statusLabel.focus();
assert.match(visibleTips()[0].textContent,/GitHub 上有新版本/);
d.dispatchEvent(new firstWindow.KeyboardEvent('keydown',{key:'Escape'}));
assert.equal(visibleTips().length,0);
d.querySelector('.update-row .badge').click();
assert.equal(visibleTips().length,1);
d.querySelector('#updates-list').dispatchEvent(new firstWindow.Event('scroll'));
assert.equal(visibleTips().length,0);
reports.updates.results.splice(3);
filter.value='attention';
await api.snapshot();
delete reports.recommend.errors;
await api.run('recommend');
assert.equal(calls.find(c=>c.name==='radar_run').arguments.action,'recommend');
d.querySelector('#recommend-hours').value='168';
d.querySelector('#recommend-hours').onchange();
d.querySelector('#updates-hours').value='0';
d.querySelector('#recommendation-count').value='12';
d.querySelector('#recommendation-count').oninput();
await api.snapshot();
assert.equal(d.querySelector('#recommendation-count').value,'12');
d.querySelector('#use-codex-model').checked=true;
d.querySelector('#use-codex-model').onchange();
assert.equal(d.querySelector('.toggle-state').textContent,'开启');
assert.equal(d.querySelector('#last-recommend-mode').textContent,'上一份推荐：本地规则');
await settled();
assert.deepEqual(calls.filter(c=>c.name==='radar_settings').at(-1).arguments,{recommend_hours:168,updates_hours:0,use_codex_model:true,recommendation_count:12,min_stars:0,work_days:7,repeat_days:0,model_provider:'codex',codex_model:'gpt-6.2-sol',api_model:'gpt-6.2-sol',reasoning_effort:'high'});
assert.equal(api.state.settings.recommend_hours,168);
assert.equal(api.state.settings.updates_hours,0);
assert.equal(api.state.settingsDirty,false);
assert.equal(api.state.settings.use_codex_model,true);
assert.equal(api.state.settings.recommendation_count,12);
await api.snapshot();
assert.equal(d.querySelector('#use-codex-model').checked,true);
assert.equal(d.querySelector('#recommendation-count').value,'12');
assert.equal(d.querySelector('.toggle-state').textContent,'开启');
const previousRuns=calls.filter(c=>c.name==='radar_run').length;
await api.snapshot();
assert.equal(calls.filter(c=>c.name==='radar_run').length,previousRuns);
const change = (selector,value) => {
  const control=d.querySelector(selector);
  control.value=value;
  control.onchange();
};

assert.equal(d.querySelector('#min-stars').value,'0');
assert.equal(d.querySelector('#work-days').value,'7');
assert.equal(d.querySelector('#recommend-heading').textContent,'为近 7 天工作推荐');
assert.equal(d.querySelector('#custom-days').disabled,true);
assert.equal(d.querySelector('#repeat-days').value,'0');
assert.deepEqual([...d.querySelector('#repeat-days').options].map(o=>o.value),['0','7','30','90','-1']);
assert.deepEqual([...d.querySelector('#work-days').options].map(o=>o.value),['1','3','7','14','30','custom']);
assert.equal(calls.some(c=>c.name==='radar_history'),false);
change('#work-days','custom');
assert.equal(d.querySelector('#custom-days').disabled,false);
for (const invalid of ['','-1','0','366','3.4']) {
  change('#custom-days',invalid);
  const before=calls.length;
  await settled();
  assert.equal(calls.length,before);
  assert.match(d.querySelector('#settings-status').textContent,/1–365/);
}
change('#custom-days','22');
assert.equal(d.querySelector('#recommend-heading').textContent,'为近 7 天工作推荐');
change('#repeat-days','-1');
await api.snapshot();
assert.equal(d.querySelector('#custom-days').value,'22');
assert.equal(d.querySelector('#repeat-days').value,'-1');
await settled();
await api.snapshot();
assert.equal(savedSettings.work_days,22);
assert.equal(d.querySelector('#recommend-heading').textContent,'为近 22 天工作推荐');
assert.match(d.querySelector('#last-recommend-mode').textContent,/近 7 天$/);
assert.equal(savedSettings.repeat_days,-1);
assert.equal(d.querySelector('#work-days').value,'custom');
assert.equal(d.querySelector('#custom-days').value,'22');
for(const [work,repeat] of [[365,90],[30,30],[1,7],[7,0]]) {
  if(work===365) change('#custom-days','365');
  else change('#work-days',String(work));
  change('#repeat-days',String(repeat));
  await settled();
  assert.equal(savedSettings.work_days,work);
  assert.equal(d.querySelector('#recommend-heading').textContent,'为近 '+work+' 天工作推荐');
  assert.equal(savedSettings.repeat_days,repeat);
}
assert.equal(d.querySelector('#custom-days').disabled,true);

const historyTab=d.querySelector('[data-tab="history"]');
const workspaceTab=d.querySelector('[data-tab="workspace"]');
const historyFilter=d.querySelector('#history-filter');
const historyList=d.querySelector('#history-list');
const historyRows=()=>historyList.querySelectorAll('article');
const dashboardRows=()=>d.querySelectorAll('#candidates article');
const hideFirst=()=>dashboardRows()[0].querySelector('.feedback-button').onclick();
change('#work-days','14');
await settled();
dashboardRows()[0].querySelector('.install-choice').click();
await hideFirst();
assert.equal(copyInstall.disabled,true);
assert.deepEqual(calls.at(-1),{name:'radar_feedback',arguments:{repo:'example/tool',dismissed:true}});
assert.equal(dashboardRows().length,3);
await api.snapshot();
assert.equal(dashboardRows().length,3);
assert.equal(d.querySelector('#work-days').value,'14');
await historyTab.onclick();
assert.deepEqual(calls.at(-1),{name:'radar_history',arguments:{offset:0,limit:30,filter:'all'}});
assert.equal(historyRows().length,4);
assert.equal(historyRows()[0].querySelector('.candidate-title').href,'https://github.com/example/tool');
assert.deepEqual([...historyList.querySelectorAll('.history-count')].map(n=>n.textContent),
  ['推荐 3 次','推荐 1 次','推荐 2 次','推荐次数未知']);
assert.equal(d.querySelector('#candidates .history-count'),null);
assert.equal(historyRows()[2].querySelector('.candidate-title').href,'https://github.com/example/science');
assert.doesNotMatch(historyRows()[3].textContent,/1970|时间未记录/);
await historyRows()[1].querySelector('.useful').onclick();
assert.equal(historyRows()[1].querySelector('.useful').getAttribute('aria-pressed'),'true');
await historyRows()[1].querySelector('.useful').onclick();
assert.equal(historyRows()[1].querySelector('.useful').getAttribute('aria-pressed'),'false');
historyFilter.value='dismissed';
await historyFilter.onchange();
assert.equal(historyRows().length,1);
assert.equal(historyRows()[0].querySelector('button').textContent,'恢复推荐');
assert.equal(historyRows()[0].querySelector('.history-count').textContent,'推荐 3 次');
await historyRows()[0].querySelector('button').onclick();
assert.equal(historyRows().length,0);
assert.equal(dashboardRows().length,4);
historyFilter.value='all';
await historyFilter.onchange();
historyItems.push(...Array.from({length:27},(_,i)=>({full_name:'example/item-'+i,feedback:'shown'})));
await d.querySelector('#refresh').onclick();
assert.equal(historyRows().length,30);
assert.equal(d.querySelector('#history-prev').disabled,true);
await d.querySelector('#history-next').onclick();
assert.equal(historyRows().length,1);
assert.equal(d.querySelector('#history-next').disabled,true);
await d.querySelector('#history-prev').onclick();
historyItems.splice(4);
workspaceTab.onclick();
const request=api.app.callServerTool.bind(api.app);
api.app.callServerTool=async()=>{throw new Error('test failure')};
await historyTab.onclick();
assert.match(historyList.textContent,/暂时无法读取/);
workspaceTab.onclick();
await hideFirst();
assert.equal(dashboardRows().length,4);
assert.match(d.querySelector('#notice').textContent,/未确认/);
api.app.callServerTool=request;
await historyTab.onclick();
assert.equal(historyRows().length,4);
workspaceTab.onclick();
assert.equal(d.querySelector('#work-days').value,'14');
change('#work-days','7');
await settled();

for (const value of ['', '-1', '1.2', '9007199254740992']) {
  const before = calls.length;
  change('#min-stars', value);
  await settled();
  assert.equal(calls.length, before);
}
for (const [value, expected] of [[42,2],[43,1],[12345,1],[12346,0],[0,4]]) {
  change('#min-stars', String(value));
  await settled();
  assert.equal(savedSettings.min_stars, value);
  assert.equal(d.querySelector('#project-total').textContent,String(expected));
  assert.equal(d.querySelectorAll('#candidates .candidate').length,expected);
  await api.snapshot();
  assert.equal(d.querySelector('#min-stars').value,String(value));
}
assert.equal(calls.filter(c=>c.name==='radar_run').length,previousRuns);
change('#codex-model','gpt-6.3-astra');
const strength = d.querySelector('#reasoning-effort');
const levels = () => Array.from(strength.options,o=>o.value);
assert.deepEqual(levels(),['low','medium','high']);
change('#reasoning-effort','medium');
change('#model-provider','openai');
await settled();
assert.equal(d.querySelector('#api-field').hidden,false);
assert.equal(d.querySelector('#codex-model').disabled,true);
assert.match(d.querySelector('#model-cost').textContent,/OpenAI API.*单独计费/);
assert.match(d.querySelector('#api-info').textContent,/未配置/);
assert.equal(d.querySelector('#key-field').hidden,false);
const keyField = d.querySelector('#api-key');
const removeKey = d.querySelector('#remove-api-key');
const saveKey = d.querySelector('#save-api-key');
assert.equal(keyField.nextElementSibling,saveKey);
assert.equal(saveKey.disabled,true);
assert.equal(saveKey.textContent,'保存');
assert.equal(keyField.type,'password');
assert.equal(keyField.disabled,false);
assert.equal(removeKey.hidden,true);
assert.equal(d.querySelector('#api-choice').value,'gpt-6.2-sol');
change('#api-choice','');
assert.equal(d.querySelector('#api-model').disabled,false);
for (const bad of ['', 'sk-test-only','SK-test-only','invalid: model','a'.repeat(101)]) {
  const before=calls.length;
  change('#api-model',bad);
  await settled();
  assert.equal(calls.length,before);
  assert.match(d.querySelector('#settings-status').textContent,/模型 ID/);
}
change('#api-model','api-model-test');
await api.snapshot();
assert.equal(d.querySelector('#api-model').value,'api-model-test');
await settled();
assert.equal(savedSettings.codex_model,'gpt-6.3-astra');
assert.equal(savedSettings.api_model,'api-model-test');
assert.equal(savedSettings.reasoning_effort,'medium');
assert.equal(savedSettings.model_provider,'openai');
assert.equal(d.querySelector('#recommend').disabled,true);
await api.run('recommend');
assert.equal(calls.filter(c=>c.name==='radar_run').length,previousRuns);
const testKey = 'sk-' + 'notARealKey'.repeat(28);
for (const invalid of ['sk-', 'foo', 'sk-with space', 'sk-中文', 'sk-'+'a'.repeat(316)]) {
  change('#api-key',invalid);
  const previousCalls = calls.length;
  await saveKey.onclick();
  assert.equal(calls.length,previousCalls);
  assert.match(d.querySelector('#notice').textContent,/请填写 sk-/);
}
change('#api-key',testKey);
change('#model-provider','codex');
assert.equal(keyField.value,'');
assert.equal(keyField.disabled,true);
change('#model-provider','openai');
change('#api-key',testKey);
d.querySelector('#use-codex-model').checked=false;
d.querySelector('#use-codex-model').onchange();
assert.equal(keyField.value,'');
assert.equal(d.querySelector('#key-field').hidden,true);
d.querySelector('#use-codex-model').checked=true;
d.querySelector('#use-codex-model').onchange();
change('#api-key',testKey);
d.querySelector('[data-tab="settings"]').onclick();
d.querySelector('[data-tab="workspace"]').onclick();
assert.equal(keyField.value,'');
await settled();
await d.querySelector('[data-tab="settings"]').onclick();
change('#api-key',testKey);
change('#recommendation-count','13');
await settled();
assert.equal(keyField.value,testKey);
assert.equal(calls.filter(c=>c.name==='radar_settings').at(-1).arguments.api_key_encrypted,undefined);
const priorToCrypto = calls.length;
Object.defineProperty(firstWindow.crypto,'subtle',{value:undefined});
await saveKey.onclick();
assert.match(d.querySelector('#notice').textContent,/不支持加密/);
assert.equal(calls.length,priorToCrypto);
Object.defineProperty(firstWindow.crypto,'subtle',{value:webcrypto.subtle});
const previousHandler=api.app.callServerTool.bind(api.app);
api.app.callServerTool = async args => {
  if (args.name === 'radar_settings') throw new Error(testKey);
  return previousHandler(args);
};
await saveKey.onclick();
assert.equal(d.querySelector('#notice').textContent.includes(testKey),false);
assert.equal(d.querySelector('#recommend').disabled,true);
api.app.callServerTool = previousHandler;
assert.equal(saveKey.disabled,false);
const submission=saveKey.onclick();
assert.equal(saveKey.disabled,true);
assert.equal(saveKey.textContent,'保存中…');
saveKey.click();
await submission;

assert.equal(saveKey.disabled,true);
assert.match(d.querySelector('#notice').textContent,/API Key 已保存/);
assert.equal(calls.filter(c=>c.name==='radar_run').length,previousRuns);
assert.equal(calls.filter(c=>c.name==='radar_key_public').length,2);
const payload = calls.filter(c=>c.name==='radar_settings').at(-1).arguments;
assert.ok(payload.api_key_encrypted);
assert.equal(JSON.stringify(calls).includes(testKey),false);
const plaintext = await webcrypto.subtle.decrypt({name:'RSA-OAEP'},privateKey,Buffer.from(payload.api_key_encrypted,'base64'));
assert.equal(new TextDecoder().decode(plaintext),testKey);
assert.equal(keyField.value,'');
assert.equal(d.querySelector('#recommend').disabled,false);
assert.equal(removeKey.hidden,false);
assert.equal(JSON.stringify(api.state).includes(testKey),false);
await new Promise(resolve=>setImmediate(resolve));
const apiPicker = d.querySelector('#api-choice');
const reloadModels = d.querySelector('#api-field [data-model-refresh]');
assert.deepEqual([...apiPicker.options].map(o=>o.value),['api-model-test','gpt-6.3-astra','api-only','']);
assert.equal(apiPicker.value,'api-model-test');
assert.equal(d.querySelector('#api-model').hidden,true);
change('#api-choice','gpt-6.3-astra');
assert.deepEqual(levels(),['low','medium','high','xhigh','max']);
change('#reasoning-effort','max');
await settled();
assert.equal(savedSettings.reasoning_effort,'max');
await api.snapshot();
await reloadModels.onclick();
assert.equal(strength.value,'max');
assert.match(d.querySelector('#next-recommend-mode').textContent,/极高（max）/);
change('#model-provider','codex');
await settled();
assert.deepEqual(levels(),['low','medium','high']);
assert.equal(savedSettings.reasoning_effort,'high');
change('#model-provider','openai');
await settled();
change('#api-choice','');
change('#api-model','gpt-5.1-2025-11-13');
await settled();
assert.deepEqual(levels(),['none','low','medium','high']);
change('#reasoning-effort','none');
await settled();
change('#api-choice','gpt-6.3-astra');
await settled();
assert.equal(savedSettings.reasoning_effort,'low');
change('#api-choice','');
change('#api-model','gpt-4.1');
await settled();
assert.deepEqual(levels(),['default']);
assert.equal(savedSettings.reasoning_effort,'default');
change('#api-choice','api-only');
assert.deepEqual(levels(),['low','medium','high','xhigh']);
change('#reasoning-effort','medium');
await settled();
await reloadModels.onclick();
assert.equal(apiPicker.value,'api-only');
assert.deepEqual(calls.at(-1).arguments,{provider:'openai',refresh:true});
const priorModelCall=api.app.callServerTool;
api.app.callServerTool=async()=>({structuredContent:{error:'读取失败',models:[]}});
await reloadModels.onclick();
assert.match(d.querySelector('#model-status').textContent,/保留/);
assert.equal(apiPicker.value,'api-only');
api.app.callServerTool=priorModelCall;
change('#api-choice','');
assert.equal(d.querySelector('#api-model').value,'');
assert.equal(strength.value,'medium');
change('#api-model','other-draft');
await settled();
await reloadModels.onclick();
assert.equal(apiPicker.value,'');
assert.equal(d.querySelector('#api-model').value,'other-draft');
change('#api-model','api-model-test');
await settled();
assert.equal(savedSettings.api_model,'api-model-test');
assert.match(d.querySelector('#api-info').textContent,/已在本机保存/);
await api.snapshot();
assert.equal(keyField.value,'');
removeKey.onclick();
assert.equal(keyField.disabled,true);
assert.match(d.querySelector('#api-info').textContent,/保存后移除/);
removeKey.onclick();
assert.equal(keyField.disabled,false);
await settled();
assert.equal(calls.at(-1).arguments.remove_api_key,undefined);
assert.equal(calls.at(-1).arguments.api_key_encrypted,undefined);
const replacement = 'sk-'+'z'.repeat(315);
change('#api-key',replacement);
assert.equal(removeKey.hidden,true);
await saveKey.onclick();
const replaced = calls.filter(c=>c.name==='radar_settings').at(-1).arguments;
assert.equal(replaced.remove_api_key,undefined);
assert.equal(JSON.stringify(calls).includes(replacement),false);
const decrypted = await webcrypto.subtle.decrypt({name:'RSA-OAEP'},privateKey,Buffer.from(replaced.api_key_encrypted,'base64'));
assert.equal(new TextDecoder().decode(decrypted),replacement);
assert.equal(keyField.value,'');
removeKey.onclick();
assert.equal(saveKey.disabled,false);
assert.equal(saveKey.textContent,'确认移除');
await saveKey.onclick();
assert.equal(calls.at(-1).arguments.remove_api_key,true);
assert.equal(removeKey.hidden,true);
assert.equal(d.querySelector('#recommend').disabled,true);
modelInfo.api_key_source='env';
modelInfo.api_key_configured=true;
await api.snapshot();
assert.equal(d.querySelector('#recommend').disabled,false);
assert.match(d.querySelector('#next-recommend-mode').textContent,/OpenAI API.*api-model-test.*按量计费/);
assert.match(d.querySelector('#api-info').textContent,/使用环境变量/);
Object.assign(reports.recommend,{recommendation_mode:'openai',model:'api-model-test',reasoning_effort:'medium'});
await api.snapshot();
assert.match(d.querySelector('#next-recommend-mode').textContent,/上次和下次/);
delete reports.recommend.work_days;
await api.snapshot();
assert.equal(d.querySelector('#last-recommend-mode').hidden,false);
assert.match(d.querySelector('#last-recommend-mode').textContent,/近 14 天$/);
reports.recommend.work_days=7;
await api.snapshot();
assert.equal(d.querySelector('#last-recommend-mode').hidden,true);
change('#model-provider','codex');
change('#codex-model','');
assert.equal(d.querySelector('#custom-model').disabled,false);
change('#custom-model','custom-model-id');
await settled();
await api.snapshot();
assert.equal(d.querySelector('#custom-model').value,'custom-model-id');
assert.equal(d.querySelector('#last-recommend-mode').hidden,false);
assert.match(d.querySelector('#last-recommend-mode').textContent,/OpenAI API.*api-model-test.*推理强度 中/);
assert.match(d.querySelector('#next-recommend-mode').textContent,/Codex.*custom-model-id/);
d.querySelector('#use-codex-model').checked=false;
d.querySelector('#use-codex-model').onchange();
await settled();
assert.equal(calls.filter(c=>c.name==='radar_settings').at(-1).arguments.use_codex_model,false);
await api.snapshot();
assert.equal(d.querySelector('#use-codex-model').checked,false);
assert.equal(d.querySelector('#model-options').hidden,true);
assert.match(d.querySelector('#next-recommend-mode').textContent,/本地规则/);
for(const invalid of ['0','31','1.5','']){
 const before=calls.filter(c=>c.name==='radar_settings').length;
 d.querySelector('#recommendation-count').value=invalid;
 d.querySelector('#recommendation-count').onchange();
 await settled();
 assert.equal(calls.filter(c=>c.name==='radar_settings').length,before);
 assert.match(d.querySelector('#settings-status').textContent,/1–30/);
}
for(const valid of [1,30]){
 d.querySelector('#recommendation-count').value=String(valid);
 d.querySelector('#recommendation-count').onchange();
 await settled();
 assert.equal(calls.filter(c=>c.name==='radar_settings').at(-1).arguments.recommendation_count,valid);
 await api.snapshot();
 assert.equal(d.querySelector('#recommendation-count').value,String(valid));
}
const countInput=d.querySelector('#recommendation-count');
const writes=()=>calls.filter(c=>c.name==='radar_settings');
const nBefore=writes().length;
for(const v of ['1','16']) {countInput.value=v;countInput.oninput();}
assert.equal(writes().length,nBefore);
const deferred=[...timers.values()].filter(t=>t.delay===400);
assert.equal(deferred.length,1);
await deferred[0].fn();
assert.equal(savedSettings.recommendation_count,16);
countInput.onchange();
await settled();
assert.equal(writes().length,nBefore+1);
countInput.value='13';
countInput.oninput();
workspaceTab.onclick();
await settled();
assert.equal(savedSettings.recommendation_count,13);
const beforeAuto=api.app.callServerTool.bind(api.app);
let unlock;
api.app.callServerTool = async args=>{
  if(args.name==='radar_settings'&&!unlock) await new Promise(resolve=>{unlock=resolve});
  return beforeAuto(args);
};
change('#work-days','14');
assert.equal(countInput.disabled,false);
change('#work-days','3');
change('#work-days','30');
unlock();
await settled();
assert.equal(savedSettings.work_days,30);
assert.equal(writes().length,nBefore+4);
api.app.callServerTool=async args=>{
  if(args.name==='radar_settings')throw Error('offline');
  return beforeAuto(args);
};
change('#work-days','7');
await settled();
assert.equal(d.querySelector('#retry-settings').hidden,false);
assert.equal(d.querySelector('#unsaved-settings').hidden,false);
assert.equal(d.querySelector('#recommend-heading').textContent,'为近 30 天工作推荐');
assert.equal(d.querySelector('#work-days').value,'7');
api.app.callServerTool=beforeAuto;
await d.querySelector('#retry-settings').onclick();
assert.equal(savedSettings.work_days,7);
assert.equal(d.querySelector('#retry-settings').hidden,true);
assert.equal(d.querySelector('#unsaved-settings').hidden,true);
selectAll.click();
const pendingRead = api.snapshot();
change('#min-stars','30');
await pendingRead;
await settled();
assert.equal(savedSettings.min_stars,30);
assert.equal(d.querySelector('#selection-count').textContent,'已选 1 项');
await copyInstall.onclick();
assert.doesNotMatch(promptField.value,/workflow|science/);
selectAll.click();
change('#min-stars','0');
await settled();
// Consecutive refreshes must share a single request.
const originalCall = api.app.callServerTool.bind(api.app);
let releaseRead;
let started = 0;
api.app.callServerTool = () => {
  started++;
  return new Promise(resolve => { releaseRead = resolve; });
};
const firstRead = api.snapshot();
const secondRead = api.snapshot();
assert.equal(started, 1);
assert.equal(d.querySelector('#save-api-key').disabled, true);
releaseRead({structuredContent: {reports, settings: null, warnings: ['推荐记录已损坏。']}});
await Promise.all([firstRead, secondRead]);
assert.match(d.querySelector('#data-warnings').textContent, /推荐记录已损坏/);
assert.equal(d.querySelector('#save-api-key').disabled, true);
assert.equal(d.querySelector('#recommend').disabled, true);
assert.equal(d.querySelector('#recommendation-count').disabled, true);
await settled();
assert.equal(started, 1);
api.app.callServerTool = originalCall;
await api.snapshot();
assert.equal(d.querySelector('#data-warnings').hidden, true);
assert.equal(d.querySelector('#recommendation-count').disabled, false);

// A read failure keeps the last rendered reports. Recovery never runs a paid action.
const runsBeforeFailure = calls.filter(c => c.name === 'radar_run').length;
const priorTitle = d.querySelector('.candidate-title');
api.app.callServerTool = async () => { throw new Error('unavailable'); };
await d.querySelector('#refresh').onclick();
assert.equal(d.querySelector('#connection-error').hidden, false);
assert.equal(d.querySelector('.candidate-title'), priorTitle);
assert.equal(d.querySelector('#refresh').disabled, false);
assert.equal(timers.size, 1);
assert.equal([...timers.values()][0].delay, 2000);
api.app.callServerTool = originalCall;
await [...timers.values()][0].fn();
assert.equal(d.querySelector('#connection-error').hidden, true);
assert.equal(d.querySelector('.candidate-title'), priorTitle);
assert.equal(calls.filter(c => c.name === 'radar_run').length, runsBeforeFailure);

d.hidden = true;
d.dispatchEvent(new firstWindow.Event('visibilitychange'));
assert.equal(timers.size, 0);
api.app.onclose();
assert.equal(api.state.connected, false);
assert.equal(d.querySelector('#recommend').disabled, true);
assert.equal(timers.size, 0);
change('#work-days','3');
let connectAttempts = 0;
api.app.connect = async () => {
  if (++connectAttempts === 1) throw new Error('Host initializing');
};
d.hidden = false;
d.dispatchEvent(new firstWindow.Event('visibilitychange'));
await api.snapshot();
assert.equal(connectAttempts, 1);
assert.equal(api.state.connected, false);
assert.equal(d.querySelector('#refresh').disabled, false);
await d.querySelector('#refresh').onclick();
await settled();
assert.equal(savedSettings.work_days,3);
assert.equal(connectAttempts, 2);
assert.equal(api.state.connected, true);
assert.equal(timers.size, 1);
assert.equal(calls.filter(c => c.name === 'radar_run').length, runsBeforeFailure);
assert.equal(d.querySelector('#recommend').disabled, false);

// A legacy host can supply a complete tool result as part of the handshake.
const legacyDom = new JSDOM(html, {url: 'https://legacy.invalid'});
Object.defineProperty(legacyDom.window, 'parent', {value: {}});
class LegacyHost extends FakeApp {
  async connect() {
    this.ontoolresult({structuredContent: {reports, settings: savedSettings}});
  }
  async callServerTool() {
    assert.fail('Unexpected initial request for an already supplied snapshot');
  }
}
const legacy = await harness(legacyDom.window, legacyDom.window.document, LegacyHost, class {}, () => {}, () => {});
assert.equal(legacy.state.settingsLoaded, true);
assert.equal(legacyDom.window.document.querySelector('#connection-error').hidden, true);
legacyDom.window.close();

// A version-only initial tool result still requires the first data read.
const coldDom = new JSDOM(html, {url: 'https://cold.invalid'});
Object.defineProperty(coldDom.window, 'parent', {value: {}});
let coldReads = 0;
class ColdHost extends FakeApp {
  async connect() {
    this.ontoolresult({structuredContent: {version: '0.9.2'}});
  }
  async callServerTool() {
    coldReads++;
    if (coldReads === 1) throw new Error('Unavailable');
    return {structuredContent: {reports, settings: savedSettings}};
  }
}
const cold = await harness(coldDom.window, coldDom.window.document, ColdHost, class {}, () => {}, () => {});
assert.equal(cold.state.settingsLoaded, false);
assert.equal(coldDom.window.document.querySelector('#recommendation-count').disabled, true);
assert.equal(coldDom.window.document.querySelector('#recommend').disabled, true);
await coldDom.window.document.querySelector('#settings-form').onsubmit({preventDefault() {}});
assert.equal(coldReads, 1);
await coldDom.window.document.querySelector('#refresh').onclick();
assert.equal(coldReads, 2);
assert.equal(cold.state.settingsLoaded, true);
assert.equal(coldDom.window.document.querySelector('#recommend').disabled, false);
coldDom.window.close();

// Reopening or refreshing a failed recommendation must never trigger another paid call.
{
  const retryDom = new JSDOM(html, {url: 'https://resume.invalid'});
  const w = retryDom.window;
  Object.defineProperty(w, 'parent', {value: {}});
  Object.defineProperty(w.document, 'hidden', {value: false});
  let delay;
  w.setTimeout = (_,ms) => {delay=ms; return 1;};
  const get = selector => w.document.querySelector(selector);
  const report = {generated_at:'2026-11-19T04:00:00Z',candidates:projectReport.candidates};
  const failed = {status:'failed',stage:'ranking',completed_at:'2026-11-20T05:00:00Z',error:'API 请求超时。<img src=x>',
    can_resume:true,resume_stage:'ranking',resume_id:'a'.repeat(32)};
  const snapshot = {reports:{recommend:report}, settings:{recommend_hours:0,updates_hours:0},
    recommendation_run:failed};
  const starts=[], phases=[], jobs=[];
  class RetryHost extends FakeApp {
    async callServerTool({name,arguments:args}) {
      let data;
      if (name==='radar_snapshot') data=snapshot;
      else if (name==='radar_run') {
        starts.push(args);
        data={job_id:'jid',action:'recommend',status:'queued'};
      } else if (name==='radar_job') {
        phases.push(get('#recommend-stage').textContent);
        data=jobs.shift();
        assert.ok(data);
      } else if (name==='radar_settings') {
        snapshot.settings=args;
        snapshot.recommendation_run={...failed,can_resume:false};
        data={settings:args,recommendation_run:snapshot.recommendation_run};
      } else assert.fail('Unexpected '+name);
      return {structuredContent:data};
    }
  }
  const retry=await harness(w,w.document,RetryHost,class{},()=>{},()=>{},resolve=>resolve(),()=>0);
  const resume=get('#resume-recommend');
  const generate=get('#recommend');
  const stage=get('#recommend-stage');
  const retained=get('#retained-result');
  assert.match(stage.textContent,/AI 筛选失败.*11\/20/);
  assert.match(get('#recommend-error').textContent,/超时/);
  assert.equal(get('#recommend-error img'),null);
  assert.match(retained.textContent,/上次成功结果.*2026\/11\/19/);
  assert.equal(get('#project-total').textContent,'4');
  assert.match(resume.textContent,/从 AI 筛选继续/);
  assert.equal(resume.hidden,false);
  assert.equal(resume.disabled,false);
  assert.equal(generate.textContent,'重新生成');
  await get('#refresh').onclick();
  assert.equal(get('#notice').textContent,'页面已刷新。');
  assert.match(stage.textContent,/筛选失败/);
  snapshot.recommendation_run={status:'running',stage:'search'};
  await retry.snapshot();
  assert.match(stage.textContent,/GitHub 检索中/);
  assert.equal(delay,4000);
  assert.ok(generate.disabled && resume.hidden);
  await generate.onclick();
  snapshot.recommendation_run={status:'failed'};
  snapshot.reports.recommend=null;
  await retry.snapshot();
  assert.ok(retained.hidden && resume.hidden && get('#candidates').hidden);
  assert.match(get('#recommend-error').textContent,/未记录/);
  await resume.onclick();
  assert.equal(starts.length,0);
  snapshot.reports.recommend=report;
  snapshot.recommendation_run={...failed,resume_stage:'search'};
  await retry.snapshot();
  assert.match(resume.textContent,/从 GitHub 检索继续/);
  const count=get('#recommendation-count');
  count.value='0';
  await count.onchange();
  assert.ok(resume.disabled && generate.disabled);
  await resume.onclick();
  assert.equal(starts.length,0);
  count.value='12';
  await count.onchange();
  assert.ok(resume.hidden && !generate.disabled);
  snapshot.recommendation_run=failed;
  await retry.snapshot();
  jobs.push({status:'running',stage:'ranking'},{status:'running',stage:'extra_search'},
    {status:'running',stage:'extra_ranking'},{status:'completed',result:report});
  snapshot.recommendation_run={...failed,status:'partial',stage:'extra_ranking'};
  const attempt=resume.onclick();
  await resume.onclick();
  await attempt;
  assert.deepEqual(starts,[{action:'recommend',resume_id:failed.resume_id}]);
  assert.match(phases.join(' '),/AI 筛选中.*GitHub 补搜中.*AI 补充筛选中/);
  assert.match(retained.textContent,/已保留本轮已选项目/);
  assert.ok(get('#notice').hidden);
  assert.equal(resume.hidden,false);
  jobs.push({status:'running',stage:'planning'}, {status:'running',stage:'search'}, failed);
  snapshot.recommendation_run=failed;
  await generate.onclick();
  assert.match(phases.join(' '),/分析近期工作中.*GitHub 检索中/);
  assert.deepEqual(starts[1],{action:'recommend'});
  assert.equal(get('#project-total').textContent,'4');
  snapshot.recommendation_run={...failed,resume_stage:'extra_search'};
  await retry.snapshot();
  assert.match(resume.textContent,/从 GitHub 补搜继续/);
  snapshot.recommendation_run={...failed,resume_stage:'saving'};
  await retry.snapshot();
  assert.equal(resume.textContent,'仅重试保存');
  assert.match(resume.title,/不再调用模型/);
  jobs.push({status:'running',stage:'saving'},{status:'completed',result:report});
  snapshot.recommendation_run={status:'completed'};
  await resume.onclick();
  assert.match(phases.at(-1),/保存推荐中/);
  assert.ok(retained.hidden && resume.hidden && get('#recommend-run').hidden);
  assert.equal(generate.textContent,'生成推荐');
  assert.equal(starts.length,3);
  w.close();
}

// Old snapshots omit both features. A newer snapshot can add them without reloading the app.
assert.equal(d.querySelector('#interests').hidden,true);
assert.equal(d.querySelector('#discovery').hidden,true);
assert.equal(d.querySelector('.candidate-source'),null);
modelInfo.interests=[{id:'cad',label:'参数化建模',mode:'auto'},{id:'render',label:'三维渲染',mode:'pin'}];
const discoveryExample=reports.recommend;
discoveryExample.candidates[0].discovery_channels=['long_term','tools'];
discoveryExample.candidates[1].discovery_channels=['recent'];
discoveryExample.candidates[2].discovery_channels=['trending'];
discoveryExample.candidates[3].discovery_channels=['tools'];
discoveryExample.discovery_log=[
  {repo:'example/tool',channels:['long_term','tools'],stage:'selected',reason:'适合近期工作'},
  {repo:'other/Mesh',channels:['recent'],stage:'filtered',reason:'已安装 <img src=x>'},
  {repo:'example/skipped',channels:['trending'],stage:'not_selected',reason:'功能重复'}
];
discoveryExample.search_stats={titles_analyzed:122,pool_size:230};
await api.snapshot();
assert.equal(d.querySelector('#interests').hidden,false);
assert.deepEqual([...d.querySelectorAll('#candidates .candidate-source')].map(n=>n.textContent),
  ['长期关注','近期工作','热门新项目','工具增强']);
assert.match(d.querySelector('.candidate-source').title,/长期关注.*工具增强/);
const details=d.querySelector('#discovery');
assert.equal(details.hidden,false);
assert.match(d.querySelector('#discovery-stats').textContent,/122.*230/);
assert.equal(d.querySelectorAll('.discovery-entry').length,0);
details.open=true;
details.ontoggle();
assert.equal(d.querySelectorAll('.discovery-entry').length,3);
const discoveryQuery=d.querySelector('#discovery-query');
discoveryQuery.value=' meSH ';
discoveryQuery.oninput();
assert.equal(d.querySelectorAll('.discovery-entry').length,1);
assert.match(d.querySelector('.discovery-entry').textContent,/other[/]Mesh.*已过滤.*近期工作.*已安装/);
assert.equal(d.querySelector('.discovery-entry img'),null);
discoveryQuery.value='nothing';
discoveryQuery.oninput();
assert.match(d.querySelector('#discovery-log').textContent,/没有匹配/);
discoveryQuery.value='';
details.open=false;
const interestControls=d.querySelectorAll('#interest-list select');
assert.deepEqual([...interestControls].map(item=>item.value),['auto','pin']);
const interestWrites=()=>calls.filter(call=>call.name==='radar_interests');
const interestHandler=api.app.callServerTool.bind(api.app);
let releaseInterest;
api.app.callServerTool=async args=>{
  if(args.name==='radar_interests' && !releaseInterest)await new Promise(resolve=>{releaseInterest=resolve});
  return interestHandler(args);
};
const runsAtStart=calls.filter(c=>c.name==='radar_run').length;
change('[data-interest="cad"]','pin');
change('[data-interest="cad"]','auto');
change('[data-interest="cad"]','off');
change('[data-interest="render"]','auto');
assert.equal(d.querySelector('#recommend').disabled,true);
await api.snapshot();
assert.equal(interestControls[0].value,'off');
releaseInterest();
await settled();
assert.deepEqual(interestWrites().map(call=>call.arguments),[{modes:{cad:'pin'}},{modes:{cad:'off',render:'auto'}}]);
assert.equal(interestControls[0],d.querySelector('[data-interest="cad"]'));
assert.equal(d.querySelector('#recommend').disabled,false);
api.app.callServerTool=async args=>{
  if(args.name==='radar_interests')throw new Error('private-err');
  return interestHandler(args);
};
change('[data-interest="render"]','pin');
await settled();
await api.snapshot();
assert.equal(interestControls[1].value,'pin');
assert.equal(d.querySelector('#retry-interests').hidden,false);
assert.match(d.querySelector('#interest-status').textContent,/未保存/);
assert.doesNotMatch(d.body.textContent,/private-err/);
api.app.callServerTool=interestHandler;
await d.querySelector('#retry-interests').onclick();
assert.deepEqual(interestWrites().at(-1).arguments,{modes:{render:'pin'}});
assert.equal(d.querySelector('#retry-interests').hidden,true);
assert.equal(d.querySelector('#recommend').disabled,false);
assert.equal(calls.filter(c=>c.name==='radar_run').length,runsAtStart);
assert.match(d.querySelector('.settings-note').textContent,/关闭 Codex 也会继续检查/);
savedSettings={recommend_hours:0,updates_hours:0};
delete reports.recommend.recommendation_mode;
delete reports.recommend.model;
delete reports.recommend.reasoning_effort;
await api.snapshot();
const built=await readFile('app.html','utf8');
const logo=(await readFile('../assets/radar.svg','utf8')).trim();
assert.ok(built.includes(logo));
d.querySelector('script').remove();
d.querySelector('style').textContent=await readFile('style.css','utf8');
d.querySelector('.brand-mark').innerHTML=logo;
d.querySelector('#notice').textContent='视觉回归测试数据；此文件不包含在插件交付包中。';
d.querySelector('#notice').hidden=false;
await mkdir('shots',{recursive:true});
await writeFile('shots/project-fixture.html',dom.serialize(),'utf8');
historyItems[1].feedback='rejected';
await historyTab.onclick();
await writeFile('shots/history-fixture.html',dom.serialize(),'utf8');
d.querySelector('[data-tab="settings"]').onclick();
for (const input of d.querySelectorAll('input')) {
  if(input.type==='checkbox') input.toggleAttribute('checked',input.checked);
  else if(input.type!=='password') input.setAttribute('value',input.value);
}
for (const option of d.querySelectorAll('option')) option.toggleAttribute('selected', option.selected);
await writeFile('shots/settings-fixture.html',dom.serialize(),'utf8');
Object.assign(modelInfo,{api_key_source:'none',api_key_configured:false});
savedSettings.model_provider='openai';
await api.snapshot();
for (const option of d.querySelectorAll('option')) option.toggleAttribute('selected', option.selected);
assert.equal(keyField.value,'');
await writeFile('shots/api-fixture.html',dom.serialize(),'utf8');
console.log('PASS: source labels, discovery details and search, interest autosave and retry, nine update tooltips, install prompt and clipboard fallback, autosave and retry, history/dismissals and recovery, repeat interval, work range, inline save button, encrypted key round trip, no-key fallback, key removal and replacement, startup, host retry, visibility, request coalescing, settings lock, warnings, recommendation count legacy default 8, 1–30 integer validation, persisted reload and both bounds; Codex/API model selection, key status, custom model validation, reasoning strength, actual report mode, quota copy, project cards, usage and updates.');
dom.window.close();
