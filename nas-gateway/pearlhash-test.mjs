import test from 'node:test';
import assert from 'node:assert/strict';
import {normalizePool,createPoolStatus} from './pearlhash.mjs';
import {poolAddressFromSettings,createFlyStore} from './fly-bridge.mjs';
test('pool normalization separates connected hashrate, credits, payouts and immature rewards',()=>{
 const now=Date.now(); const a={connected_workers:[{gpu_info:[{hashrate:80e12},{hashrate:-1}]}],balance_transactions:[{coin_type:'pearl',amount:2,timestamp:now-3600000},{coin_type:'pearl',amount:-1,timestamp:now},{coin_type:'pearl',amount:4,timestamp:now-25*3600000},{coin_type:'nock',amount:999,timestamp:now}],pending_rewards:{total_pending_prl:0.2}};
 const d=normalizePool(a,{balance:0.36,pending_rewards:{total_pending:0.1}},now);
 assert.equal(d.hashrate,80e12);assert.equal(d.credited24h,2);assert.equal(d.prlLedgerNet,5);assert.equal(d.nockBalance,0.36);assert.equal(d.prlPending,0.2);
 assert.equal(normalizePool(a,null,now).nockBalance,null);assert.throws(()=>normalizePool({}));
});
test('pool fetch uses io endpoints and shares cache',async()=>{
 let calls=0;const address='prl1'+'a'.repeat(40);
 const get=createPoolStatus(async url=>{calls++;assert.ok(url.startsWith('https://pearlhash.io/api/v1/pearl/miner/'));return Response.json({address,workers:[],workers_online:0,hashrate:{avg_5m:0},method:'pps',balance:'0',pending:'0',payments:[],paid:'0',days:[],total:'0'});});
 await Promise.all([get(address),get(address)]);await get(address);assert.equal(calls,4);
});
test('switching wallets never reuses the previous wallet miners or rewards',async()=>{
 const oldAddress='prl1'+'a'.repeat(40),newAddress='prl1'+'b'.repeat(40);
 const get=createPoolStatus(async url=>Response.json({address:new URL(url).pathname.split('/')[5],workers:[],workers_online:0,hashrate:{},method:'pps',balance:'0',pending:'0',payments:[],paid:'0',days:[],total:'0'}));
 const current=poolAddressFromSettings({Pool:'pearl-hk-1.pearlhash.io:9000',Wallet:newAddress});
 assert.equal(current,newAddress);
 assert.equal(poolAddressFromSettings({Pool:'other.example:9000',Wallet:newAddress}),null);
 assert.equal((await get(oldAddress)).address,oldAddress);
 assert.equal((await get(current)).address,newAddress);
 const snapshots=createFlyStore();
 snapshots.put({mode:'live',server_time:10,mining_address:current});
 snapshots.put({mode:'paper',server_time:9,mining_address:oldAddress});
 assert.equal(snapshots.poolAddress(),newAddress);
});
