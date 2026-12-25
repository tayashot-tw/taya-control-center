import {mkdir,readFile,writeFile,appendFile,stat} from 'node:fs/promises';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {gunzipSync} from 'node:zlib';
const hash=x=>createHash('sha256').update(x).digest('hex');
const service=/^(control_center|dashboard|neural|ssh|collector|edgeai|model|gpu|mining|nas_backup|network_bigone|network_nas|broadcast)$/;
export function createLogStore(root){
 let queue=Promise.resolve();
 async function put(data){
  if(!root)throw Error('Persistent log volume not configured');
  if(!data||typeof data.name!=='string'||typeof data.bytes!=='string'||!Number.isSafeInteger(data.offset)||data.offset<0)throw Error('Invalid log batch');
  const router=/^be92u-\d{8}T\d{6}Z-[a-f0-9]{12}\.json\.gz$/.test(data.name);
  if(!router&&!/^services-\d{8}(?:-\d{4})?\.jsonl$/.test(data.name))throw Error('Invalid log filename');
  const bytes=Buffer.from(data.bytes,'base64');if(bytes.length>(router?1048576:262144)||hash(bytes)!==data.sha256)throw Error('Invalid log hash or size');
  if(router){if(data.offset!==0)throw Error('Router offset must be zero');const payload=JSON.parse(gunzipSync(bytes,{maxOutputLength:2000000}));if(payload.schema!=='router-log-v1'||payload.device!=='BE92U'||!payload.logs)throw Error('Invalid router log');}
  else for(const line of bytes.toString('utf8').trimEnd().split('\n')){const row=JSON.parse(line);if(Object.keys(row).some(k=>!['id','at','service','state','code'].includes(k))||!/^[a-f0-9]{32}$/.test(row.id)||!Number.isSafeInteger(row.at)||!service.test(row.service)||!/^[a-z0-9_]{1,70}$/.test(row.state)||!/^[a-z0-9_]{1,70}$/.test(row.code))throw Error('Invalid service log record');}
  const folder=join(root,router?'router':'services');await mkdir(folder,{recursive:true});const path=join(folder,data.name);let size=0;try{size=(await stat(path)).size;}catch(e){if(e.code!=='ENOENT')throw e;}
  if(size===data.offset){await appendFile(path,bytes,{mode:0o600});return {ok:true,offset:size+bytes.length};}
  if(size>=data.offset+bytes.length){const existing=await readFile(path);if(hash(existing.subarray(data.offset,data.offset+bytes.length))===data.sha256)return {ok:true,offset:size};}
  if(router&&size===bytes.length&&hash(await readFile(path))===data.sha256)return {ok:true,offset:size};
  return {ok:false,offset:size,conflict:true};
 }
 return {put(data){const result=queue.then(()=>put(data));queue=result.catch(()=>{});return result;}};
}
export function createCredentialBroker(now=Date.now){
 const requests=new Map();
 function prune(){for(const [id,r]of requests)if(r.expires<now())requests.delete(id);}
 return {request(data){prune();if(!data||Object.keys(data).some(k=>!['id','kind','expires','public_key','target'].includes(k))||!/^[a-f0-9]{32}$/.test(data.id)||!['bigone','router_ssh','nas_ssh','hostkey','stop_policy'].includes(data.kind)||!Number.isSafeInteger(data.expires)||data.expires<now()||data.expires>now()+900000||data.public_key?.kty!=='RSA'||!/^[A-Za-z0-9_-]{300,800}$/.test(data.public_key.n)||data.public_key.e!=='AQAB')throw Error('Invalid verification request');if(requests.size>=8&&!requests.has(data.id))throw Error('Too many requests');const previous=requests.get(data.id);if(previous&&JSON.stringify(previous.public_key)!==JSON.stringify(data.public_key))throw Error('Cannot replace pending key');const target=Object.fromEntries(['host','port','username','fingerprint','policy'].filter(k=>data.target?.[k]!==undefined).map(k=>[k,data.target[k]]));requests.set(data.id,{id:data.id,kind:data.kind,expires:data.expires,public_key:{kty:'RSA',n:data.public_key.n,e:'AQAB'},target,cipher:previous?.cipher});return {ok:true};},
  list(){prune();return [...requests.values()].map(({cipher,...r})=>({...r,submitted:!!cipher}));},
  submit(id,cipher){prune();const r=requests.get(id);if(!r||r.cipher)throw Error('Request expired or already submitted');if(!cipher||Object.keys(cipher).some(k=>!['wrapped_key','iv','ciphertext'].includes(k))||Object.values(cipher).some(v=>typeof v!=='string'||!v||v.length>18000||!/^[A-Za-z0-9+/=]+$/.test(v)))throw Error('Encrypted payload required');r.cipher={...cipher};return {ok:true};},
  poll(){prune();return [...requests.values()].filter(r=>r.cipher).map(r=>({id:r.id,kind:r.kind,expires:r.expires,cipher:r.cipher}));},
  ack(ids){for(const id of ids||[])requests.delete(id);return {ok:true};}
 };
}
