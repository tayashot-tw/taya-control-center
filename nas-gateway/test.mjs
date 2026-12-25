import test from 'node:test';
import assert from 'node:assert/strict';
import {isAdmin,sameOrigin,normalizeRouter,freshness} from './security.mjs';
test('拒絕普通使用者、停用帳號與缺少角色的回應',()=>{
 for(const u of [{active:true,roles:[{name:'user'}]},{active:false,roles:[{name:'administrator'}]},{username:'administrator'},null]) assert.equal(isAdmin(u),false);
 assert.equal(isAdmin({active:true,roles:[{name:'administrator'}]}),true);
});
test('拒絕跨站、缺少 Origin 或相似網域',()=>{
 for(const o of [undefined,'https://example.com.evil','http://example.com']) assert.equal(sameOrigin(o,'https://example.com'),false);
 assert.equal(sameOrigin('https://example.com','https://example.com'),true);
});
test('路由器輸入限制與過期判定',()=>{
 assert.deepEqual(normalizeRouter({uptime:42,load1:0.5,password:'discard'}),{uptime:42,load1:0.5});
 for(const v of [{uptime:-1},{uptime:4,load1:'oops'},{}]) assert.throws(()=>normalizeRouter(v));
 assert.equal(freshness(undefined),'not_connected');assert.equal(freshness(1,200000),'stale');assert.equal(freshness(100000,100001),'fresh');
});
