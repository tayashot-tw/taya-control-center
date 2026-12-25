import {createPublicKey,verify,randomUUID} from 'node:crypto';
export function createMiningBridge(publicJwk){
 let key=null,seen=0,status=null,pending=null,lastResult=null;
 const nonces=new Map();
 if(publicJwk)key=createPublicKey({key:typeof publicJwk==='string'?JSON.parse(publicJwk):publicJwk,format:'jwk'});
 if(key&&key.asymmetricKeyType!=='rsa')throw Error('Mining key must be RSA');
 const number=(v,min,max)=>typeof v==='number'&&Number.isFinite(v)&&v>=min&&v<=max?v:null;
 function schedule(s){
  if(typeof s?.enabled!=='boolean'||number(s.hours,0.1,168)===null||
    Math.abs(s.hours*10-Math.round(s.hours*10))>1e-8||
    !Number.isInteger(s.minutes)||number(s.minutes,1,1440)===null)return null;
  return {enabled:s.enabled,hours:s.hours,minutes:s.minutes};
 }
 function clean(s){return {running:s.running===true,pid:number(s.pid,1,2147483647),gpu:typeof s.gpu==='string'?s.gpu.slice(0,120):'',temperature:number(s.temperature,0,150),watts:number(s.watts,0,1000),powerLimit:number(s.powerLimit,0,1000),minPower:number(s.minPower,0,1000),maxPower:number(s.maxPower,0,1000),usage:number(s.usage,0,100),powerSupported:s.powerSupported===true&&number(s.powerLimit,0,1000)!==null,onAC:s.onAC===true,batteryPercent:number(s.batteryPercent,0,100),configured:s.configured===true};}
 return {
  poll(envelope){
   if(!key)throw Error('Mining client not paired');
   const {at,nonce,payload,signature}=envelope||{},now=Date.now();
   for(const [n,t]of nonces)if(now-t>60000)nonces.delete(n);
   if(!Number.isSafeInteger(at)||Math.abs(now-at)>60000||typeof nonce!=='string'||!/^[a-f0-9-]{36}$/i.test(nonce)||nonces.has(nonce)||nonces.size>=1000||typeof payload!=='string'||payload.length>12000||typeof signature!=='string'||signature.length>1024)throw Error('Invalid envelope');
   const path='/_taya/mining/agent/poll';
   if(!verify('sha256',Buffer.from(`${path}\n${at}\n${nonce}\n${payload}`),key,Buffer.from(signature,'base64')))throw Error('Invalid signature');
   nonces.set(nonce,now);const data=JSON.parse(Buffer.from(payload,'base64').toString('utf8'));
   if(!data.status||typeof data.status!=='object')throw Error('Missing status');
   status=clean(data.status);
   status.schedule=schedule(data.status.schedule);
   status.resting=!!status.schedule&&data.status.resting===true&&!status.running;
   status.restSeconds=status.resting?number(data.status.restSeconds,0,86400):null;
   seen=now;
   if(pending&&data.lastCommandId===pending.id){lastResult={id:pending.id,ok:data.lastResult?.ok===true,error:typeof data.lastResult?.error==='string'?data.lastResult.error.slice(0,240):null};pending=null;}
   if(pending&&now-pending.created>15000){lastResult={id:pending.id,ok:false,error:'Command expired; execution not confirmed'};pending=null;}
   if(!pending)return {command:null};
   const {id,action,watts,settings}=pending;
   return {command:{id,action,...(action==='power'?{watts}:{}),...(settings?{settings}:{})}};
  },
  status(){return {paired:!!key,online:seen>0&&Date.now()-seen<20000,seen:seen||null,status,lastResult,pending:pending?{id:pending.id,action:pending.action}:null};},
  command(data){
   if(!seen||Date.now()-seen>=20000)throw Error('Mining client offline');
   if(pending&&Date.now()-pending.created<=15000)throw Error('A command is pending');
   if(!['start','stop','power','schedule'].includes(data.action))throw Error('Unsupported command');
   const settings=data.action==='schedule'?schedule(data.settings):null;
   if(data.action==='schedule'&&(!settings||!status.schedule||status.running||status.resting))throw Error('Schedule adjustment unavailable');
   if(data.action==='start'&&(!status.configured||!status.onAC||status.temperature===null||status.temperature>=85))throw Error('Client is not ready');
   if(data.action==='power'&&(!status.powerSupported||!Number.isInteger(data.watts)||data.watts<65||data.watts>115||status.minPower===null||status.maxPower===null||data.watts<status.minPower||data.watts>status.maxPower))throw Error('Power adjustment unavailable');
   pending={id:randomUUID(),action:data.action,watts:data.watts,settings,created:Date.now()};return {id:pending.id,state:'queued'};
  }
 };
}
