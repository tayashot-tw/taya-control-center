"""Full retained MaleCNS graph, custom GPU LIF dynamics; NOT Stonkfly equivalence."""
import hashlib
import json
import math
from pathlib import Path

import numpy as np
import pyarrow.feather as feather
import torch
from PIL import Image, ImageDraw
from neural_policy import decode_activity
from strategy_update import Rules
from external_markets import reference_image
from decision_context import history_image, remaining
from retinal_input import RetinalInput

from app_paths import ROOT, RESOURCES
from safe_storage import replace_file
DATA = ROOT / 'data' / 'malecns'
if not (DATA/'graph.npz').exists():
    DATA = RESOURCES/'data/malecns'
MODEL = 'malecns-gpu-lif-experimental-v1'
SENSORY='bigone-primary-execution-memory-v8'
RETINA_VERSION='paired-retinal-input-v1'
LEARNING='confirmed-fill-coactivity-v3'


def outcome_weights(weights, baseline, previous_eligibility, reinforcement, dopamine, compartment):
    """Apply a bounded update to an existing, tagged KC -> MBON compartment."""
    factor=torch.exp(-1e-5*abs(reinforcement)*dopamine*previous_eligibility*compartment)
    return torch.maximum(baseline*.1,weights*factor)


def constraint_image(image,context):
    """Explicit sensory encoding: BUY/SELL minimum fraction and feasibility bands."""
    result=image.copy()
    for index,side in enumerate(('BUY','SELL')):
        bounds=context[side]
        fraction=float(bounds['minimum_fraction'])
        if not math.isfinite(fraction) or fraction<0:
            raise ValueError('Invalid minimum fraction')
        row=index*4
        result[row:row+2,:]=min(1.,fraction)
        result[row+2:row+4,:]=1. if bounds['feasible'] else 0.
    for index,key in enumerate(('maker_fee_rate','taker_fee_rate','round_trip_fee_rate')):
        rate=float(context.get(key,0))
        if not math.isfinite(rate):
            raise ValueError('Invalid fee input')
        result[8+index*2:10+index*2,:]=min(1.,max(0.,rate)/.01)
    return result


def chart(candles):
    """Engineered visual input: grayscale OHLC, no hidden market policy."""
    image = Image.new('L', (320, 180), 8)
    draw = ImageDraw.Draw(image)
    bars = candles[-100:]
    low = min(float(c['low']) for c in bars)
    high = max(float(c['high']) for c in bars)
    span = max(high - low, 1e-8)
    def y(price):
        return round(170 - (float(price) - low) / span * 160)
    for i, bar in enumerate(bars):
        x = round(5 + i * 310 / max(len(bars)-1, 1))
        draw.line((x, y(bar['high']), x, y(bar['low'])), fill=150)
        top, bottom = sorted((y(bar['open']), y(bar['close'])))
        draw.rectangle((x-1, top, x+1, max(top+1, bottom)),
                       fill=255 if float(bar['close']) >= float(bar['open']) else 90)
    return np.asarray(image, dtype=np.float32) / 255


def multiscale_chart(intraday,daily,quarter_hour=None,hourly=None):
    """Four independent visual scales: 1m / 15m / 1h close traces and daily OHLC."""
    if (quarter_hour is None or hourly is None or
        min(len(intraday),len(quarter_hour),len(hourly))<50 or len(daily)<20):
        raise ValueError('1m／15m／1h 各需至少 50 筆，已收盤日 K 至少 20 筆')
    image=Image.new('L',(320,180),8)
    for data,origin in ((intraday,(0,0)),(quarter_hour,(160,0)),(hourly,(0,90))):
        tile=Image.new('L',(160,90),8)
        draw=ImageDraw.Draw(tile)
        prices=[float(c['close']) for c in data[-100:]]
        lo,hi=min(prices),max(prices)
        span=max(hi-lo,1e-8)
        points=[(3+round(i*153/max(len(prices)-1,1)),round(84-(p-lo)/span*78))
                for i,p in enumerate(prices)]
        draw.line(points,fill=235,width=1)
        image.paste(tile,origin)
    image.paste(Image.fromarray((chart(daily)*255).astype(np.uint8)).resize((160,90)),(160,90))
    return np.asarray(image,dtype=np.float32)/255


class GPUFly:
    def __init__(self, checkpoint=None, steps=300):
        if not torch.cuda.is_available():
            raise RuntimeError('CUDA 不可用；本模型不會自動退回 CPU。')
        if not (DATA / 'graph.npz').exists():
            raise RuntimeError('請先執行 prepare_brain.py 下載並驗證連接組。')
        self.device = torch.device('cuda')
        self.steps = steps
        with np.load(DATA / 'graph.npz', allow_pickle=False) as a:
            self.ids = a['ids']
            n = len(self.ids)
            post, ptr, weight = a['post'], a['ptr'], a['weight']
            # Refuse a cropped graph or corrupted input. Includes every released retained edge.
            lock = json.loads((RESOURCES / 'vendor/stonkfly/neural/arrays.lock.json').read_text())
            for key in a.files:
                if hashlib.sha256(a[key].tobytes()).hexdigest() != lock[key]:
                    raise RuntimeError('Graph checksum mismatch: ' + key)
            if n != 166700 or len(post) != 25582938:
                raise RuntimeError('必須使用完整保留的 MaleCNS 圖')
            self.retina = torch.tensor(a['retina'].astype(np.int64), device='cuda')
            self.uv = a['uv'].copy()
            self.lamina = torch.tensor(a['lamina'].astype(np.int64), device='cuda')
        annotations = feather.read_table(DATA / 'normalized/neurons.feather').to_pandas()
        if not np.array_equal(annotations.source_id.to_numpy(), self.ids):
            raise RuntimeError('Annotation order mismatch')
        types = annotations.cell_type.fillna('')
        original = feather.read_table(DATA / 'annotations.feather', columns=['bodyId','somaSide']).to_pandas()
        sides = original.set_index('bodyId').loc[self.ids].somaSide.fillna('').to_numpy()
        def cells(mask):
            return torch.tensor(np.flatnonzero(mask), dtype=torch.long, device='cuda')
        self.left = cells(types.eq('DNp20').to_numpy() & (sides == 'L'))
        self.right = cells(types.eq('DNp20').to_numpy() & (sides == 'R'))
        self.gate = cells(types.eq('DNpe017'))
        self.reward = cells(types.eq('PAM11'))
        self.aversive = cells(types.eq('PPL101'))
        self.kc = cells(types.str.startswith('KC'))
        self.activity_groups={'視網膜':self.retina,'視覺中繼':self.lamina,'KC':self.kc,
                              '左 DNp20':self.left,'右 DNp20':self.right,'Gate':self.gate,
                              'PAM11':self.reward,'PPL101':self.aversive}
        self.activity_sample=torch.linspace(0,n-1,96,device='cuda').long()
        self.activity_sample_indices=self.activity_sample.cpu().tolist()
        self.observation_number=0
        if any(len(v) == 0 for v in (self.left,self.right,self.gate,self.reward,self.aversive,self.kc)):
            raise RuntimeError('Missing identified cell classes')
        pre = np.repeat(np.arange(n, dtype=np.int32), np.diff(ptr))
        order = np.argsort(post, kind='stable')
        pre, post, weight = pre[order], post[order], weight[order]
        incoming_ptr = np.r_[0, np.cumsum(np.bincount(post, minlength=n))].astype(np.int64)
        plastic_mask = types.str.startswith('KC').to_numpy()[pre] & types.isin(['MBON07','MBON11']).to_numpy()[post]
        plastic = np.flatnonzero(plastic_mask)
        self.plastic = torch.tensor(plastic, device='cuda')
        self.plastic_pre = torch.tensor(pre[plastic].astype(np.int64), device='cuda')
        self.plastic_post = torch.tensor(post[plastic].astype(np.int64), device='cuda')
        self.retinal_input = RetinalInput(self.uv)
        self.order_traces = {}
        self.last_fill_seq = 0
        # Reward/PAM -> MBON07; aversive/PPL1 -> MBON11. Mapping is an assumption.
        self.reward_plastic = torch.tensor(types.eq('MBON07').to_numpy()[post[plastic]], device='cuda')
        self.baseline = torch.tensor(weight[plastic], device='cuda')
        # Rows are postsynaptic; retain every edge while reordering for GPU CSR.
        self.matrix = torch.sparse_csr_tensor(torch.tensor(incoming_ptr, device='cuda'),
            torch.tensor(pre.astype(np.int64), device='cuda'),
            torch.tensor(weight, device='cuda'), size=(n,n), device='cuda', check_invariants=True)
        self.weight = self.matrix.values()
        self.rest = torch.full((n,), -52., device='cuda')
        self.rest[self.kc] = -60.
        self.v = self.rest.clone()
        self.g = torch.zeros(n, device='cuda')
        self.refractory = torch.zeros(n, dtype=torch.int32, device='cuda')
        self.delay = torch.zeros((2,n), device='cuda')
        self.adaptation = torch.zeros(n, device='cuda')
        self.trace = torch.zeros(n, device='cuda')
        self.cursor = 0
        self.graph_hash = lock['weight']
        if checkpoint and Path(checkpoint).exists():
            self.restore(checkpoint)

    @torch.no_grad()
    def apply_fill_credit(self, batch):
        """Only the submitting observation is eligible, even after many HOLDs."""
        matched = missing = 0
        old = self.weight[self.plastic]
        updated = old
        for outcome in batch['scored']:
            tag = self.order_traces.get(outcome['cursor'])
            if tag is None:
                missing += 1
                continue
            matched += 1
            value = outcome['value']
            if not math.isfinite(value) or not -1 <= value <= 1:
                raise ValueError('Invalid fill modulation')
            if value:
                compartment = self.reward_plastic if value > 0 else ~self.reward_plastic
                # One outcome per newly confirmed portion. The portfolio-wide
                # pulse remains sensory only and cannot multiply this update.
                updated = outcome_weights(updated, self.baseline, tag, value, 1., compartment)
        changed = 0
        if updated is not old:
            changed = int((updated != old).sum().item())
            self.weight[self.plastic] = updated
        self.last_fill_seq = batch['last_seq']
        self.order_traces = {key: tag for key, tag in self.order_traces.items()
                             if key in batch['retain']}
        return {'matched_fills': matched, 'missing_traces': missing,
                'expired_fills': batch['expired'], 'pending_evaluations': len(batch['waiting']),
                'updated_synapses': changed, 'evaluations': batch['scored']}

    @torch.no_grad()
    def observe(self, candles, reinforcement=0, sell_only=False, daily_candles=None,
                quarter_hour_candles=None,hourly_candles=None,trade_constraints=None,
                activity_callback=None,external_trends=None,recent_context=None,deadline=None,
                credit_batch=None,strategy=Rules()):
        if not math.isfinite(reinforcement) or not -1<=reinforcement<=1:
            raise ValueError('Invalid reinforcement stimulus')
        if any(x is None for x in (daily_candles,quarter_hour_candles,hourly_candles)):
            raise ValueError('缺少 15m／1h／日 K 資料，禁止產生不完整尺度的新決策')
        credit = self.apply_fill_credit(credit_batch) if credit_batch is not None else {}
        image = multiscale_chart(candles,daily_candles,quarter_hour_candles,hourly_candles)
        image = reference_image(image,external_trends)
        image = history_image(image,recent_context)
        if trade_constraints is not None:
            image=constraint_image(image,trade_constraints)
        retinal, coverage = self.retinal_input.sample(
            image, candles, daily_candles, quarter_hour_candles, hourly_candles,
            trade_constraints=trade_constraints, external_trends=external_trends,
            recent_context=recent_context)
        drive = torch.zeros_like(self.v)
        drive[self.retina] = torch.tensor(retinal, device='cuda') * 24
        drive[self.lamina] += 12
        counts = torch.zeros_like(self.v)
        window_counts=torch.zeros_like(self.v)
        coactivity = torch.zeros_like(self.baseline)
        self.observation_number+=1
        # Explicit 1 ms LIF approximation; not the upstream 0.1 ms dual-compartment kernel.
        av, ag = math.exp(-1/20), math.exp(-1/5)
        for tick in range(self.steps):
            if tick%10==0:remaining(deadline)
            incoming = torch.sparse.mm(self.matrix,
                                      self.delay[self.cursor % 2].unsqueeze(1)).squeeze(1)
            active = self.refractory == 0
            self.g = self.g * ag + incoming * active
            pulse = torch.zeros_like(drive)
            if tick < 50 and reinforcement:
                pulse[self.reward if reinforcement > 0 else self.aversive] = 12+18*abs(reinforcement)
            self.adaptation *= math.exp(-1/200)
            self.v = torch.where(active,
                self.rest + (self.v-self.rest)*av +
                (drive+pulse-self.adaptation)*(1-av) + self.g*(av-ag)/3,
                self.rest)
            fired = active & (self.v > -45)
            spikes = fired.float()
            counts += spikes
            window_counts+=spikes
            self.trace = self.trace * math.exp(-1/200) + spikes
            self.v = torch.where(fired, self.rest, self.v)
            self.g = torch.where(fired, 0., self.g)
            self.refractory = torch.where(fired, 3, (self.refractory-1).clamp(min=0))
            self.adaptation[self.kc] += spikes[self.kc] * 8
            self.delay[self.cursor % 2] = spikes
            self.cursor += 1
            if (tick+1)%50==0 or tick+1==self.steps:
                # One tag per 50 ms bin with spikes at both ends of an edge.
                # Old, decaying membrane traces cannot tag this observation.
                coactivity += (window_counts[self.plastic_pre] > 0) & (window_counts[self.plastic_post] > 0)
                if not activity_callback:
                    window_counts.zero_()
                    continue
                width=(tick%50)+1
                rates=torch.stack([window_counts[index].mean() for index in self.activity_groups.values()])
                values=(rates*1000/width).cpu().tolist()
                groups=dict(zip(self.activity_groups,values))
                activity_callback({'observation':self.observation_number,'simulation_ms':tick+1,
                    'window_ms':width,'total_spikes':int(window_counts.sum().item()),
                    'reinforcement':float(reinforcement),'stimulus_active':tick<50,
                    'groups_hz':groups,'sample_counts':window_counts[self.activity_sample].int().cpu().tolist(),
                    'sample_indices':self.activity_sample_indices})
                window_counts.zero_()
        seconds = self.steps / 1000
        left = float(counts[self.left].mean().item() / seconds)
        right = float(counts[self.right].mean().item() / seconds)
        gate = int(counts[self.gate].sum().item())
        decoded = decode_activity(left,right,gate,sell_only=sell_only,trade_constraints=trade_constraints,
                                  observation_seconds=seconds,strategy=strategy)
        if not torch.isfinite(self.v).all():
            raise RuntimeError('Nonfinite neural state')
        if credit_batch is not None and decoded['side'] != 'HOLD':
            # At the next observation only pending or confirmed fills retain a tag.
            self.order_traces[self.cursor] = coactivity
        return {**decoded, 'left_hz': left, 'right_hz': right, 'gate_spikes': gate,
                'observation_cursor':self.cursor, 'retina_version':RETINA_VERSION,
                'retina_sha256':hashlib.sha256(retinal.tobytes()).hexdigest(),
                'retina_coverage':coverage,
                'learning':{'version':LEARNING,'credit_basis':'confirmed_net_fill_vs_hold_mid_300s',
                            'reinforcement':float(reinforcement),
                            'coactive_synapses':int((coactivity>0).sum().item()), **credit},
                'neural_health':{'motor_silent':left==0 and right==0,'gate_silent':gate==0},
                'external_trends':external_trends,
                'recent_execution_context':recent_context,
                'sensory_format':SENSORY,'intraday_bars':min(100,len(candles)),
                'daily_bars':min(100,len(daily_candles)),
                'm15_bars':min(100,len(quarter_hour_candles)),
                'h1_bars':min(100,len(hourly_candles)),
                'm15_last_time':quarter_hour_candles[-1]['time'],
                'h1_last_time':hourly_candles[-1]['time'],
                'daily_last_time':daily_candles[-1]['time'],
                'sensory_sha256':hashlib.sha256(image.tobytes()).hexdigest(),
                'total_spikes': int(counts.sum().item()), 'model': MODEL,
                'neurons': len(self.ids), 'connections': self.weight.numel(),
                'gpu': torch.cuda.get_device_name(0),
                'gpu_memory_mb': round(torch.cuda.memory_allocated()/1024**2,1),
                'spike_sha256': hashlib.sha256(counts.cpu().numpy().tobytes()).hexdigest()}

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.partial')
        torch.save({'model': MODEL, 'graph': self.graph_hash, 'steps': self.steps,'sensory_format':SENSORY,
                    'learning_version':LEARNING,'retina_version':RETINA_VERSION,
                    'last_fill_seq':self.last_fill_seq,
                    'order_traces':{k:v.cpu() for k,v in self.order_traces.items()},
                    'cursor': self.cursor, 'plastic': self.weight[self.plastic].cpu(),
                    **{k:getattr(self,k).cpu() for k in ('v','g','refractory','delay','adaptation','trace')}}, temp)
        replace_file(temp,path)

    def restore(self, path):
        state = torch.load(path, map_location='cuda', weights_only=True)
        if state['model'] != MODEL or state['graph'] != self.graph_hash or state['steps'] != self.steps:
            raise RuntimeError('Incompatible brain checkpoint')
        for key in ('v','g','refractory','delay','adaptation','trace'):
            value = state[key]
            if value.shape != getattr(self,key).shape or not torch.isfinite(value).all():
                raise RuntimeError('Invalid brain checkpoint')
            setattr(self,key,value)
        plastic = state['plastic']
        if (plastic.shape != self.baseline.shape or not torch.isfinite(plastic).all() or
                torch.any(plastic < self.baseline*.1) or torch.any(plastic > self.baseline)):
            raise RuntimeError('Invalid plastic synapse checkpoint')
        self.weight[self.plastic] = plastic
        if not isinstance(state['cursor'],int) or state['cursor'] < 0:
            raise RuntimeError('Invalid neural clock')
        self.cursor = state['cursor']
        self.order_traces = {}
        self.last_fill_seq = state.get('last_fill_seq', 0)
        if not isinstance(self.last_fill_seq, int) or self.last_fill_seq < 0:
            raise RuntimeError('Invalid fill sequence')
        if state.get('learning_version') == LEARNING and state.get('retina_version') == RETINA_VERSION:
            for cursor, tag in state.get('order_traces', {}).items():
                if (not isinstance(cursor, int) or not 0 < cursor <= self.cursor or
                        tag.shape != self.baseline.shape or tag.dtype != self.baseline.dtype or
                        not torch.isfinite(tag).all() or torch.any(tag < 0) or
                        torch.any(tag > math.ceil(self.steps / 50))):
                    raise RuntimeError('Invalid order eligibility trace')
                self.order_traces[cursor] = tag
