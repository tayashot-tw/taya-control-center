import test from 'node:test';import assert from 'node:assert/strict';import {generateKeyPairSync} from 'node:crypto';
import {createGateway} from './server.mjs';import {signEnvelope} from './signed-connector.mjs';
test('phone credentials require MFA, origin, signature and encrypted submission',async()=>{
 const {publicKey,privateKey}=generateKeyPairSync('ed25519'),origin='https://monitor.example';
 const mock=async url=>Response.json(url.pathname==='/api/me'?{username:'admin',active:true,roles:[{name:'administrator'}]}:{response:{csrf_token:'test',tf_required:true,tf_method:'authenticator'}});
 const server=createGateway({PUBLIC_ORIGIN:origin,EDGEAI_PUBLIC_KEY:publicKey.export({type:'spki',format:'pem'})},mock);await new Promise(r=>server.listen(0,'127.0.0.1',r));const base='http://127.0.0.1:'+server.address().port;
 let Cookie='';const post=(path,data,extra={})=>fetch(base+path,{method:'POST',headers:{Origin:origin,'Content-Type':'application/json',Cookie,...extra},body:JSON.stringify(data)});
 const signed=(name,data)=>{const path='/_taya/edgeai/connector/'+name;return post(path,signEnvelope(privateKey,path,data));};
 try{
  assert.equal((await fetch(base+'/_taya/control/requests')).status,401);
  assert.equal((await post('/_taya/edgeai/connector/verify-poll',{})).status,401);
  const login=await post('/_taya/auth/login',{username:'admin',password:'fake-test'});Cookie=login.headers.get('set-cookie').split(';')[0];
  assert.equal((await fetch(base+'/_taya/control/requests',{headers:{Cookie}})).status,401);
  const mfa=await post('/_taya/auth/mfa',{code:'123456'});assert.equal(mfa.status,200);Cookie=mfa.headers.get('set-cookie').split(';')[0];
  const request={id:'b'.repeat(32),kind:'bigone',expires:Date.now()+600000,public_key:{kty:'RSA',n:'A'.repeat(342),e:'AQAB'},target:{}};
  assert.equal((await signed('verify-request',request)).status,200);const listed=await(await fetch(base+'/_taya/control/requests',{headers:{Cookie}})).json();assert.equal(listed.requests[0].id,request.id);
  assert.equal((await post('/_taya/control/submit',{id:request.id,cipher:{password:'PLAINTEXT'}})).status,400);
  assert.equal((await post('/_taya/control/submit',{}, {Origin:'https://evil.example'})).status,403);
  assert.equal((await post('/_taya/control/submit',{id:request.id,cipher:{wrapped_key:'YQ==',iv:'Yg==',ciphertext:'Yw=='}})).status,200);
  assert.equal((await(await signed('verify-poll',{})).json()).items.length,1);
  assert.equal((await fetch(base+'/_taya/control',{headers:{Cookie}})).status,200);
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
});
