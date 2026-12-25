using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Drawing;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Net;
using System.Net.Security;
using System.Threading.Tasks;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using System.Runtime.InteropServices;
using System.ComponentModel;
using Microsoft.Win32.SafeHandles;

namespace TayaMining {
 // Handle-scoped requests do not keep the display on and are released on process exit.
 sealed class MiningPowerRequest:IDisposable {
  [StructLayout(LayoutKind.Sequential)] struct ReasonContext {public uint Version,Flags;public IntPtr Reason;public uint UnusedReasonId,UnusedCount;public IntPtr UnusedStrings;}
  [DllImport("kernel32.dll",SetLastError=true)] static extern SafeFileHandle PowerCreateRequest(ref ReasonContext context);
  [DllImport("kernel32.dll",SetLastError=true)] [return:MarshalAs(UnmanagedType.Bool)] static extern bool PowerSetRequest(SafeFileHandle handle,int type);
  [DllImport("kernel32.dll",SetLastError=true)] [return:MarshalAs(UnmanagedType.Bool)] static extern bool PowerClearRequest(SafeFileHandle handle,int type);
  SafeFileHandle handle;bool system,execution;
  public MiningPowerRequest(){
   IntPtr text=Marshal.StringToHGlobalUni("TAYA mining in progress; allow display off");
   try{var context=new ReasonContext{Version=0,Flags=1,Reason=text};handle=PowerCreateRequest(ref context);}finally{Marshal.FreeHGlobal(text);}
   try{
    if(handle==null||handle.IsInvalid)throw new Win32Exception(Marshal.GetLastWin32Error());
    if(!PowerSetRequest(handle,1))throw new Win32Exception(Marshal.GetLastWin32Error());system=true;
    if(!PowerSetRequest(handle,3))throw new Win32Exception(Marshal.GetLastWin32Error());execution=true;
   }catch{Dispose();throw;}
  }
  public void Dispose(){if(handle==null)return;if(!handle.IsInvalid&&!handle.IsClosed){if(execution)PowerClearRequest(handle,3);if(system)PowerClearRequest(handle,1);}handle.Dispose();handle=null;system=execution=false;}
 }
 static class Program {
  [STAThread] static void Main(string[] args) {
   AppContext.SetSwitch("Switch.System.Net.DontEnableSchUseStrongCrypto",false);
   AppContext.SetSwitch("Switch.System.Net.DontEnableSystemDefaultTlsVersions",false);
   ServicePointManager.SecurityProtocol=(SecurityProtocolType)0;
   if(args.Contains("--self-test")){Tests.Run();return;}
   if(args.Contains("--power-self-test")){try{using(var request=new MiningPowerRequest()){Console.WriteLine("PASS: SYSTEM and EXECUTION requests acquired; display request omitted.");}Console.WriteLine("PASS: requests released.");}catch(Exception ex){Console.WriteLine("FAIL: "+ex.GetType().Name+" "+ex.HResult);var win=ex as Win32Exception;if(win!=null)Console.WriteLine("Win32: "+win.NativeErrorCode);Environment.ExitCode=1;}return;}
   bool first;using(var mutex=new System.Threading.Mutex(true,"Local\\TayaMiningControl",out first)) {
    if(!first){MessageBox.Show("挖礦控制程式已在執行。","TAYA");return;}
    Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);var form=new MainForm(); if(args.Contains("--start-mining"))form.Shown+=async (s,e)=>{await Task.Delay(15000);form.StartRequestedMining();}; Application.Run(form);
   }
  }
 }
 public class Config {
  public bool ScheduledRest=false;
  public decimal MiningHours=4;
  public int RestMinutes=30;
  public string Miner="",Wallet="",Worker="taya-laptop",Pool="pool.pearlhash.xyz:9000",Gateway="https://monitor.example.com",Hash="";
  public string PoolUser=""; public bool WalletConfirmed=false,Sync=false;
 }
 static class Rules {
  public static string Hash(string path){using(var s=File.OpenRead(path))using(var h=SHA256.Create())return BitConverter.ToString(h.ComputeHash(s)).Replace("-","").ToLowerInvariant();}
  public static bool Wallet(string s){return System.Text.RegularExpressions.Regex.IsMatch(s??"","^prl1[a-z0-9]{20,120}$");}
  public static bool Pool(string s){
   if(!System.Text.RegularExpressions.Regex.IsMatch(s??"","^(?:[A-Za-z0-9][A-Za-z0-9.-]{0,252}|\\[[0-9A-Fa-f:]+\\]):[0-9]{1,5}$"))return false;
   Uri u;return Uri.TryCreate("http://"+s,UriKind.Absolute,out u)&&u.Port>0&&u.Port<=65535&&u.UserInfo==""&&u.AbsolutePath=="/"&&u.Query==""&&u.Fragment=="";
  }
  public static bool PoolLogin(string s,string poolAddress=""){
   if(System.Text.RegularExpressions.Regex.IsMatch(s??"",@"\A[A-Za-z0-9][A-Za-z0-9._/-]{0,159}\z"))return true;
   Uri endpoint;if(!Pool(poolAddress)||!Uri.TryCreate("http://"+poolAddress,UriKind.Absolute,out endpoint)||!(endpoint.Host.Equals("pearlhash.xyz",StringComparison.OrdinalIgnoreCase)||endpoint.Host.EndsWith(".pearlhash.xyz",StringComparison.OrdinalIgnoreCase)))return false;
   return System.Text.RegularExpressions.Regex.IsMatch(s??"",@"\Aprl1[a-z0-9]{20,120}@nock=[1-9A-HJ-NP-Za-km-z]{30,100}\z");
  }
  public static bool Configured(Config c){return Pool(c.Pool)&&Worker(c.Worker)&&((!string.IsNullOrEmpty(c.PoolUser)&&PoolLogin(c.PoolUser,c.Pool))||(string.IsNullOrEmpty(c.PoolUser)&&Wallet(c.Wallet)&&c.WalletConfirmed));}
  public static string NormalizePool(string s){s=(s??"").Trim();if(s.StartsWith("stratum+tcp://",StringComparison.OrdinalIgnoreCase))s=s.Substring(14);return s=="pearl.herominers.com:1200"?"pool.pearlhash.xyz:9000":s;}
  public static bool Worker(string s){return System.Text.RegularExpressions.Regex.IsMatch(s??"","^[A-Za-z0-9_-]{1,32}$");}
  public static string Arguments(Config c){if(!Pool(c.Pool)||!Worker(c.Worker)||(!string.IsNullOrEmpty(c.PoolUser)?!PoolLogin(c.PoolUser,c.Pool):!Wallet(c.Wallet)))throw new Exception("礦工設定格式不符。");string user=string.IsNullOrEmpty(c.PoolUser)?c.Wallet+(c.Pool.Contains("kryptex.network")?"/":".")+c.Worker:c.PoolUser;return "--algo pearlhash --url "+c.Pool+" --user "+user+" --pass x --watchdog --log-file trial-mining.log";}
  public static string NasError(Exception ex){
   var web=ex as WebException;
   if(web!=null){var http=web.Response as HttpWebResponse;if(http!=null){int code=(int)http.StatusCode;
    if(code==401)return "HTTP 401：配對或簽章驗證失敗；請重新匯出公開金鑰並核對電腦時間。";
    if(code==403)return "HTTP 403：伺服器拒絕同步請求。";
    if(code==404)return "HTTP 404：找不到 NAS 同步模組，請核對網址與部署。";
    if(code>=500)return "HTTP "+code+"：NAS 服務暫時異常。";
    return "HTTP "+code+"：NAS 未接受同步。";}
    if(web.Status==WebExceptionStatus.NameResolutionFailure||web.Status==WebExceptionStatus.ProxyNameResolutionFailure)return "DNS 無法解析；請確認 NAS 網址與網路。";
    if(web.Status==WebExceptionStatus.TrustFailure)return "HTTPS 憑證信任驗證失敗（TrustFailure）。";
    if(web.Status==WebExceptionStatus.SecureChannelFailure)return "TLS 交握失敗（SecureChannelFailure），請確認 Windows 與 NAS 的 TLS 設定。";
    if(web.Status==WebExceptionStatus.Timeout)return "連線逾時，請確認 NAS 可連線。";
    return "網路錯誤："+web.Status+"。";}
   if(ex is ArgumentException||ex is InvalidOperationException)return "NAS 回應格式不符，請確認控制端與 NAS 版本。";
   return "同步處理失敗（"+ex.GetType().Name+"）。";
  }
  public static Uri Gateway(string s){Uri u;if(!Uri.TryCreate(s,UriKind.Absolute,out u)||u.Scheme!="https"||u.UserInfo!=""||u.AbsolutePath!="/"||u.Query!=""||u.Fragment!="")throw new Exception("NAS 請填 HTTPS 網站根網址，不含帳密或路徑。");return u;}
  public static void Validate(Config c){if(!System.IO.Path.IsPathRooted(c.Miner)||!File.Exists(c.Miner)||!Path.GetFileName(c.Miner).Equals("wildrig.exe",StringComparison.OrdinalIgnoreCase))throw new Exception("請選擇解壓後的 wildrig.exe。");if(string.IsNullOrEmpty(c.PoolUser)){if(!Wallet(c.Wallet)||!c.WalletConfirmed)throw new Exception("請核對 Pearl 原生 PRL 地址並勾選確認；格式檢查無法保證地址可入金。");}else if(!PoolLogin(c.PoolUser,c.Pool))throw new Exception("礦池登入名稱格式不符；PearlHash 使用 PRL地址@nock=NOCK地址，其他礦池依帳號格式。");if(!Pool(c.Pool))throw new Exception("請填礦池主機:連接埠，例如 pool.example.com:9000。");Gateway(c.Gateway);}
 }
 public class MainForm:Form {
  readonly string data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"TAYA","MiningControl");
  readonly JavaScriptSerializer json=new JavaScriptSerializer();
  Config config=new Config(); Process miner; MiningPowerRequest miningPower; DateTime started,lastNas=DateTime.MinValue;
  TextBox minerPath=new TextBox(),wallet=new TextBox(),worker=new TextBox(),pool=new TextBox(),poolUser=new TextBox(),gateway=new TextBox(),minerLog=new TextBox();
  CheckBox confirmed=new CheckBox(),sync=new CheckBox();
  CheckBox scheduledRest=new CheckBox();
  NumericUpDown miningHours=new NumericUpDown{Minimum=0.1M,Maximum=168,DecimalPlaces=1,Increment=0.1M,Width=65};
  NumericUpDown restMinutes=new NumericUpDown{Minimum=1,Maximum=1440,Width=65};
  readonly Stopwatch phaseTime=new Stopwatch();
  TimeSpan reconnectElapsed=TimeSpan.Zero;bool updateTrial=false;bool resting,wanted=false,networkPaused=false; DateTime nextRecovery=DateTime.MinValue;
  bool unifiedPreview=false;
  public void UnifiedPreview(){unifiedPreview=true;timer.Stop();}
  public void UnifiedActivate(){unifiedPreview=false;timer.Start();}
  TimeSpan unifiedRestCarry=TimeSpan.Zero;
  public void UnifiedContinueWhenReady(){wanted=true;networkPaused=true;nextRecovery=DateTime.UtcNow;}
  public void UnifiedContinueRest(double resumeAt){double remaining=Math.Max(0,resumeAt-DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()/1000.0);unifiedRestCarry=TimeSpan.FromMinutes(config.RestMinutes)-TimeSpan.FromSeconds(remaining);resting=true;wanted=true;phaseTime.Restart();reason="接續原控制器的定時休息，保留自動恢復";}
  public string UnifiedState {get{return resting?"resting":miner!=null&&!miner.HasExited?"running":networkPaused?"network_wait":"stopped";}}
  public void UnifiedStart(){StartRequestedMining();}
  public void UnifiedStop(){StopMining("整合程式手動停止");}
  Label mining=new Label(),gpuText=new Label(),nasText=new Label(),notice=new Label();
  Button powerApply=new Button(); NumericUpDown power=new NumericUpDown();
  System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer(); bool sampling=false,closing=false,powerSupported=false;
  double? temperature=null,watts=null,limit=null,minPower=null,maxPower=null,usage=null;
  const string BundledHash="84aca87e6c9c3f0f3338a6cd15a54047d7e356131edfb26d0b0fb1dd55207777";
  string gpuName="尚未讀取",reason="尚未啟動",lastCommandId="";object lastResult=null;
  string tlsDetails="";
  RSACryptoServiceProvider rsa;Dictionary<string,object> telemetry=new Dictionary<string,object>();
  public MainForm(){
   Text="TAYA 挖礦控制整合版 1.4.11 / WildRig 1.0.11";Width=850;Height=920;MinimumSize=new Size(740,650);StartPosition=FormStartPosition.CenterScreen;
   Font=new Font("Microsoft JhengHei UI",10);BackColor=Color.FromArgb(244,247,250);
   Directory.CreateDirectory(data);try{if(File.Exists(Path.Combine(data,"settings.json")))config=json.Deserialize<Config>(File.ReadAllText(Path.Combine(data,"settings.json")));}catch{config=new Config();}
   string bundled=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"miner","wildrig.exe");config.Miner=bundled;
   if(File.Exists(bundled)&&Rules.Hash(bundled)==BundledHash)config.Hash=BundledHash;
   if(string.IsNullOrEmpty(config.Worker))config.Worker="taya-laptop";
   config.Pool=Rules.NormalizePool(config.Pool);
   if(string.IsNullOrWhiteSpace(config.Gateway)||config.Gateway.TrimEnd('/')=="https://example.com:18443")config.Gateway="https://monitor.example.com";
   rsa=new RSACryptoServiceProvider(2048);rsa.PersistKeyInCsp=false;
   var keyPath=Path.Combine(data,"identity.bin");
   try{if(File.Exists(keyPath))rsa.FromXmlString(Encoding.UTF8.GetString(ProtectedData.Unprotect(File.ReadAllBytes(keyPath),null,DataProtectionScope.CurrentUser)));else File.WriteAllBytes(keyPath,ProtectedData.Protect(Encoding.UTF8.GetBytes(rsa.ToXmlString(true)),null,DataProtectionScope.CurrentUser));}catch(Exception){MessageBox.Show("無法讀取本機配對金鑰；請確認使用原 Windows 帳戶。","TAYA");throw;}
   var root=new TableLayoutPanel{Dock=DockStyle.Fill,ColumnCount=1,RowCount=1,Padding=new Padding(20),AutoScroll=true};Controls.Add(root);
   Add(root,new Label{Text="TAYA / 挖礦控制",Font=new Font(Font.FontFamily,20,FontStyle.Bold),AutoSize=true});
   Add(root,new Label{Text="已內建 WildRig NG 1.0.11 · Pearl（PRL） · 設定後即可啟動",AutoSize=true});
   Field(root,"內建礦工位置（自動設定）",minerPath);minerPath.ReadOnly=true;
   Field(root,"Pearl 原生 PRL 公開收款地址",wallet);confirmed.Text="我已確認幣種、原生網路及收款地址相符（不填私鑰／助記詞）";confirmed.AutoSize=true;Add(root,confirmed);
   Field(root,"工作機名稱",worker);Field(root,"Pearl 礦池（自訂主機:連接埠，不限礦池）",pool);Field(root,"礦池登入名稱（PearlHash 可填 PRL@nock=NOCK；完整原樣使用）",poolUser);var presets=new FlowLayoutPanel{AutoSize=true,Dock=DockStyle.Top};presets.Controls.Add(Btn("PearlHash",()=>pool.Text="pool.pearlhash.xyz:9000"));presets.Controls.Add(Btn("HeroMiners 新加坡",()=>pool.Text="sg.pearl.herominers.com:1200"));presets.Controls.Add(Btn("Kryptex 香港",()=>pool.Text="prl-hk.kryptex.network:7048"));Add(root,presets);Field(root,"NAS 監控網址",gateway);
   sync.Text="啟用 NAS 同步（需先部署 NAS 模組並匯入本機公開金鑰）";sync.AutoSize=true;Add(root,sync);
   var restRow=new FlowLayoutPanel{AutoSize=true,Dock=DockStyle.Top};
   scheduledRest.Text="啟用定時休息";scheduledRest.AutoSize=true;
   restRow.Controls.AddRange(new Control[]{scheduledRest,new Label{Text="每挖礦",AutoSize=true},miningHours,
    new Label{Text="小時，休息",AutoSize=true},restMinutes,new Label{Text="分鐘",AutoSize=true}});
   Add(root,restRow);
   var setup=new FlowLayoutPanel{AutoSize=true,Dock=DockStyle.Top};setup.Controls.Add(Btn("儲存設定",Save));setup.Controls.Add(Btn("匯出配對公開金鑰",ExportKey));setup.Controls.Add(Btn("開啟 NAS 監控",()=>{try{Process.Start(new ProcessStartInfo(Rules.Gateway(gateway.Text).AbsoluteUri){UseShellExecute=true});}catch(Exception e){MessageBox.Show(e.Message);}}));Add(root,setup);
   Add(root,mining);Add(root,gpuText);Add(root,nasText);Add(root,notice);foreach(var l in new[]{mining,gpuText,nasText,notice}){l.AutoSize=true;l.MaximumSize=new Size(730,0);l.Margin=new Padding(0,8,0,4);}
   var actions=new FlowLayoutPanel{AutoSize=true,Dock=DockStyle.Top};actions.Controls.Add(Btn("儲存並啟動挖礦",()=>{if(miner!=null&&!miner.HasExited)return;Save();StartMining();}));actions.Controls.Add(Btn("停止挖礦",()=>StopMining("使用者停止")));actions.Controls.Add(Btn("開啟設定資料夾",()=>Process.Start(data)));Add(root,actions);
   var powerRow=new FlowLayoutPanel{AutoSize=true,Dock=DockStyle.Top};power.Minimum=65;power.Maximum=115;power.Value=65;power.Width=80;powerRow.Controls.Add(new Label{Text="GPU 功率上限（W）",AutoSize=true});powerRow.Controls.Add(power);powerApply.Text="套用功率";powerApply.AutoSize=true;powerApply.Enabled=false;powerApply.Click+=(s,e)=>{try{SetPower((int)power.Value);}catch(Exception ex){MessageBox.Show(ex.Message);}};powerRow.Controls.Add(powerApply);Add(root,powerRow);
   Add(root,new Label{Text="程式啟動不會自動挖礦。執行中只代表礦工程序存在，尚不代表礦池已接受 Shares。\n啟用 NAS 同步後，失聯超過 30 秒將停止本程式啟動的礦工；GPU 達 85°C 也會停止。\n本版不修改顯卡驅動或繞過功耗限制；驅動回報 N/A 時會停用功率調整。",AutoSize=true,MaximumSize=new Size(730,0)});
   Add(root,new Label{Text="PearlHash 開發者費：官方目前標示 0%；不沿用範例收款地址。礦池費用另計。",AutoSize=true,MaximumSize=new Size(730,0)});
   Add(root,new Label{Text="礦工即時輸出（請在此確認連線與 Shares）",AutoSize=true});minerLog.Multiline=true;minerLog.ReadOnly=true;minerLog.ScrollBars=ScrollBars.Vertical;minerLog.Height=130;minerLog.Dock=DockStyle.Top;Add(root,minerLog);
   minerPath.Text=config.Miner;wallet.Text=config.Wallet;worker.Text=config.Worker;pool.Text=config.Pool;poolUser.Text=config.PoolUser??"";gateway.Text=config.Gateway;confirmed.Checked=config.WalletConfirmed;sync.Checked=config.Sync;
   miningHours.Value=config.MiningHours=Math.Round(Math.Max(miningHours.Minimum,Math.Min(miningHours.Maximum,config.MiningHours)),1);
   restMinutes.Value=config.RestMinutes=(int)Math.Max(restMinutes.Minimum,Math.Min(restMinutes.Maximum,config.RestMinutes));
   scheduledRest.Checked=config.ScheduledRest;
   wallet.TextChanged+=(s,e)=>confirmed.Checked=false;
   timer.Interval=3000;timer.Tick+=async(s,e)=>await TickAsync();timer.Start();Shown+=async(s,e)=>await TickAsync();
   FormClosing+=(s,e)=>{closing=true;timer.Stop();StopMining("電腦端已關閉");ReleaseMiningPower();rsa.Dispose();};
  }
  static void Add(TableLayoutPanel p,Control c){c.Margin=new Padding(0,4,0,4);p.Controls.Add(c,0,p.RowCount++);}
  static void Field(TableLayoutPanel p,string title,TextBox t){Add(p,new Label{Text=title,AutoSize=true});t.Dock=DockStyle.Top;Add(p,t);}
  static Button Btn(string title,Action action){var b=new Button{Text=title,AutoSize=true};b.Click+=(s,e)=>{try{action();}catch(Exception ex){MessageBox.Show(ex.Message,"TAYA");}};return b;}
  void Save(){if(miner!=null||resting)throw new Exception("請先按「停止挖礦」再變更設定。");var c=new Config{Miner=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"miner","wildrig.exe"),Wallet=wallet.Text.Trim(),Worker=worker.Text.Trim(),Pool=Rules.NormalizePool(pool.Text),PoolUser=poolUser.Text.Trim(),Gateway=gateway.Text.Trim(),WalletConfirmed=confirmed.Checked,Sync=sync.Checked,ScheduledRest=scheduledRest.Checked,MiningHours=miningHours.Value,RestMinutes=(int)restMinutes.Value};Rules.Gateway(c.Gateway);if(!File.Exists(c.Miner))throw new Exception("找不到內建礦工，請重新安裝整合版。");c.Hash=Rules.Hash(c.Miner);if(c.Hash!=BundledHash)throw new Exception("內建礦工校驗失敗，請重新安裝整合包。");File.WriteAllText(Path.Combine(data,"settings.json"),json.Serialize(c),new UTF8Encoding(false));if(c.Gateway!=config.Gateway||c.Sync!=config.Sync)lastNas=DateTime.MinValue;config=c;pool.Text=c.Pool;notice.Text="設定已儲存。";}
  static string B64(byte[] value){return Convert.ToBase64String(value).TrimEnd('=').Replace('+','-').Replace('/','_');}
  void ExportKey(){var p=rsa.ExportParameters(false);using(var f=new SaveFileDialog{FileName="taya-mining-public-key.json",Filter="JSON|*.json"})if(f.ShowDialog()==DialogResult.OK)File.WriteAllText(f.FileName,json.Serialize(new{kty="RSA",n=B64(p.Modulus),e=B64(p.Exponent)}),new UTF8Encoding(false));}
  string Run(string file,string args){using(var p=new Process()){p.StartInfo=new ProcessStartInfo(file,args){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true};p.Start();var output=p.StandardOutput.ReadToEndAsync();var error=p.StandardError.ReadToEndAsync();if(!p.WaitForExit(5000)){p.Kill();throw new Exception("設備查詢逾時。");}Task.WaitAll(output,error);if(p.ExitCode!=0)throw new Exception("設備或驅動不支援此操作。");return output.Result.Trim();}}
  string Nvidia {get{return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System),"nvidia-smi.exe");}}
  static double? Number(string value){double n;return double.TryParse(value.Trim(),System.Globalization.NumberStyles.Any,System.Globalization.CultureInfo.InvariantCulture,out n)?(double?)n:null;}
  void SampleGpu(){var values=Run(Nvidia,"--id=0 --query-gpu=name,temperature.gpu,power.draw,power.limit,power.min_limit,power.max_limit,utilization.gpu --format=csv,noheader,nounits").Split(',');if(values.Length!=7)throw new Exception("GPU 資料格式不符。");gpuName=values[0].Trim();temperature=Number(values[1]);watts=Number(values[2]);limit=Number(values[3]);minPower=Number(values[4]);maxPower=Number(values[5]);usage=Number(values[6]);powerSupported=limit.HasValue&&minPower.HasValue&&maxPower.HasValue;}
  public void StartRequestedMining(){try{StartMining();}catch(Exception ex){MessageBox.Show(ex.Message,"試挖未啟動");}}
  void StartMining(){if(miner!=null&&!miner.HasExited)return;string updateHash,updateVersion;config.Miner=Unified.MinerRuntime.Resolve(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"miner","wildrig.exe"),out updateHash,out updateVersion);config.Hash=updateHash==""?BundledHash:updateHash;minerPath.Text=config.Miner;updateTrial=updateHash!="";Rules.Validate(config);if(config.Hash==""||Rules.Hash(config.Miner)!=config.Hash)throw new Exception("礦工檔案已變更，請重新核對來源並儲存設定。");if(config.Sync&&(DateTime.UtcNow-lastNas).TotalSeconds>30)throw new Exception("NAS 尚未配對或已失聯，暫不能啟動。");if(SystemInformation.PowerStatus.PowerLineStatus!=PowerLineStatus.Online)throw new Exception("請先接上電源再啟動挖礦。");if(!temperature.HasValue||temperature>=85)throw new Exception("無法確認 GPU 溫度或溫度過高，暫不能啟動。");
   if(miner!=null){miner.Dispose();miner=null;}
   ReleaseMiningPower();try{miningPower=new MiningPowerRequest();}catch(Win32Exception ex){throw new Exception("無法啟用熄屏持續運算，挖礦未啟動。Windows 錯誤碼："+ex.NativeErrorCode);}
   minerLog.Clear();var p=new Process{StartInfo=new ProcessStartInfo(config.Miner,Rules.Arguments(config)){UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,RedirectStandardError=true,WorkingDirectory=Path.GetDirectoryName(config.Miner)}};p.OutputDataReceived+=(s,e)=>Log(e.Data);p.ErrorDataReceived+=(s,e)=>Log(e.Data);
   try{if(!p.Start())throw new Exception("礦工未啟動。");}catch{p.Dispose();ReleaseMiningPower();throw;}
   miner=p;p.EnableRaisingEvents=true;p.Exited+=(s,e)=>{try{if(IsHandleCreated)BeginInvoke((Action)(()=>{if(object.ReferenceEquals(miner,p))ReleaseMiningPower();}));}catch(InvalidOperationException){}};
   p.BeginOutputReadLine();p.BeginErrorReadLine();started=DateTime.UtcNow;reason="礦工程序執行中；請從下方輸出確認 Shares";
   if(!networkPaused)reconnectElapsed=TimeSpan.Zero;resting=false;phaseTime.Restart();wanted=true;networkPaused=false;Unified.Audit.Event("mining","running","started");
  }
  void Log(string line){if(line==null||closing||!IsHandleCreated)return;try{BeginInvoke((Action)(()=>{if(closing)return;minerLog.AppendText(line.Substring(0,Math.Min(line.Length,1000))+Environment.NewLine);if(minerLog.TextLength>20000)minerLog.Text=minerLog.Text.Substring(minerLog.TextLength-12000);minerLog.SelectionStart=minerLog.TextLength;minerLog.ScrollToCaret();}));}catch(InvalidOperationException){}}
  void ReleaseMiningPower(){if(miningPower!=null){miningPower.Dispose();miningPower=null;}}
  bool StopMiner(){
   if(miner==null)return true;
   try{if(!miner.HasExited){using(var stop=Process.Start(new ProcessStartInfo(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System),"taskkill.exe"),"/PID "+miner.Id+" /T /F"){UseShellExecute=false,CreateNoWindow=true})){if(!stop.WaitForExit(5000)||stop.ExitCode!=0)throw new Exception("Cannot stop miner tree");}}if(!miner.WaitForExit(5000))throw new Exception();}
   catch{reason="停止失敗，請在工作管理員確認礦工程序。";return false;}
   miner.Dispose();miner=null;return true;
  }
  void StopMining(string why,bool reconnect=false){
   if(reconnect)reconnectElapsed+=phaseTime.Elapsed;else reconnectElapsed=TimeSpan.Zero;wanted=reconnect&&wanted;networkPaused=reconnect&&wanted;Unified.Audit.Event("mining",networkPaused?"network_wait":"stopped",networkPaused?"network_lost":"stopped");
   resting=false;phaseTime.Reset();
   if(StopMiner()){ReleaseMiningPower();reason=why;}
  }
  void UpdateRestSchedule(){
   if(resting){
    if(SystemInformation.PowerStatus.PowerLineStatus!=PowerLineStatus.Online){StopMining("休息期間電源已拔除，已取消自動恢復");return;}
    if(phaseTime.Elapsed+unifiedRestCarry<TimeSpan.FromMinutes(config.RestMinutes))return;
    try{StartMining();}
    catch(Exception ex){StopMining("休息結束，無法自動恢復："+ex.Message,config.Sync&&(DateTime.UtcNow-lastNas).TotalSeconds>30);}
   }else if(config.ScheduledRest&&miner!=null&&phaseTime.IsRunning&&(phaseTime.Elapsed+reconnectElapsed)>=TimeSpan.FromHours((double)config.MiningHours)){
    if(!StopMiner()){phaseTime.Reset();return;}
    resting=true;unifiedRestCarry=TimeSpan.Zero;phaseTime.Restart();reason="定時休息中，結束後將檢查啟動條件";
   }
  }
  string RestStatus(){
   if(resting)return "定時休息中 · 剩餘 "+TimeSpan.FromSeconds(RestSeconds()).ToString("g");
   if(miner==null)return "已停止";
   return "執行中 · PID "+miner.Id+" · "+(int)(DateTime.UtcNow-started).TotalSeconds+" 秒";
  }
  int RestSeconds(){return Math.Max(0,(int)Math.Ceiling((TimeSpan.FromMinutes(config.RestMinutes)-phaseTime.Elapsed-unifiedRestCarry).TotalSeconds));}
  void SaveRemoteSchedule(Dictionary<string,object> settings){
   if(miner!=null||resting)throw new Exception("請先停止挖礦，再修改休息設定。");
   object enabled=settings["enabled"];
   decimal hours=ReadScheduleNumber(settings["hours"]),minutes=ReadScheduleNumber(settings["minutes"]);
   if(!(enabled is bool)||hours<miningHours.Minimum||hours>miningHours.Maximum||hours!=Math.Round(hours,1)||
    minutes<restMinutes.Minimum||minutes>restMinutes.Maximum||minutes!=Math.Truncate(minutes))
    throw new Exception("定時休息設定超出範圍。");
   var updated=json.Deserialize<Config>(json.Serialize(config));
   updated.ScheduledRest=(bool)enabled;
   updated.MiningHours=hours;
   updated.RestMinutes=(int)minutes;
   string path=Path.Combine(data,"settings.json"),temporary=Path.Combine(data,"settings-"+Guid.NewGuid().ToString("N")+".tmp");
   try{
    File.WriteAllText(temporary,json.Serialize(updated),new UTF8Encoding(false));
    if(File.Exists(path))File.Replace(temporary,path,null);else File.Move(temporary,path);
   }finally{if(File.Exists(temporary))File.Delete(temporary);}
   config=updated;
   scheduledRest.Checked=updated.ScheduledRest;miningHours.Value=hours;restMinutes.Value=minutes;
   notice.Text="已儲存網頁送出的定時休息設定。";
  }
  static decimal ReadScheduleNumber(object value){
   if(!(value is int||value is long||value is decimal||value is double))throw new Exception("定時休息數值格式不符。");
   return Convert.ToDecimal(value);
  }
  void SetPower(int target){if(!powerSupported)throw new Exception("驅動不提供可調功率上限（N/A）。");if(target<65||target>115||target<minPower||target>maxPower)throw new Exception("目標超出本程式或驅動允許的功率範圍。");Run(Nvidia,"--id=0 --power-limit="+target);SampleGpu();if(!limit.HasValue||Math.Abs(limit.Value-target)>0.5)throw new Exception("驅動未確認目標功率已套用。");notice.Text="已確認 GPU 功率上限："+target+" W";}
  async Task TickAsync(){if(sampling||closing||unifiedPreview)return;sampling=true;try{
   try{await Task.Run(()=>SampleGpu());}catch{temperature=watts=limit=minPower=maxPower=usage=null;powerSupported=false;gpuName="無法讀取 NVIDIA GPU";}
   if(closing)return;if(miner!=null){if(miner.HasExited){if(updateTrial&&(DateTime.UtcNow-started).TotalSeconds<120)Unified.MinerRuntime.Rollback();miner.Dispose();miner=null;ReleaseMiningPower();reason="礦工程序已結束";networkPaused=wanted;nextRecovery=DateTime.UtcNow.AddSeconds(30);Unified.Audit.Event("mining","network_wait","process_exit");}else if(!temperature.HasValue||temperature>=85)StopMining("溫度過高或溫度監控中斷，已停止");else if(SystemInformation.PowerStatus.PowerLineStatus!=PowerLineStatus.Online)StopMining("電源已拔除，已停止");else if(config.Sync&&(DateTime.UtcNow-lastNas).TotalSeconds>30)StopMining("NAS 失聯，等待連線後自動恢復",true);}
   UpdateRestSchedule();
   mining.Text="挖礦狀態："+RestStatus()+"\n"+reason+"\n熄屏持續運算："+(miningPower==null?"未啟用（未挖礦）":resting?"休息期間保持系統喚醒；允許螢幕關閉":"已提出系統與執行電源請求；允許螢幕關閉");
   gpuText.Text=gpuName+" · "+Show(temperature,"°C")+" · "+Show(watts," W")+" · 使用率 "+Show(usage,"%")+"\n功率上限："+Show(limit," W")+(powerSupported?"":"（驅動未提供調整介面）");powerApply.Enabled=powerSupported;power.Enabled=powerSupported;
   telemetry=new Dictionary<string,object>{{"running",miner!=null},{"pid",miner==null?(object)null:miner.Id},{"gpu",gpuName},{"temperature",temperature},{"watts",watts},{"powerLimit",limit},{"minPower",minPower},{"maxPower",maxPower},{"usage",usage},{"powerSupported",powerSupported},{"onAC",SystemInformation.PowerStatus.PowerLineStatus==PowerLineStatus.Online},{"batteryPercent",Math.Round(SystemInformation.PowerStatus.BatteryLifePercent*100)},{"configured",config.Hash!=""&&Rules.Configured(config)}};
   telemetry["schedule"]=new{enabled=config.ScheduledRest,hours=config.MiningHours,minutes=config.RestMinutes};
   telemetry["resting"]=resting;
   telemetry["restSeconds"]=resting?(int?)RestSeconds():null;
   if(config.Sync){try{var payload=new Dictionary<string,object>{{"status",telemetry},{"lastCommandId",lastCommandId},{"lastResult",lastResult}};string response=await Task.Run(()=>Poll(payload));if(closing)return;var result=json.Deserialize<Dictionary<string,object>>(response);lastNas=DateTime.UtcNow;nasText.Text="NAS：已連線（簽章驗證成功）";if(result.ContainsKey("command")&&result["command"]!=null)Remote((Dictionary<string,object>)result["command"]);}catch(Exception ex){if(!closing)nasText.Text="NAS：未連線 · "+Rules.NasError(ex)+(string.IsNullOrEmpty(tlsDetails)?"":" · "+tlsDetails);var web=ex as WebException;if(web!=null&&web.Response!=null)web.Response.Close();}}
   else nasText.Text="NAS：同步未啟用，目前僅供本機操作";
   if(wanted&&networkPaused&&!resting&&miner==null&&DateTime.UtcNow>=nextRecovery&&temperature.HasValue&&temperature<80&&SystemInformation.PowerStatus.PowerLineStatus==PowerLineStatus.Online&&(!config.Sync||(DateTime.UtcNow-lastNas).TotalSeconds<20)){
    nextRecovery=DateTime.UtcNow.AddSeconds(30);try{StartMining();Unified.Audit.Event("mining","running","recovered");}catch{reason="等待安全條件與 NAS 連線恢復後重試";}
   }
   Unified.Audit.Status("mining",UnifiedState);
   Unified.Audit.Status("gpu",!temperature.HasValue?"unavailable":temperature>=85?"hot":"available");
  }finally{sampling=false;}}
  static string Show(double? n,string unit){return n.HasValue?n.Value.ToString("0.0",System.Globalization.CultureInfo.InvariantCulture)+unit:"N/A";}
  string Poll(Dictionary<string,object> payload){const string path="/_taya/mining/agent/poll";long at=(long)(DateTime.UtcNow-new DateTime(1970,1,1)).TotalMilliseconds;string nonce=Guid.NewGuid().ToString(),data64=Convert.ToBase64String(Encoding.UTF8.GetBytes(json.Serialize(payload)));byte[] signature=rsa.SignData(Encoding.UTF8.GetBytes(path+"\n"+at+"\n"+nonce+"\n"+data64),CryptoConfig.MapNameToOID("SHA256"));var body=Encoding.UTF8.GetBytes(json.Serialize(new{at=at,nonce=nonce,payload=data64,signature=Convert.ToBase64String(signature)}));tlsDetails="";var req=(HttpWebRequest)WebRequest.Create(new Uri(Rules.Gateway(config.Gateway),path));req.ServerCertificateValidationCallback=(sender,certificate,chain,errors)=>{
 if(errors==SslPolicyErrors.None)return true;
 string details=errors.ToString();
 if(chain!=null&&chain.ChainStatus!=null)details+=" / "+string.Join(",",chain.ChainStatus.Select(s=>s.Status.ToString()).Distinct().ToArray());
 tlsDetails=details;return false;
};req.Method="POST";req.ContentType="application/json";req.AllowAutoRedirect=false;req.Timeout=8000;req.ReadWriteTimeout=8000;req.ContentLength=body.Length;using(var stream=req.GetRequestStream())stream.Write(body,0,body.Length);using(var res=(HttpWebResponse)req.GetResponse()){if(res.StatusCode!=HttpStatusCode.OK)throw new Exception("NAS unavailable");using(var reader=new StreamReader(res.GetResponseStream())){char[] chars=new char[8193];int count=0,n;while(count<chars.Length&&(n=reader.Read(chars,count,chars.Length-count))>0)count+=n;if(count>8192)throw new Exception("NAS response too large");return new string(chars,0,count);}}}
  void Remote(Dictionary<string,object> command){string id=Convert.ToString(command["id"]);if(id==lastCommandId)return;lastCommandId=id;try{string action=Convert.ToString(command["action"]);if(action=="start")StartMining();else if(action=="stop"){StopMining("NAS 遠端停止");if(miner!=null)throw new Exception("無法確認礦工已停止");}else if(action=="power"){int target=Convert.ToInt32(command["watts"]);SetPower(target);}else if(action=="schedule")SaveRemoteSchedule((Dictionary<string,object>)command["settings"]);else throw new Exception("不支援的操作");lastResult=new{ok=true};}catch(Exception e){lastResult=new{ok=false,error=e.Message};}}
 }
 static class Tests {
  public static void Run(){
   if(Rules.Wallet("0x123")||Rules.Wallet("prl1;cmd")||!Rules.Wallet("prl1"+new string('a',40)))throw new Exception("wallet rules");
   if(!Rules.Pool("sg.pearl.herominers.com:1200")||!Rules.Pool("pool.pearlhash.xyz:9000")||!Rules.Pool("prl-hk.kryptex.network:7048")||!Rules.Pool("custom.example:1200")||Rules.Pool("pearl.herominers.com:1200 --exec"))throw new Exception("pool rules");
   if(!Rules.Worker("taya-laptop_1")||Rules.Worker("a --help")||Rules.Worker(""))throw new Exception("worker rules");
   if(new Config().Pool!="pool.pearlhash.xyz:9000"||Rules.NormalizePool("pearl.herominers.com:1200")!="pool.pearlhash.xyz:9000")throw new Exception("regional pool default and migration");
   var mine=new Config{Wallet="prl1"+new string('a',40),Worker="mine_1"};var args=Rules.Arguments(mine);if(!args.Contains("--user "+mine.Wallet+".mine_1")||args.Contains("prl1p50ltku")||args.Contains("donate"))throw new Exception("user-only payout arguments");
   foreach(var u in new[]{"http://example.com","https://user:pass@example.com","https://example.com/api","https://example.com/?token=x"}){bool rejected=false;try{Rules.Gateway(u);}catch{rejected=true;}if(!rejected)throw new Exception("gateway rules");}
   Rules.Gateway("https://example.com:18443"); if(new Config().Gateway!="https://monitor.example.com"||!Rules.NasError(new WebException("",WebExceptionStatus.NameResolutionFailure)).Contains("DNS")||!Rules.NasError(new WebException("",WebExceptionStatus.TrustFailure)).Contains("TrustFailure"))throw new Exception("NAS default and diagnostics");
   using(var rsa=new RSACryptoServiceProvider(2048)){rsa.PersistKeyInCsp=false;var data=Encoding.UTF8.GetBytes("test");var sig=rsa.SignData(data,CryptoConfig.MapNameToOID("SHA256"));if(!rsa.VerifyData(data,CryptoConfig.MapNameToOID("SHA256"),sig))throw new Exception("signing");}
   mine.Pool="prl-hk.kryptex.network:7048";if(!Rules.Arguments(mine).Contains(mine.Wallet+"/mine_1"))throw new Exception("Kryptex worker format");
   mine.Pool="pearl.f2pool.com:5500";mine.PoolUser="account.worker";mine.Wallet="";if(!Rules.Configured(mine)||!Rules.Arguments(mine).Contains("--user account.worker"))throw new Exception("account pool mode");
   foreach(var bad in new[]{"host:0","host:65536","host:12 --exec","host:12/path","user@host:12","host:12;cmd","host:12?token=x"})if(Rules.Pool(bad))throw new Exception("unsafe pool endpoint");
   foreach(var bad in new[]{"a --exec","a;cmd","a\"","a\\b",""})if(Rules.PoolLogin(bad))throw new Exception("unsafe pool login");
   mine.Pool="pool.pearlhash.xyz:9000";mine.PoolUser="prl1"+new string('a',40)+"@nock="+new string('K',56);
   if(!Rules.Configured(mine)||!Rules.Arguments(mine).Contains("--user "+mine.PoolUser+" --pass x"))throw new Exception("NOCK login must be passed unchanged");
   if(Rules.PoolLogin(mine.PoolUser,"evilpearlhash.xyz:9000")||Rules.PoolLogin(mine.PoolUser,"custom.example:9000"))throw new Exception("NOCK login pool isolation");
   foreach(var suffix in new[]{" --exec","\n",".worker","@nock=extra"})if(Rules.PoolLogin(mine.PoolUser+suffix,mine.Pool))throw new Exception("unsafe NOCK login");
   if(Rules.PoolLogin(mine.PoolUser.Replace("@nock=","@nock-"),mine.Pool)||Rules.PoolLogin(mine.PoolUser.Replace("KKKK","0000"),mine.Pool))throw new Exception("NOCK delimiter and base58 checks");
   Console.WriteLine("PASS: custom pool endpoints, account login, argument validation, NAS default and diagnostics, RSA signing. No miner launched.");
  }
 }
}



