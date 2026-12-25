"""Native desktop control panel. Opening this application never starts trading."""
import json
import queue
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import webbrowser

from app_paths import ROOT, worker_command

ORIGIN = 'http://127.0.0.1:8765'


def api(path, body=None, token=None):
    headers = {'Origin': ORIGIN}
    if body is not None:
        headers.update({'Content-Type': 'application/json', 'X-CSRF-Token': token or ''})
    request = Request(ORIGIN + path, data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with urlopen(request, timeout=20) as response:
            return json.load(response)
    except HTTPError as exc:
        try:
            detail = json.loads(exc.read()).get('error')
        except (ValueError, OSError):
            detail = None
        raise RuntimeError(detail or '本機控制台回應錯誤') from None


def ensure_dashboard():
    try:
        session = api('/api/session')
    except OSError:
        logs = ROOT / 'runs'
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / 'desktop-server.log').open('ab', buffering=0) as output:
            process = subprocess.Popen(worker_command('dashboard', '--no-browser'), cwd=ROOT,
                stdout=output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(60):
            try:
                session = api('/api/session')
                break
            except OSError:
                if process.poll() is not None:
                    raise RuntimeError('控制台啟動失敗，請查看 runs/desktop-server.log') from None
                time.sleep(.25)
        else:
            raise RuntimeError('控制台啟動逾時，請查看 runs/desktop-server.log')
    if session.get('api_version') != 11:
        raise RuntimeError('8765 埠上的控制台版本不相容，請先關閉舊版控制台')
    return session


class App:
    def __init__(self, window):
        self.window = window
        self.messages = queue.Queue()
        self.session = None
        self.busy = False
        self.verified = None
        self.window.title('Fly Neural Trader｜果蠅神經交易控制台')
        self.window.geometry('1120x820')
        self.window.minsize(960, 720)
        self.window.configure(bg='#101826')
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('.', font=('Microsoft JhengHei UI', 11))
        style.configure('TFrame', background='#101826')
        style.configure('TLabel', background='#101826', foreground='#e3ebfa')
        style.configure('TLabelframe', background='#101826')
        style.configure('TLabelframe.Label', background='#101826', foreground='#9cbce5')
        style.configure('TButton', padding=8)
        frame = ttk.Frame(window, padding=20)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='FLY NEURAL TRADER', font=('Segoe UI', 22, 'bold')).pack(anchor='w')
        ttk.Label(frame, text='本地 GPU 神經模型 · 手動啟動實盤 · 私人控制台').pack(anchor='w', pady=(0, 12))
        self.status = tk.StringVar(value='正在連接本機控制台…')
        self.detail = tk.StringVar(value='開啟程式不會自動開始交易。')
        ttk.Label(frame, textvariable=self.status, font=('Microsoft JhengHei UI', 15, 'bold')).pack(anchor='w')
        ttk.Label(frame, textvariable=self.detail, wraplength=1030).pack(anchor='w', pady=6)
        self.account = tk.StringVar(value='帳本等待讀取')
        ttk.Label(frame, textvariable=self.account).pack(anchor='w', pady=6)
        self.canvas = tk.Canvas(frame, height=245, bg='#152238', highlightthickness=0)
        self.canvas.pack(fill='x', pady=8)
        self.neural = tk.StringVar(value='尚未收到神經活動資料')
        ttk.Label(frame, textvariable=self.neural, wraplength=1030).pack(anchor='w')
        self.decision = tk.StringVar(value='決策等待讀取')
        ttk.Label(frame, textvariable=self.decision, wraplength=1030).pack(anchor='w', pady=6)
        credentials = ttk.LabelFrame(frame, text='BigONE API（只留在記憶體，不儲存金鑰）', padding=10)
        credentials.pack(fill='x', pady=8)
        self.key, self.secret = tk.StringVar(), tk.StringVar()
        for row, (label, value) in enumerate((('API Key', self.key), ('API Secret', self.secret))):
            ttk.Label(credentials, text=label).grid(row=row, column=0, sticky='w', padx=5, pady=4)
            ttk.Entry(credentials, textvariable=value, show='•', width=76).grid(row=row, column=1, sticky='ew', padx=5)
            value.trace_add('write', self.invalidate)
        credentials.columnconfigure(1, weight=1)
        controls = ttk.Frame(frame)
        controls.pack(fill='x', pady=5)
        self.verify_button = ttk.Button(controls, text='驗證 API（唯讀）', command=self.verify)
        self.verify_button.pack(side='left', padx=(0, 8))
        self.start_button = ttk.Button(controls, text='啟動實盤', command=self.start, state='disabled')
        self.start_button.pack(side='left', padx=8)
        ttk.Button(controls, text='要求停止實盤', command=self.stop).pack(side='left', padx=8)
        ttk.Button(controls, text='完整 Dashboard', command=lambda: webbrowser.open(ORIGIN)).pack(side='right')
        self.notice = tk.StringVar(value='PAXG＋KAS 策略，PEARL 達最低單額自動換入 USDT。')
        ttk.Label(frame, textvariable=self.notice, wraplength=1030).pack(anchor='w', pady=8)
        ttk.Label(frame, text='關閉本視窗只關閉顯示；已運行的交易需用「要求停止實盤」。').pack(anchor='w')
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.run('connect', ensure_dashboard)
        self.window.after(100, self.drain)

    def invalidate(self, *unused):
        self.verified = None
        self.start_button.configure(state='disabled')

    def run(self, kind, task):
        def work():
            try:
                self.messages.put((kind, task(), None))
            except Exception as exc:
                # Network details/credentials are never included in generic errors.
                text = str(exc) if isinstance(exc, RuntimeError) else '本機連線失敗，請確認控制台是否仍在運作'
                self.messages.put((kind, None, text))
        threading.Thread(target=work, daemon=True).start()

    def refresh(self):
        self.run('snapshot', lambda: api('/api/status?mode=live'))

    def drain(self):
        try:
            while True:
                kind, value, error = self.messages.get_nowait()
                if kind == 'snapshot':
                    if error:
                        self.status.set('控制台連線中斷')
                        self.detail.set(error)
                        self.canvas.delete('all')
                        self.neural.set('連線中斷：先前神經活動已過期，不代表仍在運作')
                    else:
                        self.render(value)
                    self.window.after(2000, self.refresh)
                elif kind == 'connect':
                    if error:
                        self.status.set('控制台啟動失敗')
                        self.detail.set(error)
                    else:
                        self.session = value
                        self.refresh()
                else:
                    self.busy = False
                    self.verify_button.configure(state='normal')
                    if error:
                        self.invalidate()
                        self.notice.set(error)
                    elif kind == 'verify':
                        response, identity = value
                        if response.get('ready') and identity == (self.key.get(), self.secret.get()):
                            self.verified = (identity, time.monotonic() + 175)
                            self.start_button.configure(state='normal')
                            self.notice.set('API 驗證通過；尚未啟動交易。')
                        else:
                            self.notice.set('；'.join(response.get('issues', [])) or '金鑰已修改，請重新驗證')
                    else:
                        self.notice.set(value.get('message', '操作完成'))
                        self.invalidate()
                        if kind == 'start':
                            self.key.set('')
                            self.secret.set('')
        except queue.Empty:
            pass
        if self.verified and time.monotonic() > self.verified[1]:
            self.invalidate()
            self.notice.set('API 驗證已到期，請重新驗證。')
        self.window.after(100, self.drain)

    def control(self, kind, body):
        if not self.session or self.busy:
            return
        self.busy = True
        self.verify_button.configure(state='disabled')
        self.start_button.configure(state='disabled')
        token = self.session['csrf']
        if kind == 'verify':
            identity = (body['key'], body['secret'])
            self.run(kind, lambda: (api('/api/verify', body, token), identity))
        else:
            self.run(kind, lambda: api('/api/' + kind, body, token))

    def verify(self):
        self.invalidate()
        if not self.key.get().strip() or not self.secret.get().strip():
            self.notice.set('請輸入 API Key 與 Secret')
            return
        self.control('verify', {'key': self.key.get(), 'secret': self.secret.get()})

    def start(self):
        if not self.verified or time.monotonic() > self.verified[1]:
            self.invalidate()
            return
        if messagebox.askyesno('啟動實盤', '啟動後神經模型可自動建立真實 PAXG/USDT、KAS/USDT 委託。\n所有可用 PEARL 達最低單額即自動賣出，實收 USDT 投入 PAXG 策略，可能虧損。確定由你現在啟動？'):
            self.control('start', {'key': self.key.get(), 'secret': self.secret.get(), 'confirm_live': True})

    def stop(self):
        self.control('stop', {})

    def render(self, data):
        runtime = data.get('runtime') or {}
        phase = runtime.get('phase', '未啟動')
        age = max(0, time.time() - runtime.get('time', 0))
        labels = {'error': '程序錯誤，等待手動處理', 'stopped': '已停止', 'halted': '已停止',
                  'waiting': '等待下一次決策', 'computing': 'GPU 神經推論中', 'ordering': '處理委託中',
                  'loading_brain': '載入完整神經圖', 'reconciling': '核對既有委託', 'profit_exit': '達標退出處理中',
                  'starting': '啟動檢查中', 'waiting_order': '保留掛單，等待下一次決策'}
        stale = age > 180
        self.status.set(labels.get(phase, phase) + ('｜狀態已過期' if stale and runtime else ''))
        self.detail.set(runtime.get('detail', '尚未啟動實盤；請先驗證 API。'))
        state = data.get('state') or {}
        self.account.set(f"交易帳本：{state.get('base', '—')} PAXG / {state.get('cash', '—')} USDT　估計損益 {state.get('estimated_pnl', '—')} USDT　掛單：{'有' if state.get('pending') else '無'}")
        decision = state.get('last_decision') or {}
        self.decision.set(f"最近決策：{decision.get('side', '—')}　限價 {decision.get('proposed_price', '—')}　數量 {decision.get('proposed_amount', '—')}　{state.get('last_execution_note', '')}")
        activity = data.get('neural_activity') or {}
        frames = activity.get('frames') or []
        self.canvas.delete('all')
        if not frames:
            self.neural.set('尚未收到神經活動資料；不產生模擬動畫。')
            return
        activity_age = max(0, time.time() - activity.get('time', 0))
        frame = frames[-1]
        groups = frame.get('groups_hz') or {}
        color = '#65748a' if activity_age > 90 else '#62ddcb'
        for i, (name, rate) in enumerate(groups.items()):
            col, row = i % 4, i // 4
            x, y = 15 + col * 255, 14 + row * 62
            self.canvas.create_text(x, y, text=f'{name}  {float(rate):.2f} Hz', anchor='nw', fill='#dfebff')
            self.canvas.create_rectangle(x, y+25, x+220, y+33, fill='#263953', outline='')
            self.canvas.create_rectangle(x, y+25, x+min(220, max(0, float(rate))*2), y+33, fill=color, outline='')
        for row, item in enumerate(frames[-12:]):
            for col, count in enumerate(item.get('sample_counts', [])[:96]):
                if count:
                    x, y = 16 + col*10, 150 + row*7
                    self.canvas.create_rectangle(x, y, x+5, y+4, fill=color, outline='')
        reward = decision.get('reward_signal') or {}
        self.neural.set(f"實測神經活動：{activity_age:.0f} 秒前｜{'資料已過期，顯示最後快照' if activity_age > 90 else '最新快照'}｜放電 {frame.get('total_spikes', 0)}｜獎懲 {reward.get('kind', '—')}（人工刺激）")

    def close(self):
        self.key.set('')
        self.secret.set('')
        self.window.destroy()


def main():
    window = tk.Tk()
    App(window)
    window.mainloop()


if __name__ == '__main__':
    main()
