import test from 'node:test';import assert from 'node:assert/strict';import {generateKeyPairSync,sign,randomUUID} from 'node:crypto';import {createMiningBridge} from './mining.mjs';
const {privateKey,publicKey}=generateKeyPairSync('rsa',{modulusLength:2048});
function envelope(data){const at=Date.now(),nonce=randomUUID(),payload=Buffer.from(JSON.stringify(data)).toString('base64');return {at,nonce,payload,signature:sign('sha256',Buffer.from(`/_taya/mining/agent/poll\n${at}\n${nonce}\n${payload}`),privateKey).toString('base64')};}
const sample={running:false,configured:true,onAC:true,temperature:60,powerLimit:null,powerSupported:false,wallet:'never-publish'};
test('RSA mining pairing rejects missing key, tampering, stale timestamps and replay',()=>{
 assert.throws(()=>createMiningBridge().poll(envelope({status:sample})));
 const b=createMiningBridge(publicKey.export({format:'jwk'})),e=envelope({status:sample});
 assert.throws(()=>b.poll({...e,payload:Buffer.from('{}').toString('base64')}));
 b.poll(e);assert.throws(()=>b.poll(e));assert.throws(()=>b.poll({...envelope({status:sample}),at:Date.now()-70000}));
 assert.equal(b.status().online,true);assert.equal(b.status().status.wallet,undefined);
});
test('commands are bounded, idempotent and only report success after acknowledgement',()=>{
 const b=createMiningBridge(publicKey.export({format:'jwk'}));assert.throws(()=>b.command({action:'start'}));b.poll(envelope({status:sample}));
 assert.throws(()=>b.command({action:'power',watts:65}));assert.throws(()=>b.command({action:'exec',file:'cmd.exe'}));
 const queued=b.command({action:'start'});assert.equal(queued.state,'queued');assert.throws(()=>b.command({action:'start'}));
 const first=b.poll(envelope({status:sample})).command;assert.equal(first.id,queued.id);assert.equal(b.poll(envelope({status:sample})).command.id,first.id);
 assert.equal(b.poll(envelope({status:{...sample,running:true},lastCommandId:first.id,lastResult:{ok:true}})).command,null);
 assert.equal(b.status().lastResult.ok,true);
});
test('signed schedule updates require a stopped, compatible client',()=>{
 const b=createMiningBridge(publicKey.export({format:'jwk'}));
 const schedule={enabled:true,hours:2.5,minutes:20};
 const request={action:'schedule',settings:schedule};
 b.poll(envelope({status:sample}));
 assert.throws(()=>b.command(request));
 b.poll(envelope({status:{...sample,schedule,resting:true,restSeconds:50}}));
 assert.equal(b.status().status.restSeconds,50);
 assert.throws(()=>b.command(request));
 b.poll(envelope({status:{...sample,schedule}}));
 assert.throws(()=>b.command({action:'schedule',settings:{...schedule,hours:2.55}}));
 const settings={...schedule,minutes:30};
 const {id}=b.command({action:'schedule',settings});
 assert.deepEqual(b.poll(envelope({status:{...sample,schedule}})).command,{id,action:'schedule',settings});
 b.poll(envelope({status:{...sample,schedule:settings},lastCommandId:id,lastResult:{ok:true}}));
 assert.deepEqual(b.status().status.schedule,settings);
 assert.equal(b.status().lastResult.ok,true);
});
