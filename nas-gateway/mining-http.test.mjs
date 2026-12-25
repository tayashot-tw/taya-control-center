import test from 'node:test';import assert from 'node:assert/strict';import {generateKeyPairSync,sign,randomUUID} from 'node:crypto';import {createGateway} from './server.mjs';
test('mining routes require completed administrator MFA and same origin; signed client is isolated',async()=>{
 const {privateKey,publicKey}=generateKeyPairSync('rsa',{modulusLength:2048});const origin='https://monitor.example';
 const mock=async(url,options)=>Response.json(url.pathname==='/api/me'?{username:'admin',active:true,roles:[{name:'administrator'}]}:url.pathname==='/api/login'&&options.method==='POST'?{response:{tf_required:true,tf_method:'authenticator'}}:{response:{csrf_token:'csrf'}});
 const server=createGateway({PUBLIC_ORIGIN:origin,MINING_PUBLIC_KEY_JWK:JSON.stringify(publicKey.export({format:'jwk'}))},mock);await new Promise(r=>server.listen(0,'127.0.0.1',r));const base='http://127.0.0.1:'+server.address().port;
 const post=(path,data,Cookie='',Origin=origin)=>fetch(base+path,{method:'POST',headers:{Origin,Cookie,'Content-Type':'application/json'},body:JSON.stringify(data)});
 const poll=(data)=>{const path='/_taya/mining/agent/poll',at=Date.now(),nonce=randomUUID(),payload=Buffer.from(JSON.stringify(data)).toString('base64');return post(path,{at,nonce,payload,signature:sign('sha256',Buffer.from(`${path}\n${at}\n${nonce}\n${payload}`),privateKey).toString('base64')});};
 try{
  for(const path of ['/mining/status','/mining-ui.js','/mining-ui.css'])assert.equal((await fetch(base+'/_taya'+path)).status,401);
  assert.equal((await post('/_taya/mining/command',{action:'start'})).status,401);
  const login=await post('/_taya/auth/login',{username:'admin',password:'test-only'});const pending=login.headers.get('set-cookie').split(';')[0];assert.equal((await fetch(base+'/_taya/mining/status',{headers:{Cookie:pending}})).status,401);
  const verified=await post('/_taya/auth/mfa',{code:'123456'},pending);const Cookie=verified.headers.get('set-cookie').split(';')[0];
  const status={configured:true,onAC:true,temperature:60,running:false,powerSupported:false};assert.equal((await poll({status})).status,200);
  assert.equal((await fetch(base+'/_taya/mining/status',{headers:{Cookie}})).status,200);
  assert.equal((await post('/_taya/mining/command',{action:'start'},Cookie,'https://evil.example')).status,403);
  assert.equal((await post('/_taya/edgeai/control',{action:'unload'},Cookie)).status,404);
  assert.equal((await fetch(base+'/_taya/edgeai',{headers:{Cookie}})).status,404);
  assert.equal((await fetch(base+'/_taya/edgeai/status',{headers:{Cookie}})).status,404);
  assert.equal((await post('/_taya/mining/command',{action:'power',watts:65},Cookie)).status,409);
  const queued=await post('/_taya/mining/command',{action:'start'},Cookie);assert.equal(queued.status,202);const {id}=await queued.json();
  const response=await(await poll({status})).json();assert.equal(response.command.id,id);
  await poll({status:{...status,running:true},lastCommandId:id,lastResult:{ok:true}});
  const updated=await(await fetch(base+'/_taya/mining/status',{headers:{Cookie}})).json();assert.equal(updated.status.running,true);assert.equal(updated.lastResult.ok,true);
  for(const path of ['/mining-ui.js','/mining-ui.css','/overview'])assert.equal((await fetch(base+'/_taya'+path,{headers:{Cookie}})).status,200);
  const html=await(await fetch(base+'/_taya/overview',{headers:{Cookie}})).text();assert.match(html,/id="mining-panel"/);assert.match(html,/mining-ui.js/);assert.doesNotMatch(html,/\/_taya\/edgeai/);
  await post('/_taya/auth/logout',{},Cookie);assert.equal((await fetch(base+'/_taya/mining/status',{headers:{Cookie}})).status,401);
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
});
test('password-only admin session cannot access mining information or control',async()=>{
 const mock=async url=>Response.json(url.pathname==='/api/me'?{username:'admin',active:true,roles:[{name:'administrator'}]}:{response:{csrf_token:'csrf'}});
 const server=createGateway({PUBLIC_ORIGIN:'https://monitor.example'},mock);await new Promise(r=>server.listen(0,'127.0.0.1',r));const base='http://127.0.0.1:'+server.address().port;
 try{const login=await fetch(base+'/_taya/auth/login',{method:'POST',headers:{Origin:'https://monitor.example','Content-Type':'application/json'},body:JSON.stringify({username:'admin',password:'test-only'})});const Cookie=login.headers.get('set-cookie').split(';')[0];assert.equal((await fetch(base+'/_taya/mining/status',{headers:{Cookie}})).status,403);assert.equal((await fetch(base+'/_taya/mining/command',{method:'POST',headers:{Origin:'https://monitor.example',Cookie,'Content-Type':'application/json'},body:'{"action":"stop"}'})).status,403);}
 finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
});
