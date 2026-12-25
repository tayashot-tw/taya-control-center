const pick=(o,keys)=>Object.fromEntries(keys.filter(k=>o?.[k]!==undefined).map(k=>[k,o[k]]));
export const validPoolAddress=value=>typeof value==='string'&&/^prl1[a-z0-9]{20,120}$/.test(value);
export function poolAddressFromSettings(settings){
 const host=typeof settings?.Pool==='string'?settings.Pool.toLowerCase().replace(/:\d+$/,''):'';
 if(!/(^|\.)pearlhash\.(io|xyz)$/.test(host))return null;
 const address=settings.PoolUser?String(settings.PoolUser).split('@nock=',1)[0]:settings.Wallet;
 return validPoolAddress(address)?address:null;
}
export function compactStatus(d){
 if(!d||!['paper','live'].includes(d.mode)||!Number.isFinite(d.server_time))throw Error('Invalid dashboard');
 const decision=pick(d.state?.last_decision,['hold_reason','evidence_confidence','directional_strength','readout_prior_hz','decision_budget_seconds','submitted_amount','side','raw_side','allocation_fraction','limit_offset_bps','action_constraint','constraint_applied','decoder','sizing_strength','minimum_order_veto','minimum_order_usdt','compute_seconds','proposed_price','proposed_amount','proposed_quote_usdt','order_style','order_lifetime','pending_order_action','planned_amount','planned_quote_usdt','left_hz','right_hz','gate_spikes','sensory_format','intraday_bars','daily_bars','m15_bars','h1_bars','m15_last_time','h1_last_time','daily_last_time','total_spikes','model','neurons','connections','gpu','gpu_memory_mb','maker_fee_rate','taker_fee_rate','fee_source','estimated_entry_fee_usdt','estimated_round_trip_fee_usdt','breakeven_exit_price']);
 if(d.state?.last_decision?.trade_constraints)decision.trade_constraints=pick(d.state.last_decision.trade_constraints,['minimum_order_usdt','maker_fee_rate','taker_fee_rate','fee_source','round_trip_fee_rate']);
 if(d.state?.last_decision?.reward_signal)decision.reward_signal=pick(d.state.last_decision.reward_signal,['kind','value','delta_usdt','return_fraction','basis','baseline_reset']);
 if(d.state?.last_decision?.recent_execution_context)decision.recent_execution_context=pick(d.state.last_decision.recent_execution_context,['status','samples','last_time','marked_return','buy_fraction','sell_fraction','hold_fraction','silent_fraction','inventory_change_fraction','basis']);
 const state=d.state?{...pick(d.state,['capital_basis_usdt','capital_epoch','live','base','cash','initial_equity','last_equity','profit_target_usdt','last_candle','halt_reason','last_execution_note','daily_orders','exit_requested','pending','estimated_equity','estimated_pnl','estimated_return_pct']),last_decision:decision,stop_policy:pick(d.state.stop_policy,['profit_target_usdt','profit_action']),
  pending_order:d.state.pending?pick(d.state.pending_order,['side','price','amount','filled_amount','remaining_amount','original_quote_usdt','remaining_quote_usdt','last_state','created','last_checked','identity_verified','invalid']):null}:null;
 const market=pick(d.market,['time','ticker','error','daily_error','m15_error','h1_error']);
 for(const key of ['candles','daily','m15','h1'])market[key]=(d.market?.[key]||[]).slice(-50).map(x=>pick(x,['time','open','high','low','close','volume']));
 const address=d.mining_address===undefined?d.mining?.address:d.mining_address;
 const pool=address===undefined?{}:{mining_address:validPoolAddress(address)?address:null};
 return {...pool,neural_activity:compactActivity(d.neural_activity),api_version:2,server_time:d.server_time,mode:d.mode,state,runtime:pick(d.runtime,['time','phase','detail','started','pid','live']),stop_requested:!!d.stop_requested,market,events:(d.events||[]).slice(-8).map(x=>({...pick(x,['time','candle','base','cash','equity_usdt','execution_note','policy']),decision:pick(x.decision,['side','raw_side'])})),exits:[],brain:pick(d.brain,['prepared','neurons','connections'])};
}
export function createFlyStore(){
 const modes=new Map();
 let poolAddress,poolTime=-Infinity;
 return {
  put(data){
   const clean=compactStatus(data),now=Date.now(),previous=modes.get(clean.mode);
   // The fast legacy relay and the laptop connector may deliver the same ledger
   // out of order. A legacy report can never advance a verification timestamp.
   const recent=previous&&now-previous.received<45000;
   if(recent&&clean.server_time<previous.data.server_time&&previous.data.server_time-clean.server_time<30)return;
   const old=previous?.data.state?.pending_order,next=clean.state?.pending_order;
   if(recent&&old?.identity_verified===true&&next&&next.identity_verified===undefined&&
      ['created','side','price','amount','remaining_amount','last_state'].every(k=>old[k]!=null&&old[k]===next[k])){
    clean.state.pending_order={...old};
   }
   let policyAt=now;
   if(recent&&clean.state&&clean.state.stop_policy.profit_action===undefined&&now-previous.policyAt<15000&&
      previous.data.state?.stop_policy?.profit_action!==undefined){
    clean.state.stop_policy={...previous.data.state.stop_policy};
    policyAt=previous.policyAt;
   }
   if(JSON.stringify(clean).length>55000)throw Error('Snapshot too large');
   if(clean.mining_address!==undefined&&clean.server_time>=poolTime){
    poolAddress=clean.mining_address;poolTime=clean.server_time;
   }
   modes.set(clean.mode,{data:clean,received:now,policyAt});
  },
  poolAddress(){return poolAddress;},
  get(mode){
   const entry=modes.get(mode);
   if(!entry)return null;
   return {...entry.data,server_time:Date.now()/1000,relay_received_at:entry.received,relay_stale:Date.now()-entry.received>45000};
  }
 };
}

export function compactActivity(a){if(!a||a.source!=='measured_gpu_lif')return null;return {source:a.source,time:a.time,session:a.session,frames:(a.frames||[]).slice(-6).map(f=>({...pick(f,['observed_at','observation','simulation_ms','window_ms','total_spikes','reinforcement','stimulus_active']),groups_hz:pick(f.groups_hz,['視網膜','視覺中繼','KC','左 DNp20','右 DNp20','Gate','PAM11','PPL101']),sample_counts:(f.sample_counts||[]).slice(0,96),sample_indices:(f.sample_indices||[]).slice(0,96)}))};}
