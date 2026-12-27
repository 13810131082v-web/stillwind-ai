// Developer smoke test: drives a separate headless Chrome over CDP.
// Usage: node scripts/ui-smoke.mjs [debugPort] [projectRoot]
import fs from 'node:fs';
import path from 'node:path';
const port = process.argv[2] || '9333';
const root = path.resolve(process.argv[3] || path.join(import.meta.dirname, '..'));
const outDir = path.join(root, 'data', 'dev'); fs.mkdirSync(outDir, { recursive: true });
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
const pages = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
const target = pages.find(p => p.type === 'page' && p.url.includes('127.0.0.1:8765'));
if (!target) throw new Error('No Stillwind page on debug port ' + port);
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => { ws.addEventListener('open', resolve, {once:true}); ws.addEventListener('error', reject, {once:true}); });
let seq = 0; const pending = new Map(); const errors = [];
ws.addEventListener('message', event => {
  const msg = JSON.parse(event.data);
  if (msg.id && pending.has(msg.id)) { const {resolve, reject} = pending.get(msg.id); pending.delete(msg.id); msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result); }
  if (msg.method === 'Runtime.exceptionThrown') errors.push(msg.params.exceptionDetails.text + ' ' + (msg.params.exceptionDetails.exception?.description || ''));
  if (msg.method === 'Log.entryAdded' && msg.params.entry.level === 'error') errors.push(msg.params.entry.text);
});
const send = (method, params = {}) => new Promise((resolve, reject) => { const id = ++seq; pending.set(id, {resolve, reject}); ws.send(JSON.stringify({id, method, params})); });
const evaluate = async (expression) => { const result = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true}); if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails)); return result.result.value; };
const waitFor = async (expression, label, timeout = 30000) => { const start = Date.now(); while (Date.now() - start < timeout) { if (await evaluate(expression)) return; await sleep(180); } throw new Error('Timed out waiting for ' + label); };
const shot = async (name) => { const {data} = await send('Page.captureScreenshot', {format:'png', captureBeyondViewport:false}); fs.writeFileSync(path.join(outDir, name), Buffer.from(data, 'base64')); };
const click = async (selector) => { const ok = await evaluate(`(()=>{const n=document.querySelector(${JSON.stringify(selector)}); if(!n)return false; n.click(); return true;})()`); if (!ok) throw new Error('Missing ' + selector); };
const mouse = async (type,x,y,buttons=0) => send('Input.dispatchMouseEvent', {type,x,y,button: type==='mouseMoved' ? 'none' : 'left',buttons,clickCount:type==='mouseMoved'?0:1});
const report = {};
try {
  await send('Runtime.enable'); await send('Log.enable'); await send('Page.enable');
  await waitFor(`document.readyState==='complete' && document.querySelectorAll('.example-card').length===1`, 'initial page');
  report.viewport = await evaluate(`({w:innerWidth,h:innerHeight,dpr:devicePixelRatio})`);
  await shot('ui_initial.png');
  // 1. Open bundled sample. It should auto-preview without an API key.
  await click('.example-card');
  await waitFor(`!document.querySelector('#previewVideo').hidden && document.querySelector('#previewVideo').readyState>=2 && document.querySelectorAll('.layer-item').length===9`, 'sample preview', 30000);
  await sleep(600);
  report.sample = await evaluate(`({file:document.querySelector('#fileName').textContent,dims:document.querySelector('#imageDims').textContent,layers:document.querySelectorAll('.layer-item').length,label:document.querySelector('#playLabel').textContent,videoTime:document.querySelector('#previewVideo').currentTime,status:document.querySelector('#previewStatus').textContent})`);
  if (!/^https?:/.test(report.sample.videoTime? 'ok':'ok')) {}
  if (!(report.sample.videoTime > 0)) throw new Error('Preview video is not playing');
  await shot('ui_sample.png');
  // 2. Add manually painted glow layer and paint a short stroke over a light.
  await click('.add-layer[data-add="glow"]');
  await waitFor(`document.querySelectorAll('.layer-item').length===10`, 'glow layer');
  const rect = await evaluate(`(()=>{const r=document.querySelector('#artboard').getBoundingClientRect();return {x:r.left,y:r.top,w:r.width,h:r.height}})()`);
  const p = (u,v) => [Math.round(rect.x+rect.w*u),Math.round(rect.y+rect.h*v)];
  let [x,y] = p(.22,.325); await mouse('mouseMoved',x,y); await mouse('mousePressed',x,y,1);
  for(let i=1;i<=12;i++){ [x,y]=p(.22+i*.008,.325+i*.004); await mouse('mouseMoved',x,y,1); await sleep(16); }
  await mouse('mouseReleased',x,y,0); await sleep(250);
  report.manualGlow = await evaluate(`document.querySelector('.layer-item[data-id="'+document.querySelector('.layer-item.selected').dataset.id+'"] .layer-meta').textContent`);
  if (!report.manualGlow.includes('1 笔')) throw new Error('Paint stroke did not reach the selected layer: '+report.manualGlow);
  report.afterEdit = await evaluate(`({label:document.querySelector('#playLabel').textContent,dirtyStatus:document.querySelector('#previewStatus').textContent})`);
  await shot('ui_edited.png');
  // 3. Regenerate preview and verify it finishes.
  await click('#playBtn');
  await waitFor(`!document.querySelector('#stageBusy').hidden`, 'preview busy', 3000);
  await waitFor(`document.querySelector('#stageBusy').hidden && document.querySelector('#previewVideo').readyState>=2`, 'new preview', 30000);
  await sleep(500);
  report.regenerated = await evaluate(`({status:document.querySelector('#previewStatus').textContent,label:document.querySelector('#playLabel').textContent,playing:!document.querySelector('#previewVideo').paused})`);
  // remove manual layer again to keep the sample clean
  await click('#deleteLayerBtn'); await waitFor(`document.querySelectorAll('.layer-item').length===9`, 'delete layer');
  // 4. Export via UI. Check progress and actual download link.
  await click('#exportMp4Btn');
  await waitFor(`!document.querySelector('#jobDownload').hidden`, 'MP4 export', 45000);
  report.export = await evaluate(`({title:document.querySelector('#jobTitle').textContent,stage:document.querySelector('#jobStage').textContent,href:document.querySelector('#jobDownload').getAttribute('href'),percent:document.querySelector('#jobPercent').textContent})`);
  await shot('ui_exported.png');
  // 5. No API key: AI button should gracefully open settings, never a dead click.
  await click('#analyzeBtn'); await sleep(300);
  report.fallback = await evaluate(`({settingsVisible:!document.querySelector('#settingsModal').hidden,toast:document.querySelector('#toast').textContent,model:document.querySelector('#modelInput').value,base:document.querySelector('#baseUrlInput').value})`);
  if (!report.fallback.settingsVisible) throw new Error('AI button without key did not open settings');
  await click('[data-close-modal]'); await sleep(200);
  // 6. Upload path through the real file input.
  const doc = await send('DOM.getDocument'); const node = await send('DOM.querySelector',{nodeId:doc.root.nodeId,selector:'#fileInput'});
  const testImage = process.env.STILLWIND_TEST_IMAGE || path.join(root,'examples','assets','silver-hair.jpg');
  await send('DOM.setFileInputFiles',{nodeId:node.nodeId,files:[testImage]});
  await waitFor(`document.querySelector('#fileName').textContent.includes('silver-hair') && document.querySelectorAll('.layer-item').length===0 && !document.querySelector('#artboard').hidden && document.querySelector('#stageBusy').hidden`, 'upload', 15000);
  report.upload = await evaluate(`({file:document.querySelector('#fileName').textContent,dims:document.querySelector('#imageDims').textContent,layers:document.querySelectorAll('.layer-item').length,exportDisabled:document.querySelector('#exportMp4Btn').disabled})`);
  await shot('ui_uploaded.png');
  // 7. Paint a brand-new elastic hair layer on the uploaded image, adjust its strength, and preview.
  await click('.add-layer[data-add="sway"]');
  await waitFor(`document.querySelectorAll('.layer-item').length===1 && !document.querySelector('#layerEditor').hidden`, 'manual sway layer');
  const rr = await evaluate(`(()=>{const r=document.querySelector('#artboard').getBoundingClientRect();return {x:r.left,y:r.top,w:r.width,h:r.height,editorTop:document.querySelector('#layerEditor').getBoundingClientRect().top,editorBottom:document.querySelector('#layerEditor').getBoundingClientRect().bottom}})()`);
  report.manualEditorGeometry = rr;
  if (rr.editorBottom - rr.editorTop < 100) throw new Error('Layer editor did not render');
  await evaluate(`document.querySelector('#layerEditor').scrollIntoView({block:'center'})`);
  const q = (u,v) => [Math.round(rr.x+rr.w*u),Math.round(rr.y+rr.h*v)];
  let [mx,my]=q(.14,.31); await mouse('mouseMoved',mx,my); await mouse('mousePressed',mx,my,1);
  for(let i=1;i<=20;i++){ const t=i/20; [mx,my]=q(.14+.07*t+.025*Math.sin(t*Math.PI),.31+.085*t); await mouse('mouseMoved',mx,my,1); await sleep(13); }
  await mouse('mouseReleased',mx,my,0); await sleep(220);
  report.manualSway = await evaluate(`document.querySelector('.layer-item .layer-meta').textContent`);
  if (!report.manualSway.includes('1 笔')) throw new Error('Manual sway stroke was not recorded');
  await evaluate(`(()=>{const el=document.querySelector('#strengthRange');el.value='48';el.dispatchEvent(new Event('input',{bubbles:true}));return document.querySelector('#strengthOut').textContent})()`).then(v=>report.manualStrength=v);
  if (report.manualStrength !== '48%') throw new Error('Strength slider did not update');
  report.manualButtonBefore = await evaluate(`document.querySelector('#playLabel').textContent`);
  await click('#playBtn'); await waitFor(`!document.querySelector('#stageBusy').hidden`,'manual preview busy',3000);
  await waitFor(`document.querySelector('#stageBusy').hidden && !document.querySelector('#previewVideo').hidden && document.querySelector('#previewVideo').readyState>=2`, 'manual preview', 30000);
  await sleep(600); report.manualPreview = await evaluate(`({playing:!document.querySelector('#previewVideo').paused,label:document.querySelector('#playLabel').textContent,status:document.querySelector('#previewStatus').textContent})`);
  if (!report.manualPreview.playing) throw new Error('Manual animation preview did not play');
  await shot('ui_manual_editor.png');
  report.ok = true;
  if (errors.length) throw new Error('Browser console errors: '+errors.join(' | '));
  console.log(JSON.stringify(report, null, 2));
} catch (error) {
  await shot('ui_failure.png').catch(()=>{});
  console.error('UI smoke failed:', error.message, 'console errors:', errors);
  process.exitCode = 1;
} finally { ws.close(); }
