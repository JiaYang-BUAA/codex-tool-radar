import assert from 'node:assert/strict';
import {readFile,writeFile,mkdir} from 'node:fs/promises';
import {JSDOM} from 'jsdom';
const html=await readFile('index.html','utf8');
const dom=new JSDOM(html,{url:'https://local-ui.invalid'});
const calls=[];
const timers = new Map();
let timerId = 0;
const firstWindow = dom.window;
Object.defineProperty(firstWindow, 'parent', {value: {}});
Object.defineProperty(firstWindow.document, 'hidden', {value: false, writable: true});
firstWindow.setTimeout = (fn, delay) => {
  timers.set(++timerId, {fn, delay});
  return timerId;
};
firstWindow.clearTimeout = id => timers.delete(id);

let savedSettings={recommend_hours:24,updates_hours:72};
const reports={recommend:{generated_at:'2026-11-19T04:00:00Z',candidates:[{skill_name:'sample-skill',skill_url:'https://github.com/example/tool/blob/main/skills/sample/SKILL.md',full_name:'example/tool',html_url:'https://github.com/example/tool',stargazers_count:42,description:'Repository description must not appear',skill_description:'<script>evil()</script> 帮助处理文档。',reason:'适合处理最近的文档修订。第二句不应显示。',checked_at:'2026-11-19T04:00:00Z'}]},context:{generated_at:'2026-11-19T04:00:00Z',coverage:{db_threads_examined:5},usage_evidence:[{type:'skill_read',name:'fluent-simulation',count:4},{type:'skill_read_failed_attempt',name:'failed-skill',count:99},{type:'mcp_tool',name:'mcp',count:5}]},updates:{results:[{name:'test',status:'update_available',kind:'skill'},{name:'broken',status:'check_failed',kind:'mcp'}]}};
class FakeApp{addEventListener(){}getHostContext(){return {theme:'light'}}async connect(){}async callServerTool(args){calls.push(args);let data;if(args.name==='radar_snapshot')data={reports,settings:savedSettings,version:'0.5.3'};else if(args.name==='radar_run')data={job_id:'job',status:'running',action:args.arguments.action};else if(args.name==='radar_job')data={status:'completed',action:'recommend',result:reports.recommend};else if(args.name==='radar_settings'){savedSettings={...args.arguments};data={settings:savedSettings}};return {structuredContent:data}}}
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
assert.equal(d.querySelector('#use-codex-model').checked,false);
assert.equal(api.state.settings.use_codex_model,false);
assert.equal(api.state.settings.recommendation_count,8);
assert.equal(d.querySelector('#recommendation-count').value,'8');
assert.match(d.querySelector('#recommendation-count-help').textContent,/手动和定时生成均适用/);
assert.match(d.querySelector('#recommendation-count-help').textContent,/较少时会少于设置值/);
assert.equal(d.querySelector('#last-recommend-mode').textContent,'上一份推荐：本地规则');
assert.match(d.querySelector('#model-cost').textContent,/手动和定时.*消耗 Codex 额度/);
assert.match(d.querySelector('#model-data').textContent,/本地近期工作摘要/);
assert.match(d.querySelector('#model-data').textContent,/GitHub.*通用关键词/);
assert.match(d.querySelector('#model-data').textContent,/刷新已有结果不调用模型，不消耗额度/);
reports.recommend.recommendation_mode='codex';await api.snapshot();
assert.equal(d.querySelector('#last-recommend-mode').textContent,'上一份推荐：Codex 模型分析');
assert.equal(d.querySelector('#use-codex-model').checked,false);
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
for(const [value,length] of [['updates',1],['all',287],['unknown',286],['attention',3]]){
  filter.value=value;
  filter.onchange();
  assert.equal(d.querySelectorAll('.update-row').length,length);
}
reports.updates.results.splice(0,284);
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
await d.querySelector('#settings-form').onsubmit({preventDefault(){}});
assert.deepEqual(calls.filter(c=>c.name==='radar_settings').at(-1).arguments,{recommend_hours:168,updates_hours:0,use_codex_model:true,recommendation_count:12});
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
d.querySelector('#use-codex-model').checked=false;
d.querySelector('#use-codex-model').onchange();
await d.querySelector('#settings-form').onsubmit({preventDefault(){}});
assert.equal(calls.filter(c=>c.name==='radar_settings').at(-1).arguments.use_codex_model,false);
for(const invalid of ['0','31','1.5','']){
 const before=calls.filter(c=>c.name==='radar_settings').length;
 d.querySelector('#recommendation-count').value=invalid;
 d.querySelector('#recommendation-count').onchange();
 await d.querySelector('#settings-form').onsubmit({preventDefault(){}});
 assert.equal(calls.filter(c=>c.name==='radar_settings').length,before);
 assert.match(d.querySelector('#notice').textContent,/1–30/);
}
for(const valid of [1,30]){
 d.querySelector('#recommendation-count').value=String(valid);
 d.querySelector('#recommendation-count').onchange();
 await d.querySelector('#settings-form').onsubmit({preventDefault(){}});
 assert.equal(calls.filter(c=>c.name==='radar_settings').at(-1).arguments.recommendation_count,valid);
 await api.snapshot();
 assert.equal(d.querySelector('#recommendation-count').value,String(valid));
}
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
assert.equal(d.querySelector('#save-settings').disabled, true);
releaseRead({structuredContent: {reports, settings: null, warnings: ['推荐记录已损坏。']}});
await Promise.all([firstRead, secondRead]);
assert.match(d.querySelector('#data-warnings').textContent, /推荐记录已损坏/);
assert.equal(d.querySelector('#save-settings').disabled, true);
assert.equal(d.querySelector('#recommend').disabled, true);
assert.equal(d.querySelector('#recommendation-count').disabled, true);
await d.querySelector('#settings-form').onsubmit({preventDefault(){}});
assert.equal(started, 1);
api.app.callServerTool = originalCall;
await api.snapshot();
assert.equal(d.querySelector('#data-warnings').hidden, true);
assert.equal(d.querySelector('#save-settings').disabled, false);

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
    this.ontoolresult({structuredContent: {version: '0.5.3'}});
  }
  async callServerTool() {
    coldReads++;
    if (coldReads === 1) throw new Error('Unavailable');
    return {structuredContent: {reports, settings: savedSettings}};
  }
}
const cold = await harness(coldDom.window, coldDom.window.document, ColdHost, class {}, () => {}, () => {});
assert.equal(cold.state.settingsLoaded, false);
assert.equal(coldDom.window.document.querySelector('#save-settings').disabled, true);
assert.equal(coldDom.window.document.querySelector('#recommend').disabled, true);
await coldDom.window.document.querySelector('#settings-form').onsubmit({preventDefault() {}});
assert.equal(coldReads, 1);
await coldDom.window.document.querySelector('#refresh').onclick();
assert.equal(coldReads, 2);
assert.equal(cold.state.settingsLoaded, true);
assert.equal(coldDom.window.document.querySelector('#recommend').disabled, false);
coldDom.window.close();

assert.match(d.querySelector('.settings-note').textContent,/关闭 Codex 也会继续检查/);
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
d.querySelector('[data-tab="settings"]').onclick();
await writeFile('shots/settings-fixture.html',dom.serialize(),'utf8');
console.log('PASS: startup, host retry, visibility, request coalescing, settings lock, warnings, recommendation count legacy default 8, 1–30 integer validation, persisted reload and both bounds; model mode/settings, actual report mode, quota copy, project cards, usage and updates.');
dom.window.close();
