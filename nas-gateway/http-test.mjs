import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
test('未登入與跨站請求不能取得監控資料；登入頁不含展示繞過',async()=>{
 const port=19873;
 const child=spawn(process.execPath,['server.mjs'],{cwd:new URL('.',import.meta.url),env:{...process.env,PORT:String(port),PUBLIC_ORIGIN:'https://example.com:18443'},stdio:'pipe'});
 try{
  let ready=false;
  for(let i=0;i<50;i++){try{await fetch(`http://127.0.0.1:${port}/healthz`);ready=true;break;}catch{await new Promise(r=>setTimeout(r,50));}}
  assert.ok(ready,'server started');
  for(const path of ['/api/collections/systems/records','/_taya/router','/_taya/ots-status']){
   const r=await fetch(`http://127.0.0.1:${port}${path}`,{headers:{'X-Taya-Identity':'monitor@example.com'}});assert.equal(r.status,401);
  }
  const cross=await fetch(`http://127.0.0.1:${port}/_taya/auth/login`,{method:'POST',headers:{Origin:'https://evil.example','Content-Type':'application/json'},body:'{}'});assert.equal(cross.status,403);
  const ingest=await fetch(`http://127.0.0.1:${port}/_taya/router-ingest`,{method:'POST',body:'{"uptime":1}'});assert.equal(ingest.status,401);
  const login=await fetch(`http://127.0.0.1:${port}/_taya/login`);assert.equal(login.status,200);assert.ok(!((await login.text()).includes('檢視介面展示')));
  const root=await fetch(`http://127.0.0.1:${port}/`,{redirect:'manual'});assert.equal(root.status,302);assert.equal(root.headers.get('location'),'/_taya/login');
 }finally{child.kill();await new Promise(r=>child.once('exit',r));}
});
