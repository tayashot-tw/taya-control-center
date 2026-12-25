// User-authorized backup probe. Pairing private key stays local and is never printed.
import {readFile} from 'node:fs/promises';
import {createHash,randomUUID} from 'node:crypto';
import {signEnvelope} from '../monitor-upgrade/gateway/signed-connector.mjs';
const base=(process.env.TAYA_GATEWAY_URL||'https://monitor.example.com').replace(/\/$/,'');
const identity='C:/Users/user/Documents/Codex/2026-10-14/nas-nas-5001/edgeai-deployment/gateway';
const key=await readFile(identity+'/connector-key.private.pem','utf8');
const health=await fetch(base+'/healthz',{signal:AbortSignal.timeout(10000)});
if(!health.ok)throw Error('Gateway health check failed: '+health.status);
const anonymous=await fetch(base+'/_taya/control/requests');
if(anonymous.status!==401)throw Error('Phone request endpoint not protected');
const page=await fetch(base+'/_taya/control',{redirect:'manual'});
if(page.status!==302||!page.headers.get('location')?.includes('next=%2F_taya%2Fcontrol'))throw Error('Phone portal route unavailable');
const path='/_taya/edgeai/connector/logs';
const bytes=Buffer.from(JSON.stringify({id:randomUUID().replaceAll('-',''),at:Date.now(),service:'control_center',state:'verified',code:'backup_probe'})+'\n');
const payload={name:'services-20261213-0000.jsonl',offset:0,bytes:bytes.toString('base64'),sha256:createHash('sha256').update(bytes).digest('hex')};
async function upload(data){const response=await fetch(base+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(signEnvelope(key,path,data)),signal:AbortSignal.timeout(10000)});return {status:response.status,data:await response.json()};}
const first=await upload(payload);if(first.status!==200||!first.data.ok)throw Error('Persistent NAS log write failed: '+first.status);
const duplicate=await upload(payload);if(!duplicate.data.ok||duplicate.data.offset!==first.data.offset)throw Error('NAS log retry was not idempotent');
console.log(JSON.stringify({gateway:'healthy',phone_portal:'deployed',anonymous_credentials:'blocked',nas_log_write:'confirmed',nas_log_duplicate:'idempotent',bytes:first.data.offset}));
