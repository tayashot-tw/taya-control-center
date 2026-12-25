import test from 'node:test';
import assert from 'node:assert/strict';
import {createGateway} from './server.mjs';

test('review uses one-time MFA grant; revocation and transient errors preserve correct session state',async()=>{
 let unavailable=false,revoked=false;
 const mock=async url=>{
  if(url.pathname==='/api/me'){
   if(unavailable)throw Error('network unavailable');
   return Response.json({username:'admin',active:true,roles:[{name:revoked?'user':'administrator'}]});
  }
  if(url.pathname==='/api/tf-validate')return Response.json({response:{}},{headers:{'Set-Cookie':'ots=verified; HttpOnly'}});
  return Response.json({response:{csrf_token:'csrf',tf_required:true}});
 };
 const server=createGateway({PUBLIC_ORIGIN:'https://monitor.example'},mock);
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const base=`http://127.0.0.1:${server.address().port}`;
 const post=(path,data,cookie='')=>fetch(base+path,{method:'POST',headers:{Origin:'https://monitor.example','Content-Type':'application/json',Cookie:cookie},body:JSON.stringify(data)});
 const get=(path,cookie)=>fetch(base+path,{headers:{Cookie:cookie},redirect:'manual'});
 const start=async cookie=>{
  const response=await get('/_taya/review/start',cookie);assert.equal(response.status,200);
  assert.equal(response.headers.get('referrer-policy'),'origin');
  const html=await response.text();assert.ok(!html.includes('ots=verified'));
  return /name="ticket" value="([\w-]+)"/.exec(html)[1];
 };
 try{
  assert.equal((await get('/_taya/review/start','')).status,401);
  const login=await post('/_taya/auth/login',{username:'admin',password:'test-only'});
  const pending=login.headers.get('set-cookie').split(';')[0];
  assert.equal((await get('/_taya/review/start',pending)).status,401);
  const mfa=await post('/_taya/auth/mfa',{code:'123456'},pending);
  const active=mfa.headers.get('set-cookie').split(';')[0];
  const expiredTicket=await start(active),realNow=Date.now;
  try{
   const now=realNow();Date.now=()=>now+61000;
   assert.equal((await post('/_taya/review/redeem',{ticket:expiredTicket})).status,401);
  }finally{Date.now=realNow;}
  const ticket=await start(active);
  const redeemed=await post('/_taya/review/redeem',{ticket});assert.equal(redeemed.status,200);
  const {grant}=await redeemed.json();
  assert.equal((await post('/_taya/review/redeem',{ticket})).status,401);
  unavailable=true;
  assert.equal((await post('/_taya/review/session',{grant})).status,502);
  unavailable=false;
  const review=await post('/_taya/review/session',{grant});assert.equal(review.status,200);
  assert.equal((await review.json()).cookies,'ots=verified');
  assert.equal((await get('/_taya/me',active)).status,200);
  try{
   const now=realNow();Date.now=()=>now+1200001;
   assert.equal((await post('/_taya/review/session',{grant})).status,401);
  }finally{Date.now=realNow;}
  await post('/_taya/auth/logout',{},active);
  assert.equal((await post('/_taya/review/session',{grant})).status,401);
 }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
});
