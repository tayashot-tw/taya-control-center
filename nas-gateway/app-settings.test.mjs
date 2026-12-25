import test from 'node:test';
import assert from 'node:assert/strict';
import {createGateway} from './server.mjs';
test('keep signed in survives the default deadline; disabling, origin checks and logout still apply',async()=>{
 const original=Date.now;let now=original();Date.now=()=>now;
 const origin='https://monitor.example';
 const mock=async url=>Response.json(url.pathname==='/api/me'?{username:'admin',active:true,roles:[{name:'administrator'}]}:{response:{csrf_token:'csrf'}});
 const server=createGateway({PUBLIC_ORIGIN:origin},mock);await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const base='http://127.0.0.1:'+server.address().port;
 const post=(path,data,Cookie='',Origin=origin)=>fetch(base+path,{method:'POST',headers:{Origin,Cookie,'Content-Type':'application/json'},body:JSON.stringify(data)});
 try {
  assert.equal((await post('/_taya/session-preferences',{keepSignedIn:true})).status,401);
  const login=await post('/_taya/auth/login',{username:'admin',password:'test-only'});const Cookie=login.headers.get('set-cookie').split(';')[0];
  assert.equal((await post('/_taya/session-preferences',{keepSignedIn:true},Cookie,'https://evil.example')).status,403);
  assert.equal((await post('/_taya/session-preferences',{keepSignedIn:'true'},Cookie)).status,400);
  const saved=await post('/_taya/session-preferences',{keepSignedIn:true},Cookie);assert.equal(saved.status,200);assert.match(saved.headers.get('set-cookie'),/HttpOnly; Secure; SameSite=Strict; Max-Age=34560000/);
  now+=31*60*1000;
  const me=await fetch(base+'/_taya/me',{headers:{Cookie}});assert.equal(me.status,200);assert.equal((await me.json()).keepSignedIn,true);
  assert.equal((await post('/_taya/session-preferences',{keepSignedIn:false},Cookie)).status,200);
  now+=31*60*1000;assert.equal((await fetch(base+'/_taya/me',{headers:{Cookie}})).status,401);
  const again=await post('/_taya/auth/login',{username:'admin',password:'test-only'});const second=again.headers.get('set-cookie').split(';')[0];
  await post('/_taya/session-preferences',{keepSignedIn:true},second);await post('/_taya/auth/logout',{},second);
  assert.equal((await fetch(base+'/_taya/me',{headers:{Cookie:second}})).status,401);
 }finally{Date.now=original;server.closeAllConnections();await new Promise(r=>server.close(r));}
});
