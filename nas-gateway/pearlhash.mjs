import {readFile} from 'node:fs/promises';
import {validPoolAddress} from './fly-bridge.mjs';
export const poolAccountUrl=address=>validPoolAddress(address)?`https://pearlhash.io/coins/pearl/miner?address=${address}`:null;
export async function configuredPoolAddress(){
  try{
    const config=JSON.parse(await readFile(new URL('./pearlhash-address.json',import.meta.url),'utf8'));
    return validPoolAddress(config.address)?config.address:null;
  }catch{return null;}
}
const finite = value => typeof value === 'number' && Number.isFinite(value);
const numeric = value => finite(value) ? value : null;
export function normalizePool(account, nock, now = Date.now()) {
  if (!account || !Array.isArray(account.connected_workers) || !Array.isArray(account.balance_transactions)) throw Error('Invalid pool response');
  const workers = account.connected_workers.slice(0,100).map((w,i) => {
    const gpus = Array.isArray(w.gpu_info) ? w.gpu_info : [];
    return {name: typeof w.worker_name === 'string' && w.worker_name ? w.worker_name.slice(0,100) : `Worker ${i+1}`, gpuCount:gpus.length, hashrate:gpus.reduce((sum,g)=>sum+(finite(g.hashrate)&&g.hashrate>=0?g.hashrate:0),0)};
  });
  const tx = account.balance_transactions.filter(t => t.coin_type === 'pearl' && finite(t.amount));
  const credited = hours => tx.filter(t=>t.amount>0 && finite(t.timestamp) && t.timestamp<=now && t.timestamp>=now-hours*3600000).reduce((sum,t)=>sum+t.amount,0);
  return {observedAt:new Date(now).toISOString(),workers,workerCount:workers.length,gpuCount:workers.reduce((s,w)=>s+w.gpuCount,0),hashrate:workers.reduce((s,w)=>s+w.hashrate,0),prlLedgerNet:tx.reduce((s,t)=>s+t.amount,0),prlPending:numeric(account.pending_rewards?.total_pending_prl),credited4h:credited(4),credited12h:credited(12),credited24h:credited(24),nockBalance:numeric(nock?.balance),nockPending:numeric(nock?.pending_rewards?.total_pending)};
}
export function createPoolStatus(fetcher=fetch){
 let active;
 return async address=>{
  const url=poolAccountUrl(address);
  if(!url)throw Error('No PearlHash address configured');
  if(active?.address!==address)active={address,next:0};
  const entry=active;
  if(Date.now()<entry.next){
   if(entry.cached)return entry.cached;
   throw Error('Pool unavailable');
  }
  if(!entry.pending)entry.pending=(async()=>{
   const read=async endpoint=>{
    const response=await fetcher(`https://pearlhash.io/api/v1/pearl/miner/${address}/${endpoint}`,{redirect:'error',signal:AbortSignal.timeout(10000),headers:{Accept:'application/json'}});
    if(!response.ok)throw Error('Pool unavailable');
    const text=await response.text();
    if(text.length>1000000)throw Error('Pool response too large');
    const data=JSON.parse(text);
    if(data.address!==address)throw Error('Wrong address');
    return data;
   };
   const [w,b,p,e]=await Promise.all(['workers','balance','payments?limit=10','earnings?days=7'].map(read));
   entry.cached={address,url,accountUrl:url,observedAt:new Date().toISOString(),hashrate:w.hashrate,workers_online:w.workers_online,workerCount:w.workers_online,workers:w.workers.slice(0,100),method:b.method,balance:b.balance,pending:b.pending,payments:p.payments.slice(0,10),paid:p.paid,earnings:e.days.slice(0,7),earnings_total:e.total};
   entry.next=Date.now()+30000;
   return entry.cached;
  })().catch(error=>{entry.next=Date.now()+10000;throw error;}).finally(()=>{entry.pending=null;});
  return entry.pending;
 };
}
