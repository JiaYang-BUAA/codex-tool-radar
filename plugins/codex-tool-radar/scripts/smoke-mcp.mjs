import { Client } from '../ui/node_modules/@modelcontextprotocol/sdk/dist/esm/client/index.js';
import { StdioClientTransport } from '../ui/node_modules/@modelcontextprotocol/sdk/dist/esm/client/stdio.js';
import { fileURLToPath } from 'node:url';
import { readFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname, resolve } from 'node:path';
import { createRequire } from 'node:module';
const {JSDOM} = createRequire(new URL('../ui/package.json', import.meta.url))('jsdom');
const root = new URL('../', import.meta.url);
const config = JSON.parse(readFileSync(new URL('.mcp.json', root), 'utf8')).mcpServers['tool-radar'];
const client = new Client({ name: 'radar-smoke', version: '1' });
const sandbox = mkdtempSync(join(resolve(tmpdir()), 'radar-stdio-test-'));
const deadline = setTimeout(() => { console.error('MCP test timeout'); process.exit(1); }, 60000);
try {
  await client.connect(new StdioClientTransport({ command: config.command, args: config.args, cwd: fileURLToPath(root),
    env: {CODEX_HOME: sandbox} }));
  console.log('connected');
  const listed = await client.listTools();
  for (const name of ['radar_open','radar_snapshot','radar_run','radar_pause_updates','radar_job','radar_settings','radar_key_public','radar_history','radar_feedback','radar_models','radar_test_connection','radar_github_quota','radar_github_token']) if (!listed.tools.some(tool => tool.name === name)) throw Error('Missing tool ' + name);
  if (!listed.tools.find(t=>t.name==='radar_run').inputSchema.properties.action.enum.includes('diagnose'))
    throw Error('Missing manual diagnosis');
  const entry = listed.tools.find(tool => tool.name === 'radar_open');
  const stableUri = 'ui://tool-radar/app.html';
  if (entry._meta.ui.resourceUri !== stableUri || entry._meta['openai/outputTemplate'] !== stableUri ||
      !(await client.listResources()).resources.some(r => r.uri === stableUri))
    throw Error('The sidebar must advertise the stable panel URI');
  const resource = await client.readResource({ uri: entry._meta.ui.resourceUri });
  const opened = await client.callTool({ name: 'radar_open' });
  if (opened.isError || !opened.structuredContent?.version || opened.structuredContent?.reports) {
    throw Error('Opening the panel must return only the version');
  }
  const version = JSON.parse(readFileSync(new URL('.codex-plugin/plugin.json', root), 'utf8')).version;
  if (opened.structuredContent.version !== version || resource.contents[0].uri !== stableUri ||
      !resource.contents[0].text.includes(`<span id="version">工具雷达 ${version}</span>`))
    throw Error('Opening tool, panel and manifest versions must match');
  const initial = (await client.callTool({name:'radar_snapshot',arguments:{}})).structuredContent;
  if (initial.version !== version) throw Error('Stale snapshot');
  if (initial.settings.work_days !== 7 || initial.settings.repeat_days !== -2) throw Error('Invalid defaults');
  if (initial.recommendation_failures?.length !== 0) throw Error('New home contains failures');
  if (initial.api_key_source === 'none') {
    const probe = (await client.callTool({name:'radar_test_connection',arguments:{}})).structuredContent;
    if (probe.ok || probe.code !== 'missing_key' || probe.attempts !== 0) throw Error('Unexpected credential probe');
  }
  const astra = 'gpt-6.3-astra';
  if (initial.effort_options.openai[astra].join() !== 'low,medium,high,xhigh,max') throw Error('Astra effort list');
  if (!listed.tools.find(t=>t.name==='radar_settings').inputSchema.properties.reasoning_effort.enum.includes('max')) throw Error('Missing max in schema');
  if (initial.usage_runs?.length !== 0) throw Error('New home contains usage history');
  const page = new JSDOM(resource.contents[0].text).window.document;
  const calls = page.querySelector('#calls[data-panel="calls"]');
  const workspace = page.querySelector('[data-panel="workspace"]');
  if (!calls || page.querySelector('[data-tab="calls"]')?.textContent.trim() !== '调用记录')
    throw Error('Missing call history tab or panel');
  for (const id of ['model-usage', 'recommend-failures']) {
    if (!calls.querySelector('#' + id) || page.querySelectorAll('#' + id).length !== 1)
      throw Error('Call history should exclusively contain ' + id);
  }
  if (!workspace?.querySelector('#recommend-run') || !workspace.querySelector('#resume-recommend') || !workspace.querySelector('#next-batch'))
    throw Error('The workspace must retain progress and resume controls');
  if (!page.querySelector('[data-tab="efficiency"]') || !page.querySelector('[data-panel="efficiency"] #refresh-efficiency')
      || workspace.querySelector('#diagnosis-list')) throw Error('Missing dedicated efficiency page');
  page.defaultView.close();
  for (const v of [version,'1.0.0','0.14.0','0.13.1','0.13.0','0.12.5','0.9.0','0.9.1','0.9.2','0.9.3','0.9.4']) {
    const uri = 'ui://tool-radar/'+v+'/app.html';
    const previous = await client.readResource({uri});
    if (previous.contents[0].uri !== uri || previous.contents[0].text !== resource.contents[0].text)
      throw Error('Panel resource mismatch at ' + uri);
  }
  if (initial.recommendation_run !== null || !resource.contents[0].text.includes('resume-recommend'))
    throw Error('Bad initial resume state');
  const history = (await client.callTool({name:'radar_history',arguments:{filter:'all',limit:30,offset:0}})).structuredContent;
  if (history.total !== 0) throw Error('New home contains history');
  if (process.platform === 'win32') {
    const send = async (name, args = {}) => (await client.callTool({name,arguments:args})).structuredContent;
    const {jwk} = await send('radar_key_public');
    const publicKey = await crypto.subtle.importKey('jwk',jwk,{name:'RSA-OAEP',hash:'SHA-256'},false,['encrypt']);
    const test = 'sk-test-'+crypto.randomUUID();
    const encrypted = await crypto.subtle.encrypt({name:'RSA-OAEP'},publicKey,new TextEncoder().encode(test));
    const settings = {recommend_hours:0,updates_hours:0,model_provider:'openai',use_codex_model:true,api_model:astra,reasoning_effort:'max'};
    const saved = await send('radar_settings',{...settings, api_key_encrypted:Buffer.from(encrypted).toString('base64')});
    const status = await send('radar_snapshot');
    if (status.settings.reasoning_effort !== 'max' || saved.settings.reasoning_effort !== 'max') throw Error('Astra max not saved');
    if (status.api_key_source !== 'saved' || JSON.stringify([saved,status]).includes(test)) throw Error('Key storage failed');
    const removed = await send('radar_settings',{...settings,remove_api_key:true});
    if (removed.api_key_source === 'saved') throw Error('Key removal failed');
    console.log('encrypted settings round trip passed');
  }
  const started = (await client.callTool({ name: 'radar_run', arguments: { action: 'context' } })).structuredContent;
  let job;
  do {
    await new Promise(resolve => setTimeout(resolve, 1000));
    job = (await client.callTool({ name: 'radar_job', arguments: { job_id: started.job_id } })).structuredContent;
  } while (['queued', 'running'].includes(job.status));
  if (job.status !== 'completed') throw Error('Context job failed');
  const snapshot = (await client.callTool({ name: 'radar_snapshot' })).structuredContent;
  if (!snapshot.settings || !snapshot.reports.context || 'recent_threads' in job.result ||
      'recent_threads' in snapshot.reports.context) throw Error('Invalid or overbroad snapshot');
  console.log('context completed:', job.result.coverage.db_threads_examined, 'threads');
} finally {
  clearTimeout(deadline);
  await client.close();
  if (dirname(resolve(sandbox)) === resolve(tmpdir())) rmSync(sandbox, {recursive: true, force: true});
}
