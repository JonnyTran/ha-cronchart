import {spawn} from 'node:child_process'; import {writeFileSync,readdirSync} from 'node:fs'; import {homedir} from 'node:os';
const L=process.argv[2], page=process.argv[3]||'index.html', base=homedir()+'/.cache/ms-playwright/chromium_headless_shell-1234/';
const sub=readdirSync(base).find(d=>d.startsWith('chrome')), bin=base+sub+'/'+readdirSync(base+sub).find(f=>/^(chrome-)?headless[-_]shell$/.test(f));
const srv=spawn('python3',['-I','-m','http.server','18977','--bind','127.0.0.1','--directory',L],{stdio:'ignore'});
const br=spawn(bin,['--headless','--no-sandbox','--disable-gpu','--user-data-dir='+L+'/prof2','--remote-debugging-port=18978','about:blank'],{stdio:'ignore'});
const kill=()=>{br.kill();srv.kill()}; setTimeout(()=>{console.log('TIMEOUT');kill();process.exit(1)},45000).unref();
const z=ms=>new Promise(r=>setTimeout(r,ms)); let t;
for(let i=0;i<40&&!t;i++){await z(250);try{t=(await (await fetch('http://127.0.0.1:18978/json')).json()).find(x=>x.type==='page')}catch{}}
const ws=new WebSocket(t.webSocketDebuggerUrl); await new Promise(r=>ws.onopen=r); let n=0;const p={};
ws.onmessage=m=>{const d=JSON.parse(m.data);if(d.id)p[d.id]?.(d.result??d)}; const c=(method,params={})=>new Promise(r=>{p[++n]=r;ws.send(JSON.stringify({id:n,method,params}))});
await c('Emulation.setDeviceMetricsOverride',{width:920,height:4200,deviceScaleFactor:1,mobile:false});
await c('Page.navigate',{url:`http://127.0.0.1:18977/h/${page}`});
let o='';for(let i=0;i<60;i++){await z(500);o=(await c('Runtime.evaluate',{expression:"document.querySelector('#out')?.textContent"})).result?.value||'';if(o.startsWith('RESULT'))break}
console.log(o.replace(/^RESULT|END$/g,'')); writeFileSync(L+'/shot.png',Buffer.from((await c('Page.captureScreenshot')).data,'base64')); ws.close();kill();process.exit(0)
