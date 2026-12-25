import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';import {join} from 'node:path';import {createHash} from 'node:crypto';
import {createLogStore,createCredentialBroker} from './control-services.mjs';
const digest=bytes=>createHash('sha256').update(bytes).digest('hex');
test('NAS log uploads are path-safe, idempotent and serialized',async()=>{
 const folder=await mkdtemp(join(tmpdir(),'taya-control-'));try{
 const store=createLogStore(folder),bytes=Buffer.from(JSON.stringify({id:'a'.repeat(32),at:Date.now(),service:'neural',state:'network_wait',code:'status'})+'\n');
 const data={name:'services-20261213.jsonl',offset:0,bytes:bytes.toString('base64'),sha256:digest(bytes)};
 const results=await Promise.all([store.put(data),store.put(data)]);assert.ok(results.every(r=>r.ok));assert.deepEqual(await readFile(join(folder,'services',data.name)),bytes);
 await assert.rejects(store.put({...data,name:'../escape.jsonl'}));await assert.rejects(store.put({...data,sha256:'0'.repeat(64)}));
 const secret=Buffer.from(JSON.stringify({id:'a'.repeat(32),at:Date.now(),service:'neural',state:'running',code:'status',password:'NEVER-STORE'})+'\n');await assert.rejects(store.put({...data,bytes:secret.toString('base64'),sha256:digest(secret)}));
 }finally{await rm(folder,{recursive:true,force:true});}
});
test('phone broker accepts ciphertext only, expires requests, and acknowledges once',()=>{
 let now=1000;const broker=createCredentialBroker(()=>now),request={id:'a'.repeat(32),kind:'bigone',expires:10000,public_key:{kty:'RSA',n:'A'.repeat(342),e:'AQAB'},target:{}};
 broker.request(request);assert.throws(()=>broker.request({...request,password:'sentinel'}));
 assert.throws(()=>broker.submit(request.id,{password:'PLAINTEXT'}));broker.submit(request.id,{wrapped_key:'YQ==',iv:'Yg==',ciphertext:'Yw=='});assert.equal(broker.poll().length,1);assert.ok(!JSON.stringify(broker.list()).includes('ciphertext'));
 assert.throws(()=>broker.submit(request.id,{wrapped_key:'YQ==',iv:'Yg==',ciphertext:'Yw=='}));broker.ack([request.id]);assert.equal(broker.poll().length,0);
 broker.request(request);now=10001;assert.equal(broker.list().length,0);
});
