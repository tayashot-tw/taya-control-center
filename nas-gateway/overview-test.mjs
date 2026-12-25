import test from 'node:test';
import assert from 'node:assert/strict';
import {createGateway} from './server.mjs';
test('Unified overview requires admin; device response is whitelisted and new/legacy origins are explicit',async()=>{
 const mock=async(url,options)=>{
  if(url.pathname==='/api/collections/systems/records'){
   assert.equal(options.headers['X-Taya-Identity'],'monitor@example.com');
   return Response.json({items:[{id:'nas',name:'NAS',status:'up',updated:'now',password:'never-export',info:{cpu:12,mp:34,dp:56,u:3600,dt:50,secret:'never-export'}}]});
  }
  if(url.pathname==='/api/me')return Response.json({username:'admin',active:true,roles:[{name:'administrator'}]});
  return Response.json({response:{csrf_token:'test'}});
 };
 const s=createGateway({PUBLIC_ORIGIN:'https://monitor.example.com',ADDITIONAL_ORIGINS:'https://example.com:18443'},mock);
 await new Promise(r=>s.listen(0,'127.0.0.1',r));const base=`http://127.0.0.1:${s.address().port}`;
 try{
  assert.equal((await fetch(base+'/_taya/devices-status')).status,401);
  const login=await fetch(base+'/_taya/auth/login',{method:'POST',headers:{Origin:'https://monitor.example.com','Content-Type':'application/json'},body:JSON.stringify({username:'admin',password:'test-only'})});
  assert.equal(login.status,200);const cookie=login.headers.get('set-cookie').split(';')[0];
  const root=await fetch(base+'/',{headers:{Cookie:cookie},redirect:'manual'});assert.equal(root.headers.get('location'),'/_taya/overview');
  const devices=await fetch(base+'/_taya/devices-status',{headers:{Cookie:cookie}});assert.equal(devices.status,200);
  assert.deepEqual(await devices.json(),{devices:[{id:'nas',name:'NAS',status:'up',updated:'now',info:{cpu:12,memory:34,disk:56,uptime:3600,temperature:50}}]});
  const logout=origin=>fetch(base+'/_taya/auth/logout',{method:'POST',headers:{Origin:origin,Cookie:cookie}});
  assert.equal((await logout('https://monitor.example.com.evil.example')).status,403);
  assert.equal((await logout('https://example.com:18443')).status,200);
 }finally{s.closeAllConnections();await new Promise(r=>s.close(r));}
});
