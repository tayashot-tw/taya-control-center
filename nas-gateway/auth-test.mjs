import test from 'node:test';
import assert from 'node:assert/strict';
import {createGateway} from './server.mjs';
test('原生 MFA 成功前禁止讀取；成功後檢查角色、Cookie 與登出撤銷',async()=>{
 let completed=false;
 const mock=async(url,options)=>{
  assert.equal(options.headers['Accept-Language'],'en');
  const data=options.body?JSON.parse(options.body):{};
  if(url.pathname==='/api/login'&&options.method==='GET')return Response.json({response:{csrf_token:'csrf'}},{headers:{'Set-Cookie':'ots=initial; HttpOnly'}});
  if(url.pathname==='/api/login'){
   assert.equal(options.headers.Cookie,'ots=initial');assert.equal(options.headers['X-XSRF-Token'],'csrf');
   return Response.json({response:{tf_required:true,tf_method:'authenticator'}},{headers:{'Set-Cookie':'ots=pending; HttpOnly'}});
  }
  if(url.pathname==='/api/tf-validate'){
   assert.equal(options.headers.Cookie,'ots=pending');
   if(data.code!=='123456')return Response.json({error:'bad code'},{status:401});
   completed=true;return Response.json({response:{}},{headers:{'Set-Cookie':'ots=complete; HttpOnly'}});
  }
  if(url.pathname==='/api/me')return completed?Response.json({username:'admin',active:true,roles:[{name:'administrator'}]}):Response.json({}, {status:401});
  throw Error('Unexpected upstream route');
 };
 const server=createGateway({PUBLIC_ORIGIN:'https://monitor.example'},mock);
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const base=`http://127.0.0.1:${server.address().port}`;
 const post=(path,data,cookie='')=>fetch(base+path,{method:'POST',headers:{Origin:'https://monitor.example','Content-Type':'application/json',Cookie:cookie},body:JSON.stringify(data)});
 try{
  const login=await post('/_taya/auth/login',{username:'admin',password:'test-only'});assert.equal(login.status,200);assert.equal((await login.json()).mfa,true);
  const pending=login.headers.get('set-cookie').split(';')[0];
  assert.equal((await fetch(base+'/_taya/me',{headers:{Cookie:pending}})).status,401);
  assert.equal((await post('/_taya/auth/mfa',{code:'000000'},pending)).status,401);
  const verified=await post('/_taya/auth/mfa',{code:'123456'},pending);assert.equal(verified.status,200);
  const setCookie=verified.headers.get('set-cookie');for(const f of ['HttpOnly','Secure','SameSite=Strict'])assert.ok(setCookie.includes(f));
  const active=setCookie.split(';')[0];assert.notEqual(active,pending);
  assert.equal((await fetch(base+'/_taya/me',{headers:{Cookie:active}})).status,200);
  assert.equal((await post('/_taya/auth/logout',{},active)).status,200);
  assert.equal((await fetch(base+'/_taya/me',{headers:{Cookie:active}})).status,401);
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
});
test('即使帳密成功，普通帳號仍不能建立監控工作階段',async()=>{
 const mock=async(url)=>Response.json(url.pathname==='/api/me'?{active:true,roles:[{name:'user'}]}:{response:{csrf_token:'csrf'}});
 const server=createGateway({PUBLIC_ORIGIN:'https://monitor.example'},mock);await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{const r=await fetch(`http://127.0.0.1:${server.address().port}/_taya/auth/login`,{method:'POST',headers:{Origin:'https://monitor.example','Content-Type':'application/json'},body:JSON.stringify({username:'user',password:'test-only'})});assert.equal(r.status,403);assert.equal(r.headers.get('set-cookie'),null);}
 finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
});
