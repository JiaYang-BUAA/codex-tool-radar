import { Client } from '../ui/node_modules/@modelcontextprotocol/sdk/dist/esm/client/index.js';
import { StdioClientTransport } from '../ui/node_modules/@modelcontextprotocol/sdk/dist/esm/client/stdio.js';
import { fileURLToPath } from 'node:url';
import { readFileSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname, resolve } from 'node:path';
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
  for (const name of ['radar_open','radar_snapshot','radar_run','radar_job','radar_settings']) if (!listed.tools.some(tool => tool.name === name)) throw Error('Missing tool ' + name);
  const entry = listed.tools.find(tool => tool.name === 'radar_open');
  const resource = await client.readResource({ uri: entry._meta.ui.resourceUri });
  const opened = await client.callTool({ name: 'radar_open' });
  if (opened.isError || !opened.structuredContent?.version || opened.structuredContent?.reports) {
    throw Error('Opening the panel must return only the version');
  }
  if (!resource.contents[0].text.includes('工具雷达')) throw Error('Missing UI');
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
