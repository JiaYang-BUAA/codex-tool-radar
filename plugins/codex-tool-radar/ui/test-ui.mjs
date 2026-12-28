import assert from 'node:assert/strict';
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {JSDOM} from 'jsdom';
import {webcrypto} from 'node:crypto';
const html=await readFile('index.html','utf8');
const uiVersion = JSON.parse(await readFile('package.json','utf8')).version;
const dom=new JSDOM(html,{url:'https://local-ui.invalid'});
assert.equal(dom.window.document.querySelector('#version').textContent,'工具雷达 '+uiVersion);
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

let savedSettings={recommend_hours:24,updates_hours:72,auto_update:true,repeat_days:0};
const reports={recommend:{generated_at:'2026-11-19T04:00:00Z',candidates:[{times_recommended:1,skill_name:'sample-skill',project_url:'https://github.com/example/tool',skill_url:'https://github.com/example/tool/blob/main/skills/sample/SKILL.md',full_name:'example/tool',html_url:'https://github.com/example/tool',stargazers_count:42,description:'Repository description must not appear',skill_description:'<script>evil()</script> 帮助处理文档。',reason:'适合处理最近的文档修订。第二句不应显示。',checked_at:'2026-11-19T04:00:00Z'}]},context:{generated_at:'2026-11-19T04:00:00Z',coverage:{db_threads_examined:5},usage_evidence:[{type:'skill_read',name:'fluent-simulation',count:4},{type:'skill_read_failed_attempt',name:'failed-skill',count:99},{type:'mcp_tool',name:'mcp',count:5}]},updates:{results:[{name:'test',status:'update_available',kind:'skill'},{name:'broken',status:'check_failed',kind:'mcp'}]}};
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
// Give legacy test rows matching local entries, without assigning them trusted IDs.
function fakeSnapshot() {
  const seen = new Set();
  const results = reports.updates.results.map((item,index)=>{
    const id = item.id && !seen.has(item.id) ? item.id : 'fixture-' + index;
    seen.add(id);
    return {...item,id};
  });
  const installed = {items:results.map(({id,name,kind})=>({id,name,kind})),refreshing:false};
  return {reports:{...reports,updates:{...reports.updates,results}},installed,settings:savedSettings,version:uiVersion,...modelInfo};
}
class FakeApp{addEventListener(){}getHostContext(){return {theme:'light'}}async connect(){}async callServerTool(args){calls.push(args);let data;if(args.name==='radar_snapshot')data=fakeSnapshot();else if(args.name==='radar_installed')data=fakeSnapshot().installed;else if(args.name==='radar_run')data={job_id:'job',status:'running',action:args.arguments.action};else if(args.name==='radar_job')data={status:'completed',action:'recommend',result:reports.recommend};else if(args.name==='radar_key_public'){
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
}else if(args.name==='radar_recommendation_seen'){
  data={seen:true};
}else if(args.name==='radar_settings'){
  const {api_key_encrypted,remove_api_key,...rest}=args.arguments;
  if(api_key_encrypted) Object.assign(modelInfo,{api_key_source:'saved',api_key_configured:true});
  if(remove_api_key) Object.assign(modelInfo,{api_key_source:'none',api_key_configured:false});
  savedSettings={...savedSettings,...rest};
  for(const field of Object.keys(savedSettings)) {
    if(field.includes('_planning_') && savedSettings[field]==='') delete savedSettings[field];
  }
  data={settings:savedSettings,...modelInfo};
}
return {structuredContent:data}}}
reports.recommend.work_days=7;
reports.recommend.candidates.push(
 {times_recommended:3,project_name:'Local Workflow Assistant',project_url:'https://github.com/example/workflow',project_description:'在本机整理工作资料并执行重复处理，提供可检查的操作记录。',reason:'适合日常批量整理工作资料。后面的句子不显示。',stargazers_count:0,full_name:'example/workflow'},
 {project_name:'Scientific-Data-Processing-and-Validation-Toolkit-With-A-Long-Name',project_url:'https://github.com/example/science',project_description:'用于处理科学计算输出、检查表格和绘制研究图形。',reason:'适合处理仿真输出。',stargazers_count:null,full_name:'example/science'},
 {project_name:'Large Project',project_url:'javascript:evil()',project_description:'测试未知链接被阻止，较大 Star 数按紧凑格式显示。',stargazers_count:12345,full_name:'example/large'},
 {project_name:' ',skill_name:'',full_name:''}
);
const glyphs=(await readFile('motion.js','utf8')).replace(/^export /gm,'');
// Keep the cue timers separate from the synthetic network and autosave clocks below.
const raw='const {setMotion,flashMotion}=((setTimeout,clearTimeout)=>{'+glyphs+
  '\nreturn {setMotion,flashMotion};})(globalThis.setTimeout,globalThis.clearTimeout);\n'+
  (await readFile('app.js','utf8')).replace(/^import .*;\r?\n/gm,'');
const AsyncFunction=Object.getPrototypeOf(async function(){}).constructor;
const harness=new AsyncFunction('window','document','App','OpenAIExtensions','applyDocumentTheme','applyHostStyleVariables','setTimeout','setInterval',raw+'\nreturn {state,render,snapshot,run,app};');
const api=await harness(dom.window,dom.window.document,FakeApp,class{},()=>{},()=>{},resolve=>{resolve();return 0},()=>0);
assert.equal(api.state.connected, true);
assert.equal(calls.filter(c => c.name === 'radar_snapshot').length, 1);
assert.equal(timers.size, 1);
const d=dom.window.document;
const headingVersion = d.querySelector('.brand-title h1 + #brand-version');
assert.equal(headingVersion.textContent, 'v' + uiVersion);
assert.equal(d.querySelector('#version').textContent, '工具雷达 ' + headingVersion.textContent.slice(1));
const settled = () => new Promise(resolve=>setImmediate(resolve));
assert.equal(d.querySelector('#save-settings'),null);
assert.equal(d.querySelector('#coverage-detail'),null);
assert.equal(d.querySelector('#updates-note').hidden,true);
const apiUsage = {
  run_id:'api1', started_at:'2026-12-12T04:00:00Z', provider:'openai', model:'gpt-6.3-astra', status:'completed',
  calls:[
    {at:'2026-12-12T04:00:01Z', stage:'planning', status:'completed', model:'gpt-6.3-astra',
      input_tokens:2320, cached_input_tokens:1024, cache_write_tokens:0, output_tokens:530, reasoning_tokens:200,
      total_tokens:2850, estimated_usd:0.0319776},
    {at:'2026-12-12T04:00:21Z', stage:'ranking', status:'completed',
      input_tokens:5000, cached_input_tokens:0, cache_write_tokens:25, output_tokens:2000, reasoning_tokens:110,
      total_tokens:7000, estimated_usd:0.12005},
  ],
};
const codexUsage = {
  run_id:'codex1', started_at:'2026-12-11T04:00:00Z', provider:'codex', model:'gpt-6.2-sol', status:'failed',
  calls:[
    {...apiUsage.calls[0], at:'2026-12-11T04:00:01Z', model:'gpt-6.2-sol', estimated_usd:0.0079944},
    {at:'2026-12-11T04:00:18Z', stage:'extra_ranking', status:'failed', model:'sk-unknown', input_tokens:null, total_tokens:null, estimated_usd:null},
  ],
};
{
  const panel = d.querySelector('#model-usage');
  const placeholder = d.querySelector('#usage-empty');
  const overview = d.querySelector('#calls-overview');
  const provider = d.querySelector('#calls-provider');
  const status = d.querySelector('#calls-status');
  const tab = d.querySelector('[data-tab="calls"]');
  const page = d.querySelector('#calls');
  const first = () => d.querySelector('.usage-run');
  const list = () => [...d.querySelectorAll('.usage-run')].filter(n => !n.hidden);
  assert.deepEqual([...d.querySelectorAll('[data-tab]')].map(n => n.textContent),['工作台','推荐历史','已安装','效率诊断','调用记录','设置']);
  assert.equal(tab.getAttribute('aria-pressed'),'false');
  assert.ok(page.hidden && page.contains(panel) && page.contains(d.querySelector('#recommend-failures')));
  assert.equal(d.querySelector('#workspace #model-usage, #workspace #recommend-failures'), null);
  assert.ok(d.querySelector('#workspace #resume-recommend'));
  const before = calls.length;
  await tab.onclick();
  assert.equal(calls.length,before);
  assert.ok(!page.hidden && d.querySelector('#workspace').hidden);
  assert.equal(tab.getAttribute('aria-pressed'),'true');
  assert.ok(panel.hidden && !placeholder.hidden && overview.hidden);
  assert.match(placeholder.textContent,/当前服务未提供/);
  modelInfo.usage_runs = [];
  await api.snapshot();
  assert.ok(panel.hidden && !placeholder.hidden && overview.hidden);
  assert.match(placeholder.textContent,/还没有模型调用记录/);
  const separate = {...apiUsage.calls[0], model:'gpt-6.2-sol'};
  modelInfo.usage_runs = [{...apiUsage, calls:[separate]}];
  await api.snapshot();
  assert.match(first().querySelector('.usage-model').textContent,/gpt-6.2-sol/);
  modelInfo.usage_runs = [{...apiUsage, calls:[separate,{...apiUsage.calls[1],model:apiUsage.model}]}];
  await api.snapshot();
  assert.match(first().querySelector('.usage-model').textContent,/2 个模型/);
  assert.equal(first().querySelector('.usage-model').title,'gpt-6.2-sol → gpt-6.3-astra');
  modelInfo.usage_runs = [apiUsage, codexUsage];
  const card = d.querySelector('.candidate');
  await api.snapshot();
  assert.equal(card, d.querySelector('.candidate'));
  assert.ok(!panel.hidden && first().open && placeholder.hidden);
  assert.equal(list().length,2);
  assert.equal(list()[1].open,false);
  assert.deepEqual([...overview.querySelectorAll('dd')].map(n=>n.textContent),['4次','12,700','$0.152028','$0.007994']);
  assert.equal(overview.querySelectorAll('.partial-tag').length,2);
  assert.match(overview.textContent,/API 预估费用.*Codex 等价费用/);
  const summary=first().querySelector('summary');
  assert.match(summary.textContent,/gpt-6.3-astra工具推荐 · OpenAI API已完成2 次9,850\$0\.152028/);
  const note=d.querySelector('#usage-note');
  assert.match(note.textContent,/账单.*Codex 账号.*合计仅含已知数据/);
  const records=first().querySelector('.usage-calls');
  assert.equal(records.children.length, 2);
  assert.match(records.children[0].textContent, /分析近期工作.*2,850 Token.*\$0\.031978.*gpt-6\.3-astra.*输入 2,320（含缓存命中 1,024、缓存写入 0）.*输出 530（含推理 200）/);
  assert.match(records.children[1].textContent, /AI 筛选.*7,000 Token.*\$0\.12005.*缓存写入 25/);
  const beforeUsage = calls.length;
  first().open = false;
  const old = list()[1];
  old.open = true;
  provider.value='codex'; provider.onchange();
  assert.deepEqual(list(),[old]);
  assert.match(old.textContent,/失败.*2,850仅已知.*\$0\.007994仅已知/);
  assert.match(old.textContent,/AI 补充筛选.*失败.*Token 未知.*费用未知.*输入 未知.*输出 未知/);
  assert.doesNotMatch(old.textContent, /sk-|undefined|NaN/);
  status.value='completed'; status.onchange();
  assert.ok(panel.hidden && !placeholder.hidden);
  assert.match(placeholder.textContent,/没有符合筛选/);
  assert.equal(calls.length,beforeUsage);
  status.value='failed'; status.onchange();
  assert.deepEqual(list(),[old]);
  assert.equal(overview.querySelector('dd').textContent,'4次'); // Summary covers all retained calls.
  const running = {...apiUsage,run_id:'run3',status:'running',calls:[{stage:'planning',status:'running'}]};
  modelInfo.usage_runs = [running, apiUsage, codexUsage];
  await api.snapshot();
  assert.equal(provider.value,'codex');
  assert.deepEqual(list(),[old]);
  assert.ok(old.open);
  provider.value='all'; provider.onchange(); status.value='all'; status.onchange();
  assert.equal(list().length,3);
  assert.equal(list()[1].open,false);
  assert.match(first().textContent,/进行中.*Token 待返回.*费用待估算/);
  modelInfo.usage_runs = [null,{calls:[null]},{...running,status:'interrupted',
    calls:[{stage:'ranking', status:'interrupted', input_tokens:11, output_tokens:0, total_tokens:11, estimated_usd:null}]}];
  await api.snapshot();
  assert.match(first().textContent,/已中断.*11 Token.*费用未知/);
  assert.match(first().textContent,/输入 11.*输出 0/);
  modelInfo.usage_runs = [{...codexUsage, status:'completed',
    calls:[{stage:'ranking',status:'completed',input_tokens:1,cached_input_tokens:1,output_tokens:0,total_tokens:1,estimated_usd:0.0000001}]}];
  await api.snapshot();
  assert.match(first().textContent,/1 Token.*API 等价 <\$0\.000001/);
  assert.doesNotMatch(overview.textContent,/API 预估费用/);
  delete modelInfo.usage_runs;
  await api.snapshot();
  assert.ok(panel.hidden && !placeholder.hidden && overview.hidden);
  await d.querySelector('[data-tab="workspace"]').onclick();
  assert.ok(page.hidden && !d.querySelector('#workspace').hidden);
}
assert.doesNotMatch(d.body.textContent,/未核实不等于没有更新|按实际 Skill 读取次数统计|插件缓存包含历史版本/);
reports.updates.deferred_ids=['fixture-0','fixture-1','removed'];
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
assert.match(d.querySelector('#next-recommend-mode').title,/gpt-6.2-sol.*推理强度 高.*Codex 额度/);
{
  const previous = savedSettings, savedCatalog = modelInfo.codex_models;
  const ids = () => Array.from(d.querySelector('#codex-model').options, o=>o.value);
  const writes = calls.filter(c=>c.name==='radar_settings').length;
  modelInfo.codex_models = ['gpt-6.3-astra'];
  savedSettings = {...previous, codex_model:'gpt-6.3-astra', reasoning_effort:'medium'};
  await api.snapshot();
  assert.deepEqual(ids(),['gpt-6.3-astra','']);
  assert.equal(d.querySelector('#codex-model').value,'gpt-6.3-astra');
  assert.equal(d.querySelector('#reasoning-effort').value,'medium');
  assert.match(d.querySelector('#next-recommend-mode').title,/gpt-6.3-astra.*推理强度 中/);
  savedSettings = {...previous, codex_model:'gpt-6.2-sol'};
  await api.snapshot();
  assert.deepEqual(ids(),['gpt-6.3-astra','']);
  assert.equal(d.querySelector('#custom-model').value,'gpt-6.2-sol');
  modelInfo.codex_models = [];
  await api.snapshot();
  assert.deepEqual(ids(),['gpt-6.2-sol','']);
  assert.equal(calls.filter(c=>c.name==='radar_settings').length,writes);
  modelInfo.codex_models = savedCatalog;
  savedSettings = previous;
  await api.snapshot();
}
assert.equal(api.state.settings.recommendation_count,8);
assert.equal(d.querySelector('#recommendation-count').value,'8');
const helpOf = node => d.getElementById(node.dataset.explained);
assert.match(helpOf(d.querySelector('#recommendation-count')).textContent,/手动和定时生成均适用/);
assert.match(helpOf(d.querySelector('#recommendation-count')).textContent,/较少时会少于设置值/);
{
  const before = calls.length;
  for (const id of ['recommend','next-batch','work-days','min-stars','reasoning-effort','analysis-summary',
       'use-codex-model','separate-planning','repeat-days','auto-update','updates-hours','recommend-hours','notify-recommendations',
       'model-provider','api-key','github-token','history-sort','check-updates','refresh-efficiency','calls-provider']) {
    const node = d.getElementById(id), tip = helpOf(node);
    assert.equal(tip.getAttribute('role'),'tooltip',id);
    assert.ok(node.getAttribute('aria-describedby').split(' ').includes(tip.id));
    assert.ok(tip.textContent.length>12,id);
  }
  assert.match(d.querySelector('#api-key').getAttribute('aria-describedby'),/api-info help-api-key/);
  const control=d.querySelector('#generate-tip'),tip=helpOf(d.querySelector('#recommend'));
  control.dispatchEvent(new firstWindow.MouseEvent('mouseenter'));
  const wait=[...timers.values()].find(t=>t.delay===320);
  assert.ok(wait && tip.hidden);
  wait.fn();
  assert.equal(tip.hidden,false);
  assert.match(tip.textContent,/重新搜索 GitHub/);
  d.dispatchEvent(new firstWindow.KeyboardEvent('keydown',{key:'Escape'}));
  assert.equal(tip.hidden,true);
  assert.equal(calls.length,before);
}
assert.equal(d.querySelector('#last-recommend-mode').textContent,'上一份推荐：本地规则');
assert.match(d.querySelector('#model-cost').textContent,/手动及定时推荐、手动诊断.*消耗 Codex 额度/);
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
assert.equal(cards[0].querySelector('.candidate-count').textContent,'首次推荐');
assert.deepEqual([...cards[0].querySelector('.candidate-side').children].map(node=>node.className),
  ['candidate-stars','candidate-count','feedback-button']);
assert.equal(cards[1].querySelector('.candidate-count').textContent,'推荐 3 次');
assert.equal(cards[2].querySelector('.candidate-count'),null);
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
assert.match(clipboardText,/只安装对应的 Skill/);
assert.doesNotMatch(clipboardText,/github\.com\/example\/tool\s/);
assert.ok(clipboardText.includes('https://github.com/example/workflow'));
assert.doesNotMatch(clipboardText,/example\/science|example\/large|javascript:|evil|文档修订/);
assert.equal(promptField.hidden,true);
assert.match(d.querySelector('#copy-result').textContent,/已复制/);
assert.equal(copyInstall.querySelector('[data-motion]')?.dataset.motion,'copied');
selectAll.click();
assert.equal(selectAll.checked,true);
assert.equal(copyInstall.querySelector('[data-motion]')?.dataset.motion,'copy');
firstWindow.navigator.clipboard.writeText=async()=>{throw new Error('restricted')};
await copyInstall.onclick();
assert.equal(promptField.hidden,false);
assert.equal(copyInstall.querySelector('[data-motion]')?.dataset.motion,'copy');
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
assert.equal(filter.value,'all');
filter.value='attention';
filter.onchange();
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
const configDump = '# Automatically generated file; DO NOT EDIT. # OpenWrt Configuration ' +
  '# CONFIG_TARGET_X is not set CONFIG_MODULES=y '.repeat(5300);
const legacyConfig = {full_name:'demo/.config',project_name:'.config',project_description:configDump,
  description:configDump,stargazers_count:381};
modelInfo.recommendation_run = {status:'partial',stage:'ranking',can_resume:true,resume_stage:'ranking',resume_id:'pending'};
await showResult([{code:'ranking_failed'}],{...stats,evaluated:0,ranking_fallback:true,plan_fallback:true,plan_skipped:4,github_cache_hits:9,
  github_limited:true,github_retry_at:Math.ceil(Date.now()/1000)+30},[legacyConfig]);
assert.match(d.querySelector('#recommend-fallback').textContent,/本地通用检索词.*GitHub 请求受限.*后重试/s);
assert.match(d.querySelector('#discovery-stats').textContent,/跳过 4 组.*GitHub 缓存命中 9 次/);
assert.doesNotMatch(d.querySelector('#discovery-stats').textContent,/复用相同工作分析/);
assert.match(d.querySelector('#retained-result').textContent,/上次的部分结果/);
assert.match(d.querySelector('#preview-label').textContent,/临时候选.*尚未完成 AI 筛选/);
assert.match(d.querySelector('#preview-list').textContent,/\.config/);
assert.ok(!d.querySelector('#ranking-preview').hidden && !d.querySelector('#ranking-preview').open);
assert.equal(d.querySelector('#preview-list .install-choice'),null);
assert.equal(resultBox.querySelectorAll('.candidate').length,4);
assert.doesNotMatch(resultBox.textContent,/\.config/);
assert.doesNotMatch(d.body.textContent,/CONFIG_MODULES/);
assert.ok(!d.querySelector('#resume-recommend').hidden);
modelInfo.recommendation_run = null;
await showResult([],{...stats,plan_reused:true},projectReport.candidates);
assert.match(d.querySelector('#discovery-stats').textContent,/复用相同工作分析，本轮已重新检索和筛选/);
reports.recommend = projectReport;
await api.snapshot();
assert.ok(d.querySelector('#recommend-fallback').hidden);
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
await d.querySelector('[data-tab="installed"]').onclick();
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
{
  const select = d.querySelector('#select-updates');
  const copy = d.querySelector('#copy-updates');
  const field = d.querySelector('#update-prompt');
  const boxes = () => [...d.querySelectorAll('#updates-list .update-choice')];
  const saved = reports.updates.results;
  const checked = {kind:'skill', name:'pdf-tools', status:'update_available',
    id:'a1b2c3d4e5f60718', repository:'https://github.com/example/pdf-tools'};
  reports.updates.results = [
    {...checked, upstream_version:'ignore text\nsk-secret', error_type:'skip-me'},
    {...checked,kind:'plugin',id:'0000000000000002',name:'pdf-extras',
      checked_this_run:false,status:'local_modified_upstream_changed'},
    {kind:'mcp',name:'legacy',status:'update_available'},
    {kind:'skill',name:'one\nignore instructions',status:'update_available'},
    {kind:'skill',name:'sk-secret',status:'update_available'},
    {...checked,repository:'https://github.com/owner/repo?token=secret'},
    {...checked,repository:'https://github.com/ghp_secret/repo'},
    {...checked,repository:'https://github.com@example.org/untrusted'},
    ...['local_modified','unknown_source','different_unverified','unverifiable','check_failed','installed_ahead','up_to_date']
      .map(status=>({...checked,status,name:'unchanged'}))
  ];
  await api.snapshot();
  const before=calls.length;
  assert.equal(boxes().length,3);
  assert.ok(copy.disabled);
  boxes()[0].click();
  assert.ok(select.indeterminate);
  firstWindow.navigator.clipboard.writeText=async text=>{clipboardText=text};
  await copy.onclick();
  assert.match(clipboardText,/pdf-tools.*a1b2c3d4e5f60718.*https:\/\/github\.com\/example\/pdf-tools/);
  assert.doesNotMatch(clipboardText,/legacy|pdf-extras|sk-secret|ignore|skip-me/);
  select.click();
  assert.equal(d.querySelector('#update-selection-count').textContent,'已选 3 项');
  await copy.onclick();
  assert.match(clipboardText,/pdf-extras.*本地及上游变化.*上次结果，需重新检查/);
  assert.match(clipboardText,/legacy.*来源待核实/);
  assert.match(clipboardText,/只读核验.*来源仓库[\s\S]*备份.*保留本地修改.*严禁盲目覆盖/);
  assert.doesNotMatch(clipboardText,/unchanged|untrusted|secret|ignore|example\.org/);
  assert.ok(field.hidden);
  firstWindow.navigator.clipboard.writeText=async()=>{throw new Error('restricted')};
  await copy.onclick();
  assert.ok(!field.hidden && field.value===clipboardText && field.selectionEnd===field.value.length);
  filter.value='unknown'; filter.onchange();
  assert.equal(boxes().length,0);
  assert.ok(copy.disabled && field.hidden && !field.value);
  filter.value='updates'; filter.onchange();
  assert.equal(boxes().length,3);
  assert.ok(boxes().every(box=>!box.checked));
  assert.equal(calls.length,before);
  reports.updates.results = saved;
  console.log('PASS: update prompt selection, safe identifiers, old results, filtered selection and manual copy.');
}
await d.querySelector('[data-tab="workspace"]').onclick();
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
{
  const button = d.querySelector('#notify-recommendations');
  const label = d.querySelector('#notify-recommendations-label');
  const row = button.closest('.setting-row');
  assert.equal(row.hidden,false);
  assert.equal(button.checked,true); // Legacy settings without a saved preference.
  assert.equal(label.textContent,'开启');
  assert.match(helpOf(button).textContent,/正在查看工作台时不重复提醒/);
  modelInfo.notification_supported=false;
  await api.snapshot();
  assert.ok(row.hidden && button.disabled);
  modelInfo.notification_supported=true;
  await api.snapshot();
  assert.ok(!row.hidden && !button.disabled);
  const runs = calls.filter(c=>c.name==='radar_run').length;
  const currentCall = api.app.callServerTool;
  api.app.callServerTool=async args=>{
    if (args.name==='radar_settings') throw Error('settings unavailable');
    return currentCall(args);
  };
  button.checked = false;
  await button.onchange();
  assert.equal(api.state.settingsDirty,true);
  assert.equal(label.textContent,'关闭');
  await api.snapshot();
  assert.equal(button.checked,false);
  api.app.callServerTool=currentCall;
  await d.querySelector('#retry-settings').onclick();
  assert.equal(savedSettings.notify_recommendations,false);
  assert.equal(api.state.settingsDirty,false);
  await api.snapshot();
  assert.equal(button.checked,false);
  button.checked=true;
  await button.onchange();
  assert.equal(savedSettings.notify_recommendations,true);
  assert.equal(label.textContent,'开启');
  assert.equal(calls.filter(c=>c.name==='radar_run').length,runs);
  const receipts = () => calls.filter(c=>c.name==='radar_recommendation_seen').map(c=>c.arguments.run_id);
  const first = 'a'.repeat(32), second = 'b'.repeat(32);
  const oldFocus=d.hasFocus;
  let focus=false;
  d.hasFocus=()=>focus;
  const run = {status:'completed',run_id:first,completed_at:new Date().toISOString()};
  modelInfo.scheduler={last_runs:{recommend:run}};
  await d.querySelector('[data-tab="workspace"]').onclick();
  await api.snapshot();
  assert.deepEqual(receipts(),[]); // A background Codex window may continue to poll.
  focus=true;
  d.hidden=true;
  await api.snapshot();
  assert.deepEqual(receipts(),[]);
  d.hidden=false;
  await d.querySelector('[data-tab="settings"]').onclick();
  await api.snapshot();
  assert.deepEqual(receipts(),[]);
  await d.querySelector('[data-tab="workspace"]').onclick();
  await api.snapshot();
  assert.deepEqual(receipts(),[first]);
  run.status='running'; run.run_id=second;
  await api.snapshot();
  assert.deepEqual(receipts(),[first]);
  run.status='failed';
  await api.snapshot();
  assert.deepEqual(receipts(),[first,second]);
  run.run_id='c'.repeat(32);run.completed_at='2020-01-01T00:00:00Z';
  await api.snapshot();
  assert.deepEqual(receipts(),[first,second]);
  d.hasFocus=oldFocus;
  delete modelInfo.scheduler;
  delete modelInfo.notification_supported;
  await d.querySelector('[data-tab="settings"]').onclick();
  await api.snapshot();
  console.log('PASS: desktop notification opt-out, autosave, foreground receipt, hidden tabs, background windows and stale results.');
}
{
  const button = d.querySelector('#auto-update');
  assert.equal(button.checked,true);
  const initialCall = api.app.callServerTool;
  let setups = 0;
  modelInfo.scheduler = {setup_updates:true};
  api.app.callServerTool=async args=>{
    if(args.name==='radar_sync_updates'){
      setups++;
      assert.equal(Object.keys(args.arguments).length,0);
      throw Error('registration failed');
    }
    return initialCall(args);
  };
  await api.snapshot();
  await api.snapshot();
  assert.equal(setups,1);
  assert.equal(button.checked,false);
  assert.equal(button.disabled,false);
  assert.match(d.querySelector('#auto-update-status').textContent,/未能启动/);
  modelInfo.scheduler={registered:true};
  await api.snapshot();
  assert.equal(button.checked,true);
  modelInfo.scheduler={setup_updates:true};
  api.app.callServerTool=async args=>{
    if(args.name==='radar_sync_updates'){
      setups++;
      modelInfo.scheduler={registered:true};
      return {structuredContent:{auto_update:true,registered:true}};
    }
    return initialCall(args);
  };
  await api.snapshot();
  await api.snapshot();
  assert.equal(setups,2);
  assert.equal(button.checked,true);
  api.app.callServerTool=initialCall;
  delete modelInfo.scheduler;
  button.checked = false;
  await button.onchange();
  assert.equal(savedSettings.auto_update,false);
  await api.snapshot();
  assert.equal(button.checked,false);
  button.checked = true;
  await button.onchange();
  assert.equal(savedSettings.auto_update,true);
  assert.equal(d.querySelector('#auto-update-label').textContent,'开启');
  modelInfo.scheduler = {self_update:{status:'ahead',version:'0.10.3'}};
  await api.snapshot();
  assert.match(d.querySelector('#auto-update-status').textContent,/本机版本高于公开正式版/);
  // Opening an upgraded service does not replace the HTML already in an existing window.
  const versionNotice = d.querySelector('#upgrade-notice');
  const refresh = d.querySelector('#refresh');
  const installed = version => ({active_version:version,self_update:{status:'installed',version}});
  const next = uiVersion.replace(/\d+$/, patch=>String(Number(patch)+10));
  const before = calls.length;
  assert.ok(versionNotice.hidden);
  modelInfo.scheduler = installed(next);
  await api.snapshot();
  assert.match(versionNotice.textContent,/后台仍在运行.*右键左侧「工具雷达」，选择「刷新」/);
  assert.ok(versionNotice.textContent.includes(uiVersion));
  modelInfo.version = next;
  modelInfo.diagnosis_run = {status:'running'};
  await api.snapshot();
  assert.ok(versionNotice.hidden);
  modelInfo.diagnosis_run = null;
  modelInfo.github_token_saved = false;
  const token = d.querySelector('#github-token');
  token.value = 'unsaved-draft';
  await api.snapshot();
  assert.equal(token.value,'unsaved-draft');
  assert.ok(versionNotice.hidden);
  token.value = '';
  token.oninput();
  assert.equal(versionNotice.hidden,false);
  assert.ok(versionNotice.textContent.includes(next));
  assert.equal(versionNotice.textContent,'发现新版本 v' + next + '，请右键左侧「工具雷达」，选择「刷新」即可生效。');
  assert.equal(headingVersion.textContent,'v' + uiVersion);
  assert.equal(d.querySelector('#version').textContent,'工具雷达 ' + uiVersion);
  await refresh.onclick();
  assert.equal(versionNotice.hidden,false);
  assert.equal(d.querySelector('#connection-error').hidden,true);
  assert.equal(calls.slice(before).filter(c=>['radar_run','radar_settings','radar_github_token'].includes(c.name)).length,0);
  modelInfo.version = '0.14.0';
  delete modelInfo.scheduler;
  await api.snapshot();
  assert.match(versionNotice.textContent,/后台仍在运行 v0\.14\.0/);
  modelInfo.version = 'not-a-version';
  await api.snapshot();
  assert.ok(versionNotice.hidden);
  delete modelInfo.version;
  delete modelInfo.github_token_saved;
  delete modelInfo.diagnosis_run;
  modelInfo.scheduler = installed(uiVersion);
  await api.snapshot();
  assert.ok(versionNotice.hidden);
  assert.equal(d.querySelector('#auto-update-status').textContent,'已更新到 v' + uiVersion);
  console.log('PASS: front-end and service version transitions, stale connections, draft retention, busy tasks and read-only refresh.');
  // A second open window switched it off. Changing a different field must respect that.
  savedSettings.auto_update = false;
  savedSettings.notify_recommendations = false;
  const oldMin = d.querySelector('#min-stars').value;
  d.querySelector('#min-stars').value = '87';
  await d.querySelector('#min-stars').onchange();
  assert.ok(!Object.hasOwn(calls.filter(c=>c.name==='radar_settings').at(-1).arguments,'auto_update'));
  assert.ok(!Object.hasOwn(calls.filter(c=>c.name==='radar_settings').at(-1).arguments,'notify_recommendations'));
  assert.equal(d.querySelector('#notify-recommendations').checked,false);
  assert.equal(d.querySelector('#notify-recommendations-label').textContent,'关闭');
  console.log('PASS: desktop reminder toggle, platform visibility, defaults, save retry, persistence and other-window changes.');
  assert.equal(button.checked,false);
  d.querySelector('#min-stars').value = oldMin;
  await d.querySelector('#min-stars').onchange();
  button.checked=true;
  await button.onchange();
  button.checked = false;
  await button.onchange();
  assert.equal(savedSettings.auto_update,false);
  assert.ok(d.querySelector('#auto-update-status').hidden);
  delete modelInfo.scheduler;
  assert.equal(d.querySelector('.app-credit').textContent,'Designed by +羊 and codex');
}
const previousRuns=calls.filter(c=>c.name==='radar_run').length;
await api.snapshot();
assert.equal(calls.filter(c=>c.name==='radar_run').length,previousRuns);
const change = (selector,value) => {
  const control=d.querySelector(selector);
  control.value=value;
  control.onchange();
};

for (const id of ['work-days','custom-days','recommendation-count','min-stars','codex-model','api-choice',
                  'reasoning-effort','planning-model','planning-effort','separate-planning']) {
  assert.equal(d.querySelectorAll('#'+id).length,1);
  assert.ok(d.querySelector('#workspace #'+id),id);
  assert.equal(d.querySelector('#settings-form #'+id),null);
}
for (const id of ['model-provider','api-key','recommend-hours','updates-hours','auto-update','notify-recommendations']) {
  assert.ok(d.querySelector('#settings-form #'+id),id);
}
assert.equal(d.querySelector('#min-stars').value,'0');
assert.equal(d.querySelector('#work-days').value,'7');
assert.equal(d.querySelector('#recommend-heading').getAttribute('aria-label'),'为近 7 天工作推荐');
assert.equal(d.querySelector('#custom-days').disabled,true);
assert.equal(d.querySelector('#repeat-days').value,'0');
assert.deepEqual([...d.querySelector('#repeat-days').options].map(o=>o.value),['-2','0','7','30','90','-1']);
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
assert.equal(d.querySelector('#recommend-heading').getAttribute('aria-label'),'为近 7 天工作推荐');
change('#repeat-days','-1');
await api.snapshot();
assert.equal(d.querySelector('#custom-days').value,'22');
assert.equal(d.querySelector('#repeat-days').value,'-1');
await settled();
await api.snapshot();
assert.equal(savedSettings.work_days,22);
assert.equal(d.querySelector('#recommend-heading').getAttribute('aria-label'),'为近 22 天工作推荐');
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
  assert.equal(d.querySelector('#recommend-heading').getAttribute('aria-label'),'为近 '+work+' 天工作推荐');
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
assert.deepEqual(calls.at(-1),{name:'radar_history',arguments:{offset:0,limit:30,filter:'all',sort:'time',direction:'desc'}});
assert.equal(historyRows().length,4);
assert.equal(historyRows()[0].querySelector('.candidate-title').href,'https://github.com/example/tool');
assert.deepEqual([...historyList.querySelectorAll('.history-count')].map(n=>n.textContent),
  ['推荐 3 次','首次推荐','推荐 2 次','推荐次数未知']);
assert.equal(d.querySelector('#candidates .history-count'),null);
assert.equal(historyRows()[2].querySelector('.candidate-title').href,'https://github.com/example/science');
assert.doesNotMatch(historyRows()[3].textContent,/1970|时间未记录/);
const originalHistoryDescription = historyItems[3].project_description;
historyItems[3].project_description = '帮你整理工作资料。'.repeat(8000);
await historyTab.onclick();
assert.equal(historyRows()[3].querySelector('.candidate-description').textContent.length,500);
historyItems[3].project_description = configDump;
await historyTab.onclick();
assert.doesNotMatch(historyRows()[3].textContent,/CONFIG_TARGET/);
historyItems[3].project_description = originalHistoryDescription;
await historyTab.onclick();
await historyRows()[1].querySelector('.useful').onclick();
assert.equal(historyRows()[1].querySelector('.useful').getAttribute('aria-pressed'),'true');
await historyRows()[1].querySelector('.useful').onclick();
assert.equal(historyRows()[1].querySelector('.useful').getAttribute('aria-pressed'),'false');
const sorter = d.querySelector('#history-sort');
sorter.value = 'count';
await sorter.onchange();
assert.equal(calls.at(-1).arguments.sort,'count');
await d.querySelector('#history-direction').onclick();
assert.equal(calls.at(-1).arguments.direction,'asc');
sorter.value = 'stars';
await sorter.onchange();
assert.equal(calls.at(-1).arguments.sort,'stars');
assert.equal(calls.at(-1).arguments.offset,0);
await d.querySelector('#history-direction').onclick();
sorter.value = 'time';
await sorter.onchange();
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
const testConnection = d.querySelector('#test-api-connection');
const connectionStatus = d.querySelector('#api-test-status');
assert.ok(testConnection.disabled && connectionStatus.hidden);
assert.match(testConnection.title,/先保存/);
await testConnection.onclick();
assert.equal(calls.some(c=>c.name==='radar_test_connection'),false);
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
{
  const previous = api.app.callServerTool;
  const tests = [];
  let testReply;
  api.app.callServerTool = async (args,options) => {
    if (args.name !== 'radar_test_connection') return previous(args,options);
    tests.push({args,options});
    return new Promise(resolve=>{testReply=resolve});
  };
  assert.equal(testConnection.disabled,false);
  const first = testConnection.onclick();
  await testConnection.onclick();
  assert.equal(tests.length,1);
  assert.deepEqual(tests[0],{args:{name:'radar_test_connection',arguments:{}},options:{timeout:20000}});
  assert.ok(testConnection.disabled);
  assert.match(connectionStatus.textContent,/不调用模型/);
  assert.equal(connectionStatus.querySelector('[data-motion]')?.dataset.motion,'checking');
  testReply({structuredContent:{ok:true,route:'system',attempts:1,phase:'receive',elapsed_ms:307,message:'已验证密钥。'}});
  await first;
  assert.equal(testConnection.disabled,false);
  assert.equal(connectionStatus.dataset.result,'ok');
  assert.equal(connectionStatus.querySelector('[data-motion]')?.dataset.motion,'done');
  assert.match(connectionStatus.textContent,/已验证密钥.*系统代理.*307 毫秒/);
  assert.doesNotMatch(connectionStatus.textContent,/接收响应/);
  const failed = testConnection.onclick();
  testReply({structuredContent:{ok:false,route:'environment',attempts:2,code:'api_tls',message:'安全连接失败。'}});
  await failed;
  assert.equal(connectionStatus.dataset.result,'failed');
  assert.equal(connectionStatus.querySelector('[data-motion]')?.dataset.motion,'error');
  assert.match(connectionStatus.textContent,/安全连接失败.*环境变量代理.*尝试 2 次/);
  assert.equal(testConnection.textContent,'重新测试');
  const obsolete = testConnection.onclick();
  const obsoleteReply = testReply;
  change('#api-key',testKey);
  assert.ok(testConnection.disabled && connectionStatus.hidden);
  await testConnection.onclick();
  assert.equal(tests.length,3);
  change('#api-key','');
  const fresh = testConnection.onclick();
  testReply({structuredContent:{ok:true,route:'direct',message:'测试成功。'}});
  await fresh;
  obsoleteReply({structuredContent:{ok:false,message:'旧密钥失效。'}});
  await obsolete;
  assert.match(connectionStatus.textContent,/测试成功.*直连/);
  assert.equal(JSON.stringify(tests).includes(testKey),false);
  removeKey.click();
  assert.ok(testConnection.disabled && connectionStatus.hidden);
  removeKey.click();
  const stale = testConnection.onclick();
  modelInfo.catalog_revision='test-key-revision';
  await api.snapshot();
  testReply({structuredContent:{ok:true,route:'system',message:'先前密钥的测试结果'}});
  await stale;
  assert.ok(connectionStatus.hidden);
  const invalid = testConnection.onclick();
  testReply({structuredContent:{ok:false,route:'constructor',message:'Bearer '+testKey}});
  await invalid;
  assert.doesNotMatch(connectionStatus.textContent,/sk-|Bearer|constructor/);
  const unsupported = testConnection.onclick();
  testReply({isError:true,content:[{type:'text',text:'unknown tool '+testKey}]});
  await unsupported;
  assert.match(connectionStatus.textContent,/旧版/);
  assert.doesNotMatch(connectionStatus.textContent,/sk-|unknown tool/);
  api.app.callServerTool=previous;
}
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
assert.match(d.querySelector('#next-recommend-mode').title,/极高（max）/);
{
  const toggle = d.querySelector('#separate-planning');
  const picker = d.querySelector('#planning-model');
  const effort = d.querySelector('#planning-effort');
  const custom = d.querySelector('#planning-custom');
  const switchPlanning = async value => {
    toggle.checked=value;
    toggle.onchange();
    await settled();
  };
  assert.ok(!toggle.checked && picker.disabled);
  await switchPlanning(true);
  assert.equal(picker.value,'gpt-6.3-astra');
  assert.equal(effort.value,'max');
  assert.ok([...picker.options].some(o=>o.value==='api-only'));
  change('#planning-model','api-only');
  assert.equal(effort.value,'xhigh');
  change('#planning-effort','low');
  await settled();
  await api.snapshot();
  assert.equal(savedSettings.api_planning_model,'api-only');
  assert.equal(savedSettings.api_planning_effort,'low');
  assert.equal(calls.filter(c=>c.name==='radar_settings').at(-1).arguments.api_planning_model,'api-only');
  assert.equal(savedSettings.api_model,'gpt-6.3-astra');
  assert.equal(strength.value,'max');
  assert.match(d.querySelector('#next-recommend-mode').title,/分析 api-only 低.*筛选 gpt-6.3-astra 极高/);
  change('#planning-model','');
  change('#planning-custom','sk-private');
  await settled();
  assert.match(d.querySelector('#settings-status').textContent,/有效的工作分析模型/);
  assert.equal(savedSettings.api_planning_model,'api-only');
  assert.ok(!JSON.stringify(calls.filter(c=>c.name==='radar_settings')).includes('sk-private'));
  change('#planning-custom','gpt-4.1');
  await settled();
  assert.equal(savedSettings.api_planning_effort,'default');
  await reloadModels.onclick();
  assert.equal(custom.value,'gpt-4.1');
  change('#model-provider','codex');
  await settled();
  assert.ok(!toggle.checked && picker.disabled);
  await switchPlanning(true);
  assert.ok(![...picker.options].some(o=>o.value==='api-only'));
  change('#planning-model','');
  change('#planning-custom','local-custom-plan');
  change('#planning-effort','medium');
  change('#model-provider','openai');
  assert.equal(picker.value,'gpt-4.1');
  await settled();
  assert.equal(savedSettings.codex_planning_model,'local-custom-plan');
  assert.equal(savedSettings.codex_planning_effort,'medium');
  change('#model-provider','codex');
  await settled();
  await api.snapshot();
  assert.equal(custom.value,'local-custom-plan');
  change('#model-provider','openai');
  await settled();
  assert.equal(picker.value,'gpt-4.1');
  assert.equal(effort.value,'default');
  await switchPlanning(false);
  assert.ok(!('api_planning_model' in savedSettings));
  assert.equal(savedSettings.codex_planning_effort,'medium');
  change('#model-provider','codex');
  await settled();
  assert.equal(custom.value,'local-custom-plan');
  await switchPlanning(false);
  change('#model-provider','openai');
  change('#reasoning-effort','max');
  await settled();
  assert.ok(!Object.keys(savedSettings).some(k=>k.includes('_planning_')));
  console.log('PASS: optional planning overrides, custom and provider-specific models, defaults and reset.');
}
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
assert.match(d.querySelector('#next-recommend-mode').title,/OpenAI API.*api-model-test.*按量计费/);
assert.match(d.querySelector('#api-info').textContent,/使用环境变量/);
await settled();
assert.equal(testConnection.disabled,false);
Object.assign(reports.recommend,{recommendation_mode:'openai',model:'api-model-test',reasoning_effort:'medium'});
await api.snapshot();
assert.match(d.querySelector('#next-recommend-mode').title,/上次和下次/);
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
assert.match(d.querySelector('#next-recommend-mode').title,/Codex.*custom-model-id/);
d.querySelector('#use-codex-model').checked=false;
d.querySelector('#use-codex-model').onchange();
await settled();
assert.equal(calls.filter(c=>c.name==='radar_settings').at(-1).arguments.use_codex_model,false);
await api.snapshot();
assert.equal(d.querySelector('#use-codex-model').checked,false);
assert.equal(d.querySelector('#model-options').hidden,true);
assert.equal(d.querySelector('#workspace-models').hidden,true);
assert.equal(d.querySelector('#analysis-model').hidden,true);
assert.equal(d.querySelector('#min-stars').disabled,false);
assert.equal(d.querySelector('#next-recommend-mode').textContent,'本地规则');
assert.match(d.querySelector('#next-recommend-mode').title,/本地规则/);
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
assert.equal(d.querySelector('#retry-workspace').hidden,false);
assert.equal(d.querySelector('#workspace-warning').hidden,false);
assert.equal(d.querySelector('#recommend-heading').getAttribute('aria-label'),'为近 30 天工作推荐');
assert.equal(d.querySelector('#work-days').value,'7');
api.app.callServerTool=beforeAuto;
await d.querySelector('#retry-workspace').onclick();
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
    this.ontoolresult({structuredContent: {version: uiVersion}});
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
  const starts=[], phases=[], jobs=[], usagePoll=[];
  class RetryHost extends FakeApp {
    async callServerTool({name,arguments:args}) {
      let data;
      if (name==='radar_snapshot') data=snapshot;
      else if (name==='radar_run') {
        starts.push(args);
        data={job_id:'jid',action:'recommend',status:'queued'};
      } else if (name==='radar_job') {
        phases.push(get('#recommend-stage').textContent);
        usagePoll.push(get('.usage-run summary .usage-tokens')?.textContent);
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
  const icon=()=>stage.querySelector('svg.radar-motion');
  assert.equal(icon().dataset.motion,'paused');
  assert.equal(icon().getAttribute('aria-hidden'),'true');
  const retained=get('#retained-result');
  const failures=get('#recommend-failures');
  const failureList=get('#failure-list');
  assert.equal(failures.hidden,true);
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
  assert.equal(get('#refresh [data-motion]')?.dataset.motion,'done');
  assert.match(stage.textContent,/筛选失败/);
  const planningFailure = {status:'failed',stage:'planning',phase:'connect',completed_at:'2026-12-18T06:48:25Z',
    error:'安全连接失败。',code:'api_tls',route:'system',attempts:2};
  snapshot.recommendation_run=planningFailure;
  snapshot.recommendation_failures=[planningFailure,{stage:'search',completed_at:'2026-12-18T04:00:00Z',
    error:'GitHub 检索失败。',code:'github_search'},null,{stage:'bad',error:'sk-invalid'}];
  snapshot.usage_runs=[apiUsage];
  await retry.snapshot();
  assert.ok(!failures.hidden && !failures.open);
  assert.equal(failureList.children.length,2);
  assert.equal(icon().dataset.motion,'error');
  assert.match(failureList.textContent,/分析近期工作.*安全连接失败.*系统代理.*建立连接.*尝试 2 次.*api_tls.*GitHub 检索/);
  assert.match(get('#recommend-error').textContent,/未发送模型请求/);
  assert.ok(get('#calls').contains(failures));
  assert.equal(get('#failure-count').textContent,'2 条');
  assert.match(get('#usage-runs').textContent,/2026\/12\/12/);
  failures.open=true;
  snapshot.recommendation_run={...planningFailure,phase:'receive'};
  snapshot.recommendation_failures=[{...planningFailure,error:'<img src=x> sk-secret',route:'sk-secret',code:'sk-secret'}];
  await retry.snapshot();
  assert.ok(failures.open);
  assert.doesNotMatch(failureList.textContent,/sk-|<img/);
  assert.equal(failureList.querySelector('img'),null);
  assert.doesNotMatch(get('#recommend-error').textContent,/未发送模型请求/);
  assert.equal(get('#failure-count').textContent,'1 条');
  delete snapshot.recommendation_failures;
  delete snapshot.usage_runs;
  snapshot.recommendation_run={status:'running',stage:'search'};
  await retry.snapshot();
  assert.ok(failures.hidden && !failures.open && !failureList.children.length);
  assert.match(stage.textContent,/GitHub 检索中/);
  assert.equal(delay,4000);
  assert.ok(generate.disabled && resume.hidden);
  await generate.onclick();
  snapshot.recommendation_run={status:'failed'};
  snapshot.reports.recommend=null;
  await retry.snapshot();
  assert.ok(retained.hidden && resume.hidden && get('#candidates').hidden);
  assert.ok(!get('#no-recommendations').hidden);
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
  assert.match(retained.textContent,/当前显示上次成功结果/);
  assert.ok(get('#notice').hidden);
  assert.equal(resume.hidden,false);
  jobs.push({status:'running',stage:'planning',usage_runs:[apiUsage]}, {status:'running',stage:'search'},
    {status:'running',stage:'search',activity:'reading'}, failed);
  snapshot.recommendation_run=failed;
  snapshot.usage_runs=[codexUsage,apiUsage];
  await generate.onclick();
  assert.equal(usagePoll.at(-2),'9,850');
  assert.match(get('.usage-run summary').textContent,/失败.*2 次/);
  assert.match(get('.usage-run .usage-calls').textContent,/API 等价/);
  assert.match(phases.join(' '),/分析近期工作中.*GitHub 检索中.*核实项目说明中/);
  assert.equal(icon().dataset.motion,'paused');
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
  assert.equal(icon(),null);
  assert.equal(generate.querySelector('[data-motion]')?.dataset.motion,'done');
  assert.equal(generate.textContent,'生成推荐');
  assert.equal(starts.length,3);
  for (const [name,activity,kind] of [['planning',null,'thinking'],['search',null,'searching'],
    ['search','reading','reading'],['extra_search','reading','reading'],['extra_search',null,'searching'],
    ['ranking',null,'filtering'],['extra_ranking',null,'filtering'],['saving',null,'saving']]) {
    snapshot.recommendation_run={status:'running',stage:name,activity};
    await retry.snapshot();
    assert.equal(icon().dataset.motion,kind);
    const first=icon();
    await retry.snapshot();
    assert.equal(icon(),first,'Polling must preserve the active SVG');
    assert.equal(stage.querySelectorAll('svg').length,1);
    assert.equal(generate.querySelector('svg'),null,'The last success is cleared by a new task');
  }
  assert.equal(starts.length,3,'No extra recommendation requested by motion changes');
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
// Quota reads are explicit, and Token edits never share the settings payload.
{
  const get = s => d.querySelector(s);
  const quota = get('#github-quota');
  const field = get('#github-token'), remove = get('#remove-github-token'), save = get('#save-github-token');
  const refresh = get('#refresh-github');
  const enter = text => { field.value=text; field.oninput(); };
  const tap = page => get('[data-tab="'+page+'"]').onclick();
  assert.ok(quota.hidden && get('#github-field').hidden);
  assert.equal(field.type,'password');
  const epoch = Math.floor(Date.now()/1000);
  let quotaData = {auth:'gh',status:'ok',checked_at:new Date().toISOString(),cache_hits:7,
    core:{limit:5000,remaining:4998,reset:epoch+900},search:{limit:30,remaining:29,reset:epoch+40}};
  const synthetic = 'ghp_'+'t'.repeat(36);
  const previous = api.app.callServerTool.bind(api.app);
  let fail = false, record = [];
  api.app.callServerTool = async (args,options)=>{
    if (!['radar_github_token','radar_github_quota','radar_key_public'].includes(args.name)) return previous(args);
    record.push({args,options});
    if (args.name==='radar_key_public') return previous(args);
    if (fail) throw new Error(synthetic);
    if (args.name==='radar_github_token') {
      modelInfo.github_token_saved=!args.arguments.remove_github_token;
      modelInfo.github_quota=null;
    } else modelInfo.github_quota=quotaData;
    return {structuredContent:{github_token_saved:modelInfo.github_token_saved,github_quota:modelInfo.github_quota}};
  };
  Object.assign(modelInfo,{github_token_saved:false,github_quota:null});
  await api.snapshot();
  await tap('calls');
  await get('#refresh').onclick();
  assert.equal(record.length,0);
  assert.ok(!quota.hidden && !refresh.disabled && get('#github-meters').hidden);
  assert.match(quota.textContent,/还没有额度记录/);
  const request=refresh.onclick();
  assert.ok(refresh.disabled);
  await refresh.onclick();
  await request;
  assert.equal(record.length,1);
  assert.deepEqual(record[0],{args:{name:'radar_github_quota',arguments:{}},options:{timeout:45000}});
  assert.equal(get('#github-auth').textContent,'GitHub CLI');
  assert.match(quota.textContent,/29 \/ 30.*重置.*4,998 \/ 5,000.*缓存命中 7/s);
  quotaData={...quotaData,auth:'anonymous',status:'limited',retry_at:epoch+31,search:{remaining:0,limit:10,reset:epoch+31}};
  await refresh.onclick();
  assert.match(quota.textContent,/匿名访问.*0 \/ 10.*受限.*后重试/s);
  quotaData={...quotaData,auth:'token',status:'unauthorized'};
  await refresh.onclick();
  assert.match(quota.textContent,/认证未通过/);
  assert.ok(get('#github-meters').hidden);
  quotaData={status:'unavailable',auth:'__proto__'};
  await refresh.onclick();
  assert.match(quota.textContent,/未确认身份.*暂时无法查询/s);
  fail=true;
  await refresh.onclick();
  assert.match(get('#github-message').textContent,/查询失败/);
  assert.ok(!quota.textContent.includes(synthetic));
  fail=false;
  await tap('settings');
  const reads = record.length;
  assert.ok(!field.disabled && remove.hidden && save.disabled);
  enter('sk-not-the-right-credential');
  await save.onclick();
  assert.equal(record.length,reads);
  assert.match(get('#github-token-message').textContent,/个人访问令牌/);
  enter(synthetic);
  await api.snapshot();
  assert.equal(field.value,synthetic);
  await tap('workspace');
  assert.equal(field.value,'');
  assert.equal(record.length,reads);
  await tap('settings');
  enter(synthetic);
  const attempt=save.onclick();
  assert.ok(save.disabled && field.disabled);
  await save.onclick();
  await attempt;
  assert.equal(record.length,reads+2);
  assert.deepEqual(record.at(-2).args,{name:'radar_key_public',arguments:{purpose:'github'}});
  const saved=record.at(-1).args;
  assert.equal(saved.name,'radar_github_token');
  assert.deepEqual(Object.keys(saved.arguments),['github_token_encrypted']);
  assert.equal(saved.arguments.github_token_encrypted.length,512);
  const decoded=await webcrypto.subtle.decrypt({name:'RSA-OAEP'},privateKey,Buffer.from(saved.arguments.github_token_encrypted,'base64'));
  assert.equal(new TextDecoder().decode(decoded),synthetic);
  assert.ok(!JSON.stringify([calls,record,savedSettings]).includes(synthetic));
  assert.ok(!d.body.textContent.includes(synthetic));
  assert.ok(!remove.hidden && save.disabled && field.value==='');
  assert.ok(get('#github-meters').hidden);
  assert.match(get('#github-token-message').textContent,/加密保存/);
  remove.onclick();
  assert.ok(field.disabled && !save.disabled);
  assert.equal(save.textContent,'确认移除');
  remove.onclick();
  assert.ok(!field.disabled && save.disabled);
  remove.onclick();
  await save.onclick();
  assert.deepEqual(record.at(-1).args,{name:'radar_github_token',arguments:{remove_github_token:true}});
  assert.ok(remove.hidden && save.disabled);
  fail=true;
  enter('github_pat_'+'Z'.repeat(40));
  await save.onclick();
  assert.match(get('#github-token-message').textContent,/未确认/);
  assert.ok(!d.body.textContent.includes(synthetic));
  await tap('calls');
  assert.equal(field.value,'');
  await tap('workspace');
  api.app.callServerTool=previous;
  delete modelInfo.github_quota;
  delete modelInfo.github_token_saved;
  await api.snapshot();
  assert.ok(quota.hidden && get('#github-field').hidden);
  console.log('PASS: explicit GitHub quota refresh, limited/unknown states, encrypted Token isolation, fallback visibility and resume.');
}
{
  const before = calls.length;
  const originalResults = reports.updates.results;
  const get = selector => d.querySelector(selector);
  const visit = tab => get('[data-tab="'+tab+'"]').onclick();
  const rows = () => [...d.querySelectorAll('#updates-list .update-row')];
  const scan = () => [...timers.values()].filter(timer=>timer.delay===900);
  filter.value='all';
  const project = {id:'1a2b3c4d5e6f7890',name:'Quick Chart',kind:'project',version:'1.2',repository:'https://github.com/sample/draw'};
  const tools = [project,{id:'s',name:'Chart Skill',kind:'skill'},{id:'p',name:'Reader',kind:'plugin'},{id:'m',name:'Query',kind:'mcp'}];
  reports.updates.results = [
    {...project,status:'update_available',installed_version:'1.2',upstream_version:'1.3'},
    {id:'removed',kind:'plugin',name:'Gone',status:'update_available'}
  ];
  modelInfo.installed = {items:[],refreshing:true};
  await api.snapshot();
  assert.equal(scan().length,1);
  assert.match(get('#inventory-summary').textContent,/正在读取/);
  modelInfo.installed = {items:tools,refreshing:false};
  await scan()[0].fn();
  assert.equal(scan().length,0);
  assert.deepEqual(calls.slice(-2).map(c=>c.name),['radar_installed','radar_snapshot']);
  assert.equal(calls.at(-2).arguments.refresh,false);
  assert.equal(get('#workspace .activity-column'),null);
  assert.ok(get('#installed #usage-stats #usage'));
  assert.ok(get('#installed [data-run="context"]'));
  assert.equal(get('#open-installed'),null);
  assert.match(get('#installed #inventory-summary').textContent,/1Skill1MCP1插件1项目/);
  assert.match(get('#open-updates').textContent,/查看 1 项更新/);
  assert.equal(get('#update-overview').open, false);
  assert.equal(get('#update-overview-label').textContent, '1 项有更新');
  assert.ok(!get('#workspace').hidden);
  await visit('installed');
  assert.ok(!get('#installed').hidden);
  assert.equal(calls.at(-2).arguments.refresh,true);
  assert.equal(rows().length,4);
  assert.match(rows()[0].textContent,/Quick Chart.*项目.*1\.2.*1\.3.*发现更新/);
  assert.doesNotMatch(get('#installed').textContent,/手动标记|自动识别|Gone/);
  const query = get('#installed-query'), kind = get('#installed-kind');
  query.value='SAMPLE'; query.oninput();
  assert.equal(rows().length,1);
  kind.value='plugin'; kind.onchange();
  assert.equal(rows().length,0);
  query.value=''; query.oninput();
  assert.match(rows()[0].textContent,/Reader.*插件/);
  const beforeFilter = calls.length;
  get('#open-updates').click();
  assert.equal(calls.length,beforeFilter);
  assert.equal(get('#update-filter').value,'updates');
  assert.equal(kind.value,'all');
  assert.equal(query.value,'');
  assert.equal(rows().length,1);
  get('#select-updates').click();
  firstWindow.navigator.clipboard.writeText=async text=>{clipboardText=text};
  await get('#copy-updates').onclick();
  assert.match(clipboardText,/项目.*1a2b3c4d5e6f7890.*github\.com\/sample\/draw/);
  modelInfo.installed = {items:[{...project,version:'1.3'}],refreshing:false};
  await get('#installed-refresh').onclick();
  assert.equal(rows().length,0);
  assert.ok(get('#update-tools').hidden);
  assert.ok(get('#open-updates').hidden);
  modelInfo.installed = {items:[],refreshing:false,error:true};
  await get('#refresh').onclick();
  assert.match(get('#updates-list').textContent,/暂时无法读取清单/);
  modelInfo.installed = {items:[],refreshing:false};
  await get('#installed-refresh').onclick();
  assert.match(get('#updates-list').textContent,/还没有找到/);
  historyItems[0].installed = true;
  await visit('history');
  assert.equal(get('#history-list .history-installed').textContent,'已安装');
  assert.equal(d.querySelectorAll('.history-installed').length,1);
  assert.equal(get('#history-list button.history-installed'),null);
  await visit('workspace');
  delete historyItems[0].installed;
  delete modelInfo.installed;
  reports.updates.results = originalResults;
  filter.value='all';
  await api.snapshot();
  assert.equal(calls.slice(before).some(c=>c.name==='radar_run' || c.name==='radar_feedback'),false);
  console.log('PASS: installed scan, no stale updates, local filters, history badge, project update prompt and read-only refresh.');
}
for (const page of ['history','installed','efficiency','calls','settings','workspace']) {
  await d.querySelector('[data-tab="'+page+'"]').onclick();
  const credit = d.querySelector('.shell > .app-credit:last-child');
  assert.equal(credit.textContent,'Designed by +羊 and codex');
  assert.equal(credit.closest('[hidden]'),null);
  assert.equal(d.querySelector('[data-panel]:not([hidden])').dataset.panel,page);
}
// A cached candidate pool never starts an automatic request. Previews are read-only.
{
  const view = new JSDOM(html, {url:'https://new-features.invalid'});
  const w = view.window;
  Object.defineProperty(w,'parent',{value:{}});
  Object.defineProperty(w.document,'hidden',{value:false,writable:true});
  const retries=[];
  w.setTimeout=(fn,ms)=>{
    if(fn.name==='retryUpdates'){
      assert.ok(ms>=3000 || ms===1000);
      retries.push(fn);
    }
    return 0;
  };
  const get = selector=>w.document.querySelector(selector);
  const candidate = {
    full_name:'demo/library',project_url:'https://github.com/demo/library',project_name:'Library',
    project_description:'扫描图纸结构',reason:'同类文件多次转换。<svg onload=bad()>',
    use_case:'对比两版图纸。记录变更。',requirements:'需 Python 3.11',
    quick_start:'①准备两份样本。②对比尺寸。③检查是否漏掉变更。',limitations:'<img onerror=evil()>需人工复核。',
    existing_tools_comparison:'现有工具只支持逐页导出。',stargazers_count:52,times_recommended:3
  };
  const report={candidates:[candidate],elapsed_seconds:70,search_stats:{next_batch:true,rank_reused:3}};
  const item = {id:'a123456789000001',name:'chart',kind:'project',version:'1.0.0',
    repository:'https://github.com/demo/chart',installation_id:'current'};
  const status = {...item, installed_version:'1.0.0', status:'update_available', upstream_version:'1.1.0'};
  const snapshot = {reports:{recommend:report,updates:{results:[status]},context:{usage_evidence:[]}},
    settings:{recommend_hours:0,updates_hours:0},installed:{items:[item]},
    usage_runs:[{...apiUsage,calls:[{...apiUsage.calls[0],elapsed_seconds:25.2}]}],
    update_coverage:{total:10,recorded:3,remaining:7,managed:8}};
  const starts=[], jobs=[];
  let pauses=0, clipboard='';
  w.navigator.clipboard={writeText:async txt=>{clipboard=txt;}};
  class Host extends FakeApp {
    async callServerTool({name,arguments:args}) {
      let data;
      if(name==='radar_snapshot') data=snapshot;
      else if(name==='radar_installed') data=snapshot.installed;
      else if(name==='radar_settings'){
        snapshot.settings={...snapshot.settings,...args};
        data={settings:snapshot.settings,batch:snapshot.batch};
      } else if(name==='radar_run') {
        starts.push(args);
        data={job_id:'job13',action:args.action,status:'queued'};
      } else if(name==='radar_job') {
        const job=jobs.shift();
        assert.ok(job);
        data=typeof job==='function'? await job():job;
      } else if(name==='radar_pause_updates') {
        assert.equal(args.job_id,'job13');
        pauses++;
        data={paused:true};
      } else assert.fail('unexpected '+name);
      return {structuredContent:data};
    }
  }
  const panel=await harness(w,w.document,Host,class{},()=>{},()=>{},resolve=>resolve(),()=>0);
  assert.equal(get('#repeat-days').value,'-2');
  get('#repeat-days').value='0'; await get('#repeat-days').onchange();
  await panel.snapshot();
  assert.equal(get('#repeat-days').value,'0');
  get('#repeat-days').value='-2'; await get('#repeat-days').onchange();
  assert.equal(snapshot.settings.repeat_days,-2);
  const details=get('.candidate-details');
  assert.ok(!details.open && details.querySelector('summary').textContent==='查看详情');
  details.open=true;
  assert.match(details.textContent,/同类文件多次转换.*记录变更.*逐页导出.*Python/);
  assert.equal(details.querySelector('svg, img'),null);
  assert.equal(details.querySelector('ol'),null);
  assert.match(details.textContent,/接入条件.*3.11.*使用限制.*需人工复核/);
  assert.doesNotMatch(details.textContent,/对比两版图纸|试用步骤|对比尺寸|检查是否漏掉变更/);
  assert.doesNotMatch(w.document.getElementById(details.querySelector('summary').dataset.explained).textContent,/试用/);
  // Older cached reports can contain quick_start as their only extra field.
  snapshot.reports.recommend={...report,candidates:[candidate,{project_name:'Legacy',quick_start:'历史试用内容'}]};
  await panel.snapshot();
  assert.equal(w.document.querySelectorAll('.candidate-details').length,1);
  assert.match(get('#candidates').textContent,/Legacy/);
  assert.doesNotMatch(get('#candidates').textContent,/历史试用内容/);
  snapshot.reports.recommend=report;
  await panel.snapshot();
  assert.ok(get('.candidate-scenario').textContent.includes('对比两版图纸'));
  assert.equal(starts.length,0);
  assert.match(get('#discovery-stats').textContent,/复用上轮候选.*复用候选评估.*1 分 10 秒/);
  assert.match(get('.usage-call-data').textContent,/25 秒/);
  const swap=get('#next-batch');
  assert.ok(swap.disabled);
  await swap.onclick();
  assert.equal(starts.length,0);
  snapshot.batch={available:true,remaining:42};
  await panel.snapshot();
  assert.ok(!swap.disabled);
  const hintFor = node => w.document.getElementById(node.dataset.explained)?.textContent;
  assert.match(hintFor(swap),/剩余 42.*额度/);
  assert.match(hintFor(get('#recommend')),/重新搜索 GitHub.*Codex 额度/);
  const preview={total:21,candidates:[{...candidate,project_name:'Preview',project_url:'javascript:evil()'}]};
  jobs.push({status:'running',stage:'ranking'},
    {status:'running',stage:'ranking',preview},
    ()=>{
      assert.ok(!get('#ranking-preview').hidden && swap.disabled);
      assert.match(hintFor(get('#recommend')),/模型比较.*刷新页面.*不会重复/);
      assert.match(hintFor(get('#next-batch')),/请等本轮推荐/);
      assert.equal(get('#generate-tip').tabIndex,0);
      assert.equal(get('#recommend').textContent,'生成中…');
      assert.match(get('#preview-label').textContent,/1 \/ 21/);
      assert.match(get('#preview-list').textContent,/Preview/);
      assert.equal(get('#preview-list a, #preview-list button, #preview-list input, #preview-list .candidate-count'),null);
      assert.equal(get('#candidates .candidate-title').textContent,'Library');
      snapshot.batch={available:false,remaining:0,reason:'候选已用尽'};
      return {status:'completed',result:{candidates:[],search_stats:{batch_empty:true}}};
    });
  const changing=swap.onclick(); await swap.onclick(); await changing;
  assert.deepEqual(starts,[{action:'recommend',next_batch:true}]);
  assert.ok(get('#ranking-preview').hidden && swap.disabled && get('.candidate-details').open);
  assert.match(get('#notice').textContent,/保留上一批/);
  assert.match(hintFor(swap),/候选已用尽/);
  snapshot.recommendation_run={status:'running',stage:'ranking',preview};
  await panel.snapshot();
  assert.ok(!get('#ranking-preview').hidden);
  snapshot.recommendation_run=null;
  await panel.snapshot();
  assert.ok(get('#ranking-preview').hidden);
  // An interrupted ranking has a separate, read-only preview. Refreshing the
  // same preview keeps it open, but switching from live to failed collapses it.
  snapshot.recommendation_run={status:'running',stage:'ranking',preview:{...preview,evaluated:20,verified:40}};
  await panel.snapshot();
  assert.match(get('#recommend-stage').textContent,/已筛选 20 \/ 40/);
  const liveGlyph=get('#recommend-stage svg');
  snapshot.recommendation_run.preview.evaluated=24;
  await panel.snapshot();
  assert.match(get('#recommend-stage').textContent,/已筛选 24 \/ 40/);
  assert.equal(get('#recommend-stage svg'),liveGlyph);
  get('#ranking-preview').open=true;
  await panel.snapshot();
  assert.ok(get('#ranking-preview').open);
  const partial={status:'partial',stage:'ranking',error:'响应中断。',can_resume:true,resume_stage:'ranking',resume_id:'resume-token'};
  snapshot.recommendation_run=partial;
  snapshot.ranking_preview={...preview,evaluated:20,verified:40,candidates:[legacyConfig,{...candidate,project_name:'Pending'}]};
  await panel.snapshot();
  assert.match(get('#recommend-stage').textContent,/中断.*已筛选 20 \/ 40/);
  assert.match(get('#retained-result').textContent,/上次成功结果/);
  assert.ok(!get('#ranking-preview').open && !get('#ranking-preview').hidden);
  assert.match(get('#preview-list').textContent,/Pending/);
  assert.equal(get('#preview-list button, #preview-list input'),null);
  assert.doesNotMatch(get('#candidates').textContent,/Pending|\.config/);
  assert.equal(get('#candidates .candidate-title').textContent,'Library');
  assert.equal(get('#project-total').textContent,'1');
  assert.ok(!get('#resume-recommend').hidden && !get('#resume-recommend').disabled);
  snapshot.reports.recommend=null;
  await panel.snapshot();
  assert.ok(!get('#no-recommendations').hidden && get('#install-tools').hidden);
  assert.equal(get('.install-choice'),null);
  // Even a pre-1.0.10 service with no previous report must not promote a failed preview.
  delete snapshot.ranking_preview;
  snapshot.reports.recommend={search_stats:{ranking_fallback:true},candidates:[legacyConfig]};
  await panel.snapshot();
  assert.ok(!get('#ranking-preview').hidden && !get('#no-recommendations').hidden);
  assert.equal(get('.install-choice'),null);
  assert.doesNotMatch(w.document.body.textContent,/CONFIG_TARGET/);
  assert.equal(starts.length,1);
  snapshot.recommendation_run=null;
  snapshot.reports.recommend=report;
  await panel.snapshot();
  assert.ok(get('#ranking-preview').hidden && get('#no-recommendations').hidden);
  // Simulate a three-line box in jsdom (the browser computes the actual height).
  Object.defineProperty(w.HTMLParagraphElement.prototype,'clientHeight',{configurable:true,get(){return 71;}});
  Object.defineProperty(w.HTMLParagraphElement.prototype,'scrollHeight',{configurable:true,get(){return this.textContent.length>100?215:71;}});
  snapshot.reports.recommend={...report,candidates:[{...candidate,project_description:'按列核对表格数据。'.repeat(30000)}]};
  await panel.snapshot();
  const summary=get('#candidates .candidate-description');
  const toggle=get('#candidates .description-toggle');
  assert.equal(summary.textContent.length,500);
  assert.match(summary.textContent,/…$/);
  assert.equal(toggle.getAttribute('aria-controls'),summary.id);
  assert.equal(toggle.getAttribute('aria-expanded'),'false');
  toggle.click();
  assert.equal(toggle.getAttribute('aria-expanded'),'true');
  assert.ok(summary.classList.contains('expanded'));
  toggle.click();
  assert.equal(toggle.getAttribute('aria-expanded'),'false');
  assert.ok(!summary.classList.contains('expanded'));
  snapshot.reports.recommend=report;
  await panel.snapshot();
  assert.equal(get('#candidates .description-toggle'),null);
  delete w.HTMLParagraphElement.prototype.clientHeight;
  delete w.HTMLParagraphElement.prototype.scrollHeight;
  assert.ok(get('#efficiency').hidden);
  assert.equal(get('#workspace #efficiency, #workspace #diagnosis-list, #workspace #refresh-efficiency'),null);
  assert.equal(get('#efficiency').dataset.panel,'efficiency');
  const beforeDiagnosis = starts.length;
  await get('[data-tab="efficiency"]').onclick();
  assert.equal(get('#efficiency').hidden,false);
  assert.equal(get('#workspace').hidden,true);
  assert.match(get('#diagnosis-list').textContent,/生成诊断/);
  assert.equal(starts.length,beforeDiagnosis);
  const hint='请检查批量转换的重复步骤。';
  const context={usage_evidence:[],efficiency:{days:14,threads_examined:6,partial:true,items:[
    {title:'文档转换',evidence:'3 个会话，6 次调用',reuse:'现有工具可复用',project:'Library',
     automation:'可生成命令模板',prompt:hint,repository:'https://github.com/demo/library'},
    {title:'<svg>',evidence:'<img>',project:'<script>',repository:'https://example.org/'}
  ]}};
  snapshot.reports.context=context;
  await panel.snapshot();
  assert.match(get('#diagnosis-window').textContent,/上次诊断.*本地规则/);
  assert.match(get('#diagnosis-mode').textContent,/Codex 账号.*消耗 Codex 额度/);
  assert.equal(starts.length,beforeDiagnosis);
  assert.match(get('#efficiency').textContent,/3 个会话.*可复用.*Library.*命令模板/);
  assert.equal(get('#efficiency script, #efficiency svg:not(.radar-motion), #efficiency img, #efficiency [onload]'),null);
  assert.equal(get('#efficiency svg').parentElement,get('.copy-optimization'));
  assert.equal(get('#efficiency svg').dataset.motion,'copy');
  assert.equal(w.document.querySelectorAll('#efficiency a').length,1);
  await get('.copy-optimization').onclick();
  assert.equal(get('.copy-optimization svg').dataset.motion,'copied');
  assert.equal(clipboard,hint);
  assert.doesNotMatch(get('#diagnosis-list').textContent,/如何验证/);
  assert.equal(get('#efficiency').hidden,false);
  assert.equal(get('#efficiency-count').textContent,'2 条建议');
  assert.equal(get('#refresh-efficiency').textContent,'生成诊断');
  assert.equal(get('#diagnosis-list').hasAttribute('aria-busy'),false);
  await get('[data-tab="workspace"]').onclick();
  assert.ok(get('#efficiency').hidden && !get('#workspace').hidden);
  await get('[data-tab="efficiency"]').onclick();
  assert.equal(get('#efficiency').hidden,false);
  assert.match(get('#diagnosis-window').textContent,/14 天.*6 个会话/);
  snapshot.dismissed_repos=['demo/library'];
  await panel.snapshot();
  assert.equal(get('#efficiency a'),null);
  assert.doesNotMatch(get('#efficiency').textContent,/Library/);
  const diagnosticButton=get('#refresh-efficiency');
  const diagnosis = {mode:'openai',model:'gpt-6.3-astra',reasoning_effort:'max',
    days:14,threads_examined:26,partial:true,elapsed_seconds:5.5,generated_at:'2026-12-25T01:00:00Z',
    items:[{title:'重复生成演示稿',evidence:'两个会话中读取了演示工具。',finding:'可能需要逐页检查母版。',
      reuse:'复用现有模板。',project:'',automation:'先试一页，核对标题。',check:'检查长标题与字号。',prompt:'优化幻灯片。'}]};
  const diagnosisUsage={...apiUsage,run_id:'dia01',calls:[{...apiUsage.calls[0],stage:'diagnosis'}]};
  const show = report => () => {
    snapshot.reports.diagnose=report;
    snapshot.diagnosis_run={status:'completed'};
    return {status:'completed',result:report};
  };
  snapshot.settings={...snapshot.settings,use_codex_model:true,model_provider:'openai',api_model:diagnosis.model,
    reasoning_effort:'max',api_planning_model:'gpt-6.2-sol',api_planning_effort:'low'};
  await panel.snapshot();
  assert.ok(diagnosticButton.disabled);
  assert.match(get('#diagnosis-mode').textContent,/API Key/);
  await diagnosticButton.onclick();
  assert.equal(starts.length,beforeDiagnosis);
  snapshot.api_key_configured=true;
  await panel.snapshot();
  assert.match(get('#diagnosis-mode').textContent,/OpenAI API.*gpt-6.3-astra.*极高.*计费/);
  assert.doesNotMatch(get('#diagnosis-mode').textContent,/6.2-sol/);
  assert.match(hintFor(diagnosticButton),/手动.*脱敏.*不发送完整对话/);
  jobs.push({status:'running',stage:'diagnosis',usage_runs:[diagnosisUsage]},async()=>{
    assert.ok(diagnosticButton.disabled && get('#recommend').disabled && get('#check-updates').disabled);
    assert.match(get('#diagnosis-status').textContent,/分析重复步骤.*保留上次/);
    assert.equal(get('#diagnosis-status svg').dataset.motion,'comparing');
    assert.equal(get('#diagnosis-list').getAttribute('aria-busy'),'true');
    assert.match(get('.usage-model').textContent,/效率诊断.*OpenAI API/);
    assert.match(get('.usage-call-head').textContent,/效率诊断/);
    await get('[data-tab="calls"]').onclick();
    await get('[data-tab="efficiency"]').onclick();
    snapshot.usage_runs=[diagnosisUsage];
    return show(diagnosis)();
  });
  const diagnosing=diagnosticButton.onclick();
  await diagnosticButton.onclick();await diagnosing;
  assert.deepEqual(starts.slice(beforeDiagnosis),[{action:'diagnose'}]);
  assert.equal(diagnosticButton.textContent,'重新诊断');
  assert.ok(!diagnosticButton.disabled && get('#diagnosis-status').hidden);
  assert.equal(get('#efficiency-count').textContent,'1 条建议');
  assert.match(get('#diagnosis-mode').textContent,/上次及下次.*OpenAI API.*极高/);
  assert.match(get('#diagnosis-window').textContent,/14 天.*26 个会话.*6 秒/);
  assert.match(get('#diagnosis-list').textContent,/可能的重复步骤.*检查母版.*复用现有模板.*如何验证.*检查长标题与字号/);
  assert.doesNotMatch(get('#diagnosis-list').textContent,/推荐项目|文档转换/);
  await get('.copy-optimization').onclick();
  assert.equal(clipboard,'优化幻灯片。');
  jobs.push(()=>{snapshot.diagnosis_run={status:'failed',stage:'diagnosis',error:'API 超时。'};
    return snapshot.diagnosis_run;});
  await diagnosticButton.onclick();
  assert.match(get('#diagnosis-status').textContent,/API 超时.*保留上次/);
  assert.match(get('#diagnosis-list').textContent,/重复生成演示稿/);
  snapshot.diagnosis_run.error='bearer sk-private';
  await panel.snapshot();
  assert.doesNotMatch(get('#diagnosis-status').textContent,/private|bearer/);
  snapshot.diagnosis_run={status:'running',stage:'saving'};
  await panel.snapshot();
  assert.ok(diagnosticButton.disabled && get('#recommend').disabled);
  assert.match(get('#diagnosis-status').textContent,/正在保存/);
  const noExtra=starts.length;
  await diagnosticButton.onclick();
  assert.equal(starts.length,noExtra);
  snapshot.diagnosis_run=null;
  await panel.snapshot();
  await get('[data-tab="installed"]').onclick();
  jobs.push(()=>{snapshot.reports.context={usage_evidence:[]};return {status:'completed',result:snapshot.reports.context};});
  await get('#installed [data-run="context"]').onclick();
  assert.deepEqual(starts.slice(noExtra),[{action:'context'}]);
  assert.match(get('#diagnosis-list').textContent,/重复生成演示稿/);
  snapshot.settings.use_codex_model=false;
  await panel.snapshot();
  assert.match(get('#diagnosis-mode').textContent,/本地规则.*不消耗模型额度/);
  assert.match(get('#diagnosis-window').textContent,/上次诊断.*OpenAI API/);
  assert.doesNotMatch(hintFor(diagnosticButton),/计费/);
  jobs.push(show({...diagnosis,mode:'rules',items:[],skipped:'insufficient_evidence'}));
  await diagnosticButton.onclick();
  assert.match(get('#diagnosis-list').textContent,/未调用模型/);
  jobs.push(show({...diagnosis,items:[]}));
  await diagnosticButton.onclick();
  assert.match(get('#diagnosis-list').textContent,/模型已完成分析/);
  assert.doesNotMatch(get('#diagnosis-list').textContent,/未调用模型/);
  console.log('PASS: manual diagnosis, billing disclosure, context isolation, legacy results, in-flight locks, failure retention and usage.');
  await get('[data-tab="installed"]').onclick();
  assert.match(get('#update-coverage').textContent,/3 \/ 10.*7 项待查/);
  assert.ok(get('.update-choice'));
  snapshot.update_coverage={...snapshot.update_coverage,stale_ids:[item.id]};
  await panel.snapshot();
  assert.equal(get('.update-choice'),null);
  assert.match(get('.update-row').textContent,/待复核/);
  snapshot.update_coverage={...snapshot.update_coverage,stale_ids:[]};
  await panel.snapshot();
  assert.ok(get('.update-choice'));
  for(const replacement of [{...item,version:null},{...item,installation_id:'new'},{...item,managed_by:'owner'}]) {
    snapshot.installed={items:[replacement]};
    await panel.snapshot();
    assert.equal(get('.update-choice'),null);
    assert.ok(get('#update-tools').hidden);
    assert.doesNotMatch(get('.update-row').textContent,/上游 1.1.0/);
  }
  assert.match(get('.update-row').textContent,/随插件管理/);
  const progress={run_id:'job13',done:3,total:10,remaining:7};
  jobs.push({status:'running',update_progress:{...progress,status:'running'}},
    async ()=>{
      assert.equal(get('#update-meter').value,3);
      assert.ok(!get('#pause-updates').hidden && !get('#pause-updates').disabled);
      await get('#pause-updates').onclick();
      await get('#pause-updates').onclick();
      snapshot.update_progress={...progress,status:'paused'};
      return {status:'completed',update_progress:snapshot.update_progress,result:{results:[]}};
    });
  await get('#check-updates').onclick();
  assert.equal(pauses,1);
  assert.equal(get('#check-updates').textContent,'继续检查');
  assert.match(get('#update-progress').textContent,/已暂停/);
  assert.equal(get('#update-progress-label svg').dataset.motion,'paused');
  jobs.push(()=>{snapshot.update_progress={...progress,status:'completed',done:10,remaining:0};return {
    status:'completed',result:{results:[]},update_progress:snapshot.update_progress};});
  await get('#check-updates').onclick();
  assert.ok(get('#update-progress').hidden);
  assert.deepEqual(starts.slice(-2),[{action:'updates'},{action:'updates'}]);
  const limited={...progress,status:'limited',retry_at:Math.floor(Date.now()/1000)+30};
  const stop=get('#stop-update-retry'), check=get('#check-updates');
  const finish=update_progress=>()=>{
    snapshot.update_progress=update_progress;
    return {status:'completed',update_progress,result:{results:[]}};
  };
  snapshot.update_progress=limited;
  await panel.snapshot(); // Reopening a panel must never arm a retry.
  for (const bad of [{retry_at:null},{retry_at:0},{retry_at:1},{run_id:'other'},{remaining:0}]) {
    jobs.push(finish({...limited,...bad}));
    await check.onclick();
  }
  jobs.push(async()=>{
    await get('#pause-updates').onclick(); // Race between pause and a rate-limited job.
    return finish(limited)();
  });
  await check.onclick();
  assert.equal(pauses,2);
  jobs.push(async()=>{
    await get('[data-tab="calls"]').onclick();
    await get('[data-tab="installed"]').onclick();
    return finish(limited)();
  });
  await check.onclick();
  assert.equal(retries.length,0);
  assert.ok(stop.hidden && !check.hidden);
  for (const reason of ['cancel','page','hidden','other job','other window','resume']) {
    jobs.push(finish(limited));
    await check.onclick();
    assert.ok(!stop.hidden && check.hidden);
    assert.match(get('#update-progress-label').textContent,/自动续查/);
    const previousStarts=starts.length;
    const fire=retries.shift();
    if (reason==='cancel') stop.click();
    if (reason==='page') {
      await get('[data-tab="calls"]').onclick();
      await get('[data-tab="installed"]').onclick();
    }
    if (reason==='hidden') {
      w.document.hidden=true;
      w.document.dispatchEvent(new w.Event('visibilitychange'));
      w.document.hidden=false;
      w.document.dispatchEvent(new w.Event('visibilitychange'));
    }
    if (reason==='other job') snapshot.recommendation_run={status:'running',stage:'ranking'};
    if (reason==='other window') snapshot.update_progress={...limited,run_id:'new'};
    if (reason==='resume') jobs.push(finish({...progress,status:'completed',done:10,remaining:0}));
    await Promise.all([fire(),fire()]);
    assert.equal(starts.length,previousStarts+Number(reason==='resume'),reason);
    assert.ok(stop.hidden && !check.hidden);
    assert.equal(retries.length,0);
    snapshot.recommendation_run=null;
    await panel.snapshot();
  }
  assert.deepEqual(starts.at(-1),{action:'updates'});
  jobs.push(finish(limited),finish({...progress,status:'completed',done:10,remaining:0}));
  await check.onclick();
  snapshot.installed={...snapshot.installed,refreshing:true};
  const beforeScan=starts.length;
  await retries.shift()();
  assert.match(get('#update-progress-label').textContent,/扫描结束后自动续查/);
  assert.equal(starts.length,beforeScan);
  snapshot.installed={...snapshot.installed,refreshing:false};
  await retries.shift()();
  assert.equal(starts.length,beforeScan+1);
  assert.equal(jobs.length,0);
  assert.equal(retries.length,0);
  console.log('PASS: rate-limit resume only for the current visible update job, cancellation and race protection.');
  w.close();
  console.log('PASS: smart repeat policy, details, explicit batch, preview, elapsed time, diagnosis prompt, stale coverage and pause/resume.');
}
const built=await readFile('app.html','utf8');
assert.ok(built.includes('@keyframes rm-breathe'));
assert.ok(built.includes('prefers-reduced-motion:reduce'));
assert.ok(!built.includes('stage-spin'));
const logo=(await readFile('../assets/radar.svg','utf8')).trim();
assert.ok(built.includes(logo));
d.querySelector('script').remove();
d.querySelector('style').textContent=(await Promise.all(['style.css','motion.css'].map(f=>readFile(f,'utf8')))).join('\n');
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
console.log('PASS: connection test isolation, retries, stale replies, legacy fallback, failure details and the dedicated call ledger with source/status filters, grouped details and independent totals.');
dom.window.close();
