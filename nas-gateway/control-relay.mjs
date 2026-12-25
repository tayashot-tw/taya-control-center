// Outbound only; credentials stay encrypted. Reuses the existing paired identity.
import {readFile,writeFile,readdir,mkdir,rename,appendFile} from 'node:fs/promises';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import net from 'node:net';
import {signEnvelope} from './signed-connector.mjs';
import {compactStatus,poolAddressFromSettings} from './fly-bridge.mjs';
import {verifiedResumeOffset} from './log-recovery.mjs';
const home=process.env.TAYA_CONTROL_HOME,identity=process.env.TAYA_CONNECTOR_HOME;
if(!home||!identity)throw Error('Missing paired service locations');
const instance=net.createServer();
await new Promise((resolve,reject)=>{instance.once('error',error=>{if(error.code==='EADDRINUSE')process.exit(0);else reject(error);});instance.listen({host:'127.0.0.1',port:8767,exclusive:true},resolve);});
const key=await readFile(join(identity,'connector-key.private.pem'),'utf8');
const gateway=new URL(process.env.TAYA_GATEWAY_URL||'https://monitor.example.com');
const runs=join(home,'runs'),logs=join(runs,'service-logs');
await mkdir(runs,{recursive:true});
async function json(path,fallback={}){try{return JSON.parse(await readFile(path,'utf8'));}catch{return fallback;}}
async function save(path,data){const temp=path+'.relay.partial';await writeFile(temp,JSON.stringify(data));await rename(temp,path);}
async function post(name,payload){const path='/_taya/edgeai/connector/'+name;const r=await fetch(new URL(path,gateway),{method:'POST',redirect:'error',headers:{'Content-Type':'application/json'},body:JSON.stringify(signEnvelope(key,path,payload)),signal:AbortSignal.timeout(15000)});if(!r.ok)throw Error(r.status===404?'ENDPOINT_NOT_DEPLOYED':r.status===401?'PAIRING_REJECTED':'NETWORK');return r.json();}
let busy=false;
async function cycle(){if(busy)return;busy=true;let pending=0,logError='';try{
 const cursor=await json(join(runs,'log-backup-cursors.json'));
 for(const [folder,router]of [[logs,false],[join(logs,'router'),true]]){
  let names=[];try{names=(await readdir(folder)).filter(n=>router?/^be92u-.*\.json\.gz$/.test(n):/^services-.*\.jsonl$/.test(n)).sort();}catch{}
  for(const name of names){try{const bytes=await readFile(join(folder,name));let offset=cursor[name]||0;if(offset>=bytes.length)continue;pending++;
   let part=router?bytes:bytes.subarray(offset,Math.min(bytes.length,offset+120000));if(!router){const end=part.lastIndexOf(10);if(end<0)continue;part=part.subarray(0,end+1);}const result=await post('logs',{name,offset:router?0:offset,bytes:part.toString('base64'),sha256:createHash('sha256').update(part).digest('hex')});
   if(result.conflict){
    if(router)throw Error('LOG_OFFSET_CONFLICT');
    const resume=await verifiedResumeOffset({bytes,offset,remote:result.offset,verify:(start,part)=>post('logs',{name,offset:start,bytes:part.toString('base64'),sha256:createHash('sha256').update(part).digest('hex')})});
    await appendFile(join(runs,'log-backup-recovery.jsonl'),JSON.stringify({at:Date.now(),name,previous:offset,resume,verifiedPrefix:true})+'\n');
    cursor[name]=resume;await save(join(runs,'log-backup-cursors.json'),cursor);continue;
   }
   if(!result.ok||!Number.isSafeInteger(result.offset))throw Error('INVALID_ACK');cursor[name]=result.offset;if(result.offset>=bytes.length)pending--;await save(join(runs,'log-backup-cursors.json'),cursor);
  }catch(error){logError=error.message;}}
 }
 const requests=await json(join(runs,'mobile-requests.json'),[]);for(const request of requests.filter(r=>r.expires>Date.now()&&!r.consumed))await post('verify-request',request);
 const submissions=await post('verify-poll',{});await mkdir(join(runs,'mobile-inbox'),{recursive:true});const ack=[];for(const item of submissions.items||[]){if(!/^[a-f0-9]{32}$/.test(item.id))continue;await save(join(runs,'mobile-inbox',item.id+'.json'),item);ack.push(item.id);}if(ack.length)await post('verify-ack',{ids:ack});
 let miningAddress;
 try{
  const settings=await readFile(join(process.env.LOCALAPPDATA,'TAYA','MiningControl','settings.json'),'utf8');
  miningAddress=poolAddressFromSettings(JSON.parse(settings.replace(/^\uFEFF/,'')));
 }catch{}
 for(const mode of ['paper','live']){try{const r=await fetch('http://127.0.0.1:8765/api/status?mode='+mode,{signal:AbortSignal.timeout(3000)});if(r.ok){const data=await r.json();if(miningAddress!==undefined)data.mining_address=miningAddress;await post('dashboard',compactStatus(data));}}catch{}}
 await save(join(runs,'backup-status.json'),{phase:logError==='LOG_OFFSET_CONFLICT'?'log_offset_conflict':logError?'log_backup_error':'online',at:Date.now(),...(!logError?{last_success:Date.now()}:{}),pending,...(logError?{code:logError}:{})});
 }catch(e){const phase=['ENDPOINT_NOT_DEPLOYED','PAIRING_REJECTED','LOG_OFFSET_CONFLICT'].includes(e.message)?e.message.toLowerCase():'network_wait';await save(join(runs,'backup-status.json'),{phase,at:Date.now(),pending});}finally{busy=false;}}
setInterval(cycle,5000);cycle();
