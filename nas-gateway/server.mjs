import {createFlyStore} from './fly-bridge.mjs';
import {createLogStore,createCredentialBroker} from './control-services.mjs';
import {configuredPoolAddress,createPoolStatus,poolAccountUrl} from './pearlhash.mjs';
import {createUpsStatus} from './ups.mjs';
import {createColabStore} from './colab.mjs';
import { join } from 'node:path';
import http from 'node:http';
import { readFileSync } from 'node:fs';
import { verifier } from './signed-connector.mjs';
import { createMiningBridge } from './mining.mjs';
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { pathToFileURL } from 'node:url';
import { isAdmin, sameOrigin, normalizeRouter, freshness } from './security.mjs';

export function createGateway(config = {}, upstreamFetch = fetch) {
const env = {...process.env,...config};
const ots = new URL(env.OTS_URL || 'https://tak.example.com');
if (ots.protocol !== 'https:' || ots.username || ots.password) throw Error('OTS_URL must use HTTPS');
const hub = new URL(env.HUB_URL || 'http://beszel:8090');
const origin = env.PUBLIC_ORIGIN || 'https://monitor.example.com';
  const reviewOrigin = (env.REVIEW_ORIGIN || 'https://review.example.com').replace(/\/$/,'');
if (new URL(origin).protocol !== 'https:') throw Error('PUBLIC_ORIGIN must use HTTPS');
const origins = [origin, ...(env.ADDITIONAL_ORIGINS || '').split(',').filter(Boolean)];
for (const value of origins) if (new URL(value).protocol !== 'https:') throw Error('Origins must use HTTPS');
const allowedOrigin = value => origins.some(candidate => sameOrigin(value,candidate));
const identity = env.MONITOR_EMAIL || 'monitor@example.com';
const sessions = new Map(), attempts = new Map();
const reviewTickets = new Map(), reviewGrants = new Map();
let miningKey=env.MINING_PUBLIC_KEY_JWK;
if(!miningKey)try{miningKey=readFileSync(new URL('./mining-key.public.json',import.meta.url),'utf8');}catch(e){if(e.code!=='ENOENT')throw e;}
const mining = createMiningBridge(miningKey);
const poolStatus=createPoolStatus();
const flyStore=createFlyStore();
async function currentPoolAddress(){
 const reported=flyStore.poolAddress();
 return reported===undefined?await configuredPoolAddress():reported;
}
const controlLogs=createLogStore(env.CONTROL_LOG_DIR);
const credentialBroker=createCredentialBroker();
const upsStatus=createUpsStatus(env.UPS_HOST || '192.0.2.20');
const colabStore=createColabStore(env.COLAB_CONFIG_PATH || (env.CONTROL_LOG_DIR ? join(env.CONTROL_LOG_DIR, 'colab-settings.json') : ''));
let checkSignature = null;
try { checkSignature = verifier(env.EDGEAI_PUBLIC_KEY || readFileSync(new URL('./connector-key.public.pem',import.meta.url),'utf8')); } catch(e) { if(e.code !== 'ENOENT') throw e; }
let router = null;
const ttl = 30 * 60 * 1000;
const id = () => randomBytes(32).toString('base64url');
const cookies = req => Object.fromEntries((req.headers.cookie || '').split(';').map(x => x.trim().split('=')));
const sid = req => cookies(req).taya_session;
function send(res, code, value) { res.writeHead(code, {'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'}); res.end(JSON.stringify(value)); }
function cookie(res, value, max = 1800) { res.setHeader('Set-Cookie', `taya_session=${value}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=${max}`); }
async function body(req, limit = 8192) {
  let n = 0, chunks = [];
  for await (const chunk of req) { n += chunk.length; if (n > limit) throw Error('Request too large'); chunks.push(chunk); }
  return JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}');
}
async function otsCall(session, path, data) {
  const headers = {'Accept':'application/json','Accept-Language':'en','Content-Type':'application/json','Referer':ots.origin};
  if (session.cookies) headers.Cookie = session.cookies;
  if (session.csrf) headers['X-XSRF-Token'] = session.csrf;
  const response = await upstreamFetch(new URL(path, ots), {method:data ? 'POST':'GET', headers, body:data ? JSON.stringify(data):undefined, redirect:'error', signal:AbortSignal.timeout(8000)});
  const incoming = response.headers.getSetCookie();
  if (incoming.length) {
    const jar = new Map((session.cookies || '').split('; ').filter(Boolean).map(c => [c.split('=')[0],c]));
    for (const c of incoming) { const value = c.split(';')[0]; jar.set(value.split('=')[0],value); }
    session.cookies = [...jar.values()].join('; ');
  }
  const result = await response.json();
  if (result?.response?.csrf_token) session.csrf = result.response.csrf_token;
  return {ok:response.ok, status:response.status, result};
}
async function validate(session) {
  const {ok,status,result} = await otsCall(session, '/api/me');
  if(!ok && status!==401 && status!==403)throw Error('Authorization service unavailable');
  if (!ok || !isAdmin(result)) throw Object.assign(Error('Administrator required'),{authInvalid:true});
      session.username = result.username;
  session.checked = Date.now();
}
async function authenticated(req) {
  const key = sid(req), session = sessions.get(key);
  if (!session || session.expires <= Date.now()) { sessions.delete(key); return null; }
  if (session.pending) return null;
  try { if (Date.now() - session.checked > 30000) await validate(session); return session; }
  catch (error) { if(!error.authInvalid)throw error; sessions.delete(key); return null; }
}
function limited(req) {
  const key = req.socket.remoteAddress, now = Date.now();
  let entry = attempts.get(key);
  if (!entry || now > entry.until) { entry = {count:0,until:now + 600000}; attempts.set(key,entry); }
  return ++entry.count > 20;
}
function proxy(req,res) {
  const headers = {...req.headers, host:hub.host};
  for (const key of ['x-taya-identity','authorization','cookie','x-forwarded-for','x-forwarded-host','x-forwarded-proto']) delete headers[key];
  headers['x-taya-identity'] = identity;
  headers['accept-encoding'] = 'identity';
  const upstream = http.request(new URL(req.url,hub), {method:req.method,headers}, response => {
    const safe = {...response.headers}; delete safe['set-cookie'];
    if (req.method === 'GET' && String(safe['content-type'] || '').includes('text/html')) {
      let size=0;const chunks=[];
      response.on('data',chunk=>{size+=chunk.length;if(size>2*1024*1024){upstream.destroy();return;}chunks.push(chunk);});
      response.on('error',()=>{if(!res.headersSent)send(res,502,{error:'Upstream unavailable'});else res.destroy();});
      response.on('end',async()=>{
        if(res.writableEnded)return;
        if(safe['content-encoding'] && safe['content-encoding']!=='identity')return send(res,502,{error:'Unsupported HTML encoding'});
        for(const key of ['content-length','content-encoding','etag','last-modified','content-md5'])delete safe[key];
        safe['cache-control']='no-store';
        const html=Buffer.concat(chunks).toString('utf8');const tag='<script src="/_taya/session.js" defer></script>';
        res.writeHead(response.statusCode,safe);res.end(html.includes('</head>')?html.replace('</head>',tag+'</head>'):tag+html);
      });return;
    }
    res.writeHead(response.statusCode,safe); response.pipe(res);
  });
  upstream.setTimeout(30000,()=>upstream.destroy());
  upstream.on('error',()=> { if (!res.headersSent) send(res,502,{error:'監控主機暫時無法連線'}); else res.destroy(); });
  req.pipe(upstream);
}
const server = http.createServer(async(req,res)=> {
  res.setHeader('X-Content-Type-Options','nosniff');
  res.setHeader('Referrer-Policy','no-referrer');
  res.setHeader('X-Frame-Options','DENY');
  try {
    if (!req.url?.startsWith('/') || req.url.startsWith('//') || req.url.includes('\\')) return send(res,400,{error:'Invalid request path'});
    const path = new URL(req.url,'http://local').pathname;
    if (req.method === 'GET' && path === '/healthz') return send(res,200,{status:'ok'});
    // Server-to-server only: credentials never enter the WebView or a URL.
    if(req.method==='POST' && ['/_taya/review/redeem','/_taya/review/session'].includes(path)){
      const data=await body(req);
      let key;
      if(path.endsWith('/redeem')){
        const ticket=reviewTickets.get(data.ticket);reviewTickets.delete(data.ticket);
        if(!ticket||ticket.expires<=Date.now())return send(res,401,{error:'Review ticket expired'});
        key=ticket.key;
      }else{
        const grant=reviewGrants.get(data.grant);
        if(!grant||grant.expires<=Date.now())return send(res,401,{error:'Review grant expired'});
        key=grant.key;
      }
      const linked=sessions.get(key);
      if(!linked||linked.pending||!linked.mfaVerified||linked.expires<=Date.now())return send(res,401,{error:'Monitor session expired'});
      try{await validate(linked);}catch(error){if(!error.authInvalid)throw error;sessions.delete(key);return send(res,401,{error:'Administrator authorization revoked'});}
      if(path.endsWith('/redeem')){
        const grant=id();reviewGrants.set(grant,{key,expires:Math.min(linked.expires,Date.now()+1200000)});
        return send(res,200,{grant,username:linked.username});
      }
      return send(res,200,{username:linked.username,cookies:linked.cookies,csrf:linked.csrf});
    }
    if (req.method === 'GET' && path === '/_taya/login') {
      res.writeHead(200,{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'"});
      return res.end(await readFile(new URL('./login.html',import.meta.url)));
    }
    if (req.method === 'GET' && ['/_taya/login.js','/_taya/style.css'].includes(path)) {
      res.setHeader('Content-Type',path.endsWith('.js')?'text/javascript; charset=utf-8':'text/css; charset=utf-8');
      return res.end(await readFile(new URL(path.endsWith('.js')?'./login.js':'./style.css',import.meta.url)));
    }
    if (['/_taya/auth/login','/_taya/auth/mfa','/_taya/auth/logout'].includes(path) && req.method === 'POST') {
      if (!allowedOrigin(req.headers.origin)) return send(res,403,{error:'來源驗證失敗'});
      if (path.endsWith('/logout')) { sessions.delete(sid(req)); cookie(res,'',0); return send(res,200,{ok:true}); }
      if (limited(req)) return send(res,429,{error:'嘗試過於頻繁，請稍後再試'});
      const data = await body(req);
      let session;
      if (path.endsWith('/login')) {
        if (typeof data.username !== 'string' || typeof data.password !== 'string' || !data.username || !data.password || data.username.length > 128 || data.password.length > 1024) return send(res,400,{error:'請輸入帳號與密碼'});
        sessions.delete(sid(req));
        session = {expires:Date.now()+ttl,pending:true,cookies:'',csrf:''};
        const initial = await otsCall(session,'/api/login');
        if (!initial.ok) return send(res,502,{error:'驗證服務暫時無法使用'});
        const login = await otsCall(session,'/api/login',{username:data.username,password:data.password,submit:'Login',csrf_token:session.csrf});
        if (!login.ok) return send(res,401,{error:'登入失敗，請確認帳密'});
        if (login.result?.response?.tf_required) {
          session.expires = Date.now()+300000;
          const key = id(); sessions.set(key,session); cookie(res,key,300);
          return send(res,200,{mfa:true,method:login.result.response.tf_method});
        }
      } else {
        session = sessions.get(sid(req));
        if (!session?.pending || session.expires <= Date.now()) return send(res,401,{error:'驗證已過期，請重新登入'});
        if (typeof data.code !== 'string' || !/^\d{6}$/.test(data.code)) return send(res,400,{error:'請輸入六位驗證碼'});
        const mfa = await otsCall(session,'/api/tf-validate',{code:data.code});
        if (!mfa.ok) return send(res,401,{error:'第二因素驗證失敗'});
        session.mfaVerified = true;
        sessions.delete(sid(req));
      }
      try { await validate(session); } catch { return send(res,403,{error:'需有效的 OpenTAKServer 管理員帳號'}); }
      session.pending = false; session.expires = Date.now()+ttl;
      const key = id(); sessions.set(key,session); cookie(res,key);
      return send(res,200,{ok:true});
    }
    if (req.method === 'POST' && path === '/_taya/router-ingest') {
      const expected = env.ROUTER_TOKEN || '', supplied = (req.headers.authorization || '').replace(/^Bearer /,'');
      if (expected.length < 32 || supplied.length !== expected.length || !timingSafeEqual(Buffer.from(expected),Buffer.from(supplied))) return send(res,401,{error:'Unauthorized'});
      router = {metrics:normalizeRouter(await body(req)),receivedAt:Date.now()};
      return send(res,200,{ok:true});
    }
    if (req.method === 'POST' && path.startsWith('/_taya/edgeai/connector/')) {
      const envelope = await body(req,path.endsWith('/logs')?1500000:65536);
      const data = checkSignature ? checkSignature(path,envelope) : null;
      if (!data) return send(res,401,{error:'Unauthorized'});
      if(path.endsWith('/logs')){try{return send(res,200,await controlLogs.put(data));}catch{return send(res,400,{error:'Invalid log batch or persistent log volume unavailable'});}}
      if(path.endsWith('/verify-request')){try{return send(res,200,credentialBroker.request(data));}catch{return send(res,400,{error:'Invalid verification request'});}}
      if(path.endsWith('/verify-poll'))return send(res,200,{items:credentialBroker.poll()});
      if(path.endsWith('/verify-ack'))return send(res,200,credentialBroker.ack(data.ids));
      if (path.endsWith('/dashboard')) {try{flyStore.put(data);return send(res,200,{ok:true});}catch{return send(res,400,{error:'Invalid dashboard snapshot'});}}
      return send(res,404,{error:'Unknown connector route'});
    }
    if (req.method === 'POST' && path === '/_taya/mining/agent/poll') {
      try { return send(res,200,mining.poll(await body(req,20000))); }
      catch { return send(res,401,{error:'Mining client signature invalid or not paired'}); }
    }
    const session = await authenticated(req);
    if (!session) {
      if (req.method === 'GET' && ['/_taya/overview','/_taya/fly','/_taya/control'].includes(path)) { res.writeHead(302,{Location:'/_taya/login?next='+encodeURIComponent(path),'Cache-Control':'no-store'}); return res.end(); }
      if (path.startsWith('/api/') || path.startsWith('/_taya/')) return send(res,401,{error:'請先登入'});
      res.writeHead(302,{Location:'/_taya/login','Cache-Control':'no-store'}); return res.end();
    }
    if (!['GET','HEAD'].includes(req.method) && !allowedOrigin(req.headers.origin)) return send(res,403,{error:'來源驗證失敗'});
    if(req.method==='GET'&&path==='/_taya/review/capabilities'){
      if(!session.mfaVerified)return send(res,403,{error:'審核須完成二階段驗證'});
      try{
        const response=await upstreamFetch(`${reviewOrigin}/admin/monitor-sso/status`,{redirect:'error',signal:AbortSignal.timeout(8000)});
        const status=await response.json();
        return send(res,200,{ready:response.ok&&status.monitor_sso===1});
      }catch{return send(res,200,{ready:false});}
    }
    if(req.method==='GET'&&path==='/_taya/review/start'){
      if(!session.mfaVerified)return send(res,403,{error:'審核須完成監控 App 的二階段驗證'});
      for(const [key,value] of reviewTickets)if(value.expires<=Date.now())reviewTickets.delete(key);
      const ticket=id(),nonce=id();reviewTickets.set(ticket,{key:sid(req),expires:Date.now()+60000});
      res.writeHead(200,{'Content-Type':'text/html; charset=utf-8','Cache-Control':'no-store','Referrer-Policy':'origin','Content-Security-Policy':`default-src 'none'; script-src 'nonce-${nonce}'; form-action ${reviewOrigin}; frame-ancestors 'none'`});
      return res.end(`<!doctype html><meta charset="utf-8"><title>開啟 ATAK 審核</title><form method="post" action="${reviewOrigin}/admin/monitor-sso"><input type="hidden" name="ticket" value="${ticket}"><button>繼續審核</button></form><script nonce="${nonce}">document.forms[0].submit()</script>`);
    }
    if(path==='/_taya/control'||path.startsWith('/_taya/control/')){
      if(!session.mfaVerified)return send(res,403,{error:'請重新登入並完成二階段驗證'});
      if(req.method==='GET'&&path==='/_taya/control/requests')return send(res,200,{requests:credentialBroker.list()});
      if(req.method==='POST'&&path==='/_taya/control/submit'){try{const d=await body(req,60000);return send(res,200,credentialBroker.submit(d.id,d.cipher));}catch{return send(res,400,{error:'驗證待辦過期、已提交或加密資料無效'});}}
      const files={'/_taya/control':'control.html','/_taya/control/app.js':'control.js','/_taya/control/style.css':'control.css'};
      if(req.method!=='GET'||!files[path])return send(res,404,{error:'Unknown control route'});
      res.setHeader('Content-Type',files[path].endsWith('.js')?'text/javascript; charset=utf-8':files[path].endsWith('.css')?'text/css; charset=utf-8':'text/html; charset=utf-8');res.setHeader('Cache-Control','no-store');
      res.setHeader('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'");return res.end(await readFile(new URL('./'+files[path],import.meta.url)));
    }
    if(path==='/_taya/fly'||path.startsWith('/_taya/fly/')){
      if(!session.mfaVerified)return send(res,403,{error:'請重新登入並完成二階段驗證'});
      if(req.method!=='GET')return send(res,405,{error:'Read only'});
      if(path==='/_taya/fly/status'){
        const mode=new URL(req.url,'http://localhost').searchParams.get('mode')==='live'?'live':'paper';
        const data=flyStore.get(mode)||{api_version:2,server_time:Date.now()/1000,mode,state:null,runtime:{phase:'stopped',detail:'等待筆電 dashboard 轉送；請由你啟動 Start-Monitor-Relay.cmd',time:Date.now()/1000},relay_stale:true,stop_requested:false,market:{time:0,ticker:null,candles:[],daily:[],m15:[],h1:[],error:'等待筆電行情同步'},events:[],exits:[],brain:{prepared:false}};
        const address=await currentPoolAddress(),url=poolAccountUrl(address);
        try{const pool=await poolStatus(address);data.mining={time:Date.parse(pool.observedAt)/1000,data:pool,url,stale:false,error:null};}catch{data.mining={time:0,data:null,url,stale:true,error:url?'礦池資料暫時無法讀取':'等待同步 PearlHash 收款地址'};}
        return send(res,200,data);
      }
      const files={'/_taya/fly':'fly.html','/_taya/fly/app.js':'fly.js','/_taya/fly/style.css':'fly.css','/_taya/fly/neural-activity.js':'neural-activity.js'};
      const file=files[path];if(!file)return send(res,404,{error:'Unknown dashboard route'});
      res.setHeader('Content-Type',file.endsWith('.js')?'text/javascript; charset=utf-8':file.endsWith('.css')?'text/css; charset=utf-8':'text/html; charset=utf-8');res.setHeader('Cache-Control','no-store');
      res.setHeader('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'");
      return res.end(await readFile(new URL('./'+file,import.meta.url)));
    }
    if (path.startsWith('/_taya/colab/')) {
      if (!session.mfaVerified) return send(res,403,{error:'管理 Colab／雲端研究設定須先完成 OpenTAKServer 二階段驗證，請重新登入'});
      if (req.method === 'GET' && path === '/_taya/colab/config') {
        try { return send(res,200,await colabStore.get()); }
        catch { return send(res,500,{error:'無法讀取 Colab 雲端研究設定'}); }
      }
      if (req.method === 'POST' && path === '/_taya/colab/config') {
        try {
          const d = await body(req, 16384);
          return send(res,200,await colabStore.save(d, session.username));
        } catch (e) {
          return send(res,400,{error:e.message || '無法儲存 Colab 雲端研究設定'});
        }
      }
      return send(res,404,{error:'Unknown colab route'});
    }
    if (path.startsWith('/_taya/mining/')) {
      if (!session.mfaVerified) return send(res,403,{error:'挖礦監控與操作須先完成 OpenTAKServer 二階段驗證，請重新登入'});
      if(req.method==='GET'&&path==='/_taya/mining/pool'){
        const address=await currentPoolAddress(),url=poolAccountUrl(address);
        try{return send(res,200,await poolStatus(address));}
        catch{return send(res,200,{url,unavailable:true,error:url?'PearlHash 暫時無法讀取，請至礦池原頁確認':'等待同步 PearlHash 收款地址'});}
      }
      if(req.method==='GET'&&path==='/_taya/mining/status')return send(res,200,mining.status());
      if(req.method==='POST'&&path==='/_taya/mining/command'){
        try{return send(res,202,mining.command(await body(req)));}catch{return send(res,409,{error:'筆電未就緒、已有待確認指令，或目前無法套用此設定'});}
      }
      return send(res,404,{error:'Unknown mining route'});
    }
    if(req.method==='GET'&&['/_taya/mining-ui.js','/_taya/mining-ui.css'].includes(path)){
      res.setHeader('Content-Type',path.endsWith('.js')?'text/javascript; charset=utf-8':'text/css; charset=utf-8');res.setHeader('Cache-Control','no-store');
      return res.end(await readFile(new URL(path.endsWith('.js')?'./mining-ui.js':'./mining-ui.css',import.meta.url)));
    }
    if (req.method === 'GET' && path === '/_taya/portal.apk') {
      res.setHeader('Content-Type','application/vnd.android.package-archive');
      res.setHeader('Content-Disposition','attachment; filename="TAYA-Monitor-v6.apk"');
      res.setHeader('Cache-Control','no-store');
      return res.end(await readFile(new URL('./portal.apk',import.meta.url)));
    }
    if (path === '/_taya/edgeai' || path.startsWith('/_taya/edgeai/')) {
      return send(res,404,{error:'EdgeAI 已停用並移除'});
    }
    if (req.method === 'GET' && path === '/_taya/session.js') {
      res.setHeader('Content-Type','text/javascript; charset=utf-8');res.setHeader('Cache-Control','no-store');
      return res.end(await readFile(new URL('./session.js',import.meta.url)));
    }
    if (req.method === 'GET' && path === '/_taya/ups-status') {
      try { return send(res,200,await upsStatus()); } catch { return send(res,503,{error:'UPS 暫時無法讀取，電費估算不可用'}); }
    }
    if (req.method === 'GET' && path === '/_taya/router') return send(res,200,{state:freshness(router?.receivedAt),...router});
    if (req.method === 'POST' && path === '/_taya/session-preferences') {
      const data = await body(req);
      if (typeof data.keepSignedIn !== 'boolean') return send(res,400,{error:'Invalid keepSignedIn'});
      session.keepSignedIn = data.keepSignedIn;
      session.expires = data.keepSignedIn ? Number.MAX_SAFE_INTEGER : Date.now()+ttl;
      cookie(res,sid(req),data.keepSignedIn ? 34560000 : 1800);
      return send(res,200,{keepSignedIn:session.keepSignedIn});
    }
    if (req.method === 'GET' && path === '/_taya/me') return send(res,200,{username:session.username,keepSignedIn:!!session.keepSignedIn});
    if (req.method === 'GET' && ['/_taya/overview','/_taya/overview.js'].includes(path)) {
      res.setHeader('Content-Type',path.endsWith('.js')?'text/javascript; charset=utf-8':'text/html; charset=utf-8');
      res.setHeader('Cache-Control','no-store');
      const page=await readFile(new URL(path.endsWith('.js')?'./overview.js':'./overview.html',import.meta.url));return res.end(path.endsWith('.js')?page:page.toString().replace('</main>','<p><a href="/_taya/fly">神經交易／挖礦 Dashboard →</a></p></main>'));
    }
    if (req.method === 'GET' && path === '/_taya/ots-status') {
      const status = await otsCall(session,'/api/status');
      if (!status.ok) return send(res,502,{error:'無法取得 OpenTAKServer 狀態'});
      const d = status.result;
      return send(res,200,{observedAt:new Date().toISOString(),version:d.ots_version,uptime:d.ots_uptime,cpu:d.cpu_percent,memory:d.memory});
    }
    if (req.method === 'GET' && path === '/' && new URL(req.url,'http://local').searchParams.get('view') !== 'devices') {
      res.writeHead(302,{Location:'/_taya/overview','Cache-Control':'no-store'}); return res.end();
    }
    if (req.method === 'GET' && path === '/_taya/devices-status') {
      const response = await upstreamFetch(new URL('/api/collections/systems/records?perPage=50&fields=id,name,status,info,updated',hub),{headers:{'X-Taya-Identity':identity},signal:AbortSignal.timeout(8000)});
      if (!response.ok) return send(res,502,{error:'無法取得設備資料'});
      const data = await response.json();
      return send(res,200,{devices:(data.items || []).map(d=>({id:d.id,name:d.name,status:d.status,updated:d.updated,info:{cpu:d.info?.cpu,memory:d.info?.mp,disk:d.info?.dp,uptime:d.info?.u,temperature:d.info?.dt}}))});
    }
    proxy(req,res);
  } catch { if (!res.headersSent) send(res,502,{error:'請求失敗，請重新確認連線或登入狀態'}); else res.destroy(); }
});
// Outgoing agents use a separate loopback-bound Beszel endpoint in phase one.
// Browser websocket requests are rejected until the signed agent tunnel is configured.
server.on('upgrade',(_req,socket)=>socket.destroy());
const cleanup = setInterval(()=> { const now=Date.now(); for(const map of [sessions,attempts,reviewTickets,reviewGrants])for(const [k,v] of map)if((v.expires??v.until)<=now)map.delete(k); },60000);
cleanup.unref(); server.on('close',()=>{clearInterval(cleanup);});
return server;
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) createGateway().listen(Number(process.env.PORT || 8080),'0.0.0.0');

