import {build} from 'esbuild';
import {readFile,writeFile} from 'node:fs/promises';
import {spawnSync} from 'node:child_process';
const result=await build({entryPoints:['app.js'],bundle:true,write:false,minify:true,format:'esm',target:'es2022'});
const script=result.outputFiles[0].text.replace(/<\/script/gi,()=>'<\\/script');
const style=(await Promise.all(['style.css','motion.css'].map(path=>readFile(path,'utf8')))).join('\n');
const logo=(await readFile('../assets/radar.svg','utf8')).trim();
// Functional replacements preserve literal $&, $`, $' and $$ in SDK code.
const html=(await readFile('index.html','utf8')).replace('<!--RADAR_ICON-->',()=>logo).replace('/*STYLE*/',()=>style).replace('/*SCRIPT*/',()=>script);
const embedded=html.match(/<script type="module">([\s\S]*?)<\/script>/)?.[1];
if(embedded!==script)throw new Error('Embedded script changed during HTML assembly');
const checked=spawnSync(process.execPath,['--input-type=module','--check'],{input:embedded,encoding:'utf8'});
if(checked.status!==0)throw new Error(checked.stderr||'Bundled script syntax check failed');
await writeFile('app.html',html,'utf8');
console.log('Built ui/app.html ('+Buffer.byteLength(html)+' bytes); embedded module syntax verified.');
