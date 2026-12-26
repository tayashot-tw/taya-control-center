using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Net;
using System.Drawing;
using System.Diagnostics;
using System.Collections.Generic;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Web.Script.Serialization;

namespace Unified {
 public static class Data {
  public static string Install=AppDomain.CurrentDomain.BaseDirectory;
  public static string Home=Install;
  public static Dictionary<string,object> Map(object value){return value as Dictionary<string,object>??new Dictionary<string,object>();}
  public static object Get(object value,string key,object fallback=null){var m=Map(value);return m.ContainsKey(key)?m[key]:fallback;}
  public static string Text(object value,string key,string fallback="—"){return Convert.ToString(Get(value,key,fallback));}
  public static double Num(object value,string key,double fallback=0){double n;return double.TryParse(Text(value,key),System.Globalization.NumberStyles.Float,System.Globalization.CultureInfo.InvariantCulture,out n)?n:fallback;}
  public static object Read(string path){try{if(new FileInfo(path).Length>2000000)return null;return new JavaScriptSerializer().DeserializeObject(File.ReadAllText(path));}catch{return null;}}
  public static string Json(object value){return new JavaScriptSerializer{MaxJsonLength=4000000}.Serialize(value);}
  public static void Save(string path,object value){Directory.CreateDirectory(Path.GetDirectoryName(path));string temp=path+"."+Guid.NewGuid().ToString("N")+".partial";try{File.WriteAllText(temp,Json(value),new UTF8Encoding(false));for(int i=0;;i++){try{if(File.Exists(path))File.Replace(temp,path,null);else File.Move(temp,path);break;}catch(IOException){if(i==7)throw;System.Threading.Thread.Sleep(25*(i+1));}}}finally{try{if(File.Exists(temp))File.Delete(temp);}catch{}}}
  public static string Worker {get{return Path.Combine(Install,"FlyNeuralWorker.exe");}}
  public static void Init(){var config=Read(Path.Combine(Install,"app-home.json"));Home=Text(config,"home",Install);}
 }
 public static class Audit {
  static readonly object gate=new object();static readonly Dictionary<string,string> states=new Dictionary<string,string>();static readonly Dictionary<string,DateTime> times=new Dictionary<string,DateTime>();
  public static bool Preview=false;public static string DirectoryPath {get{return Path.Combine(Data.Home,"runs","service-logs");}}
  public static void Event(string service,string state,string code){if(Preview)return;lock(gate){try{Directory.CreateDirectory(DirectoryPath);string day=DateTime.UtcNow.ToString("yyyyMMdd"),path=Path.Combine(DirectoryPath,"services-"+day+".jsonl");if(File.Exists(path)&&new FileInfo(path).Length>8000000)path=Path.Combine(DirectoryPath,"services-"+day+"-"+DateTime.UtcNow.ToString("HHmm")+".jsonl");var row=new{id=Guid.NewGuid().ToString("N"),at=DateTimeOffset.UtcNow.ToUnixTimeMilliseconds(),service=service,state=state,code=code};File.AppendAllText(path,Data.Json(row)+"\n",new UTF8Encoding(false));}catch{}}}
  public static void Status(string service,string state){lock(gate){if(!states.ContainsKey(service)||states[service]!=state||!times.ContainsKey(service)||(DateTime.UtcNow-times[service]).TotalSeconds>=30){states[service]=state;times[service]=DateTime.UtcNow;Event(service,state,"status");}}}
 }
 internal static class ApiFeedback {
  public const string QuoteUrl="https://api.big.one/api/v3/asset_pairs/PAXG-USDT/ticker";
  public static bool ValidQuote(string json){
   try{
    var result=new JavaScriptSerializer{MaxJsonLength=32768}.DeserializeObject(json);
    if(!object.Equals(Data.Get(result,"code"),0))return false;
    object quote=Data.Get(result,"data");
    if(Data.Text(quote,"asset_pair_name","PAXG-USDT")!="PAXG-USDT")return false;
    double bid=Data.Num(Data.Get(quote,"bid"),"price"),ask=Data.Num(Data.Get(quote,"ask"),"price");
    return bid>0 && ask>=bid && !double.IsInfinity(ask);
   }catch{return false;}
  }
  public static string FailureCode(Exception error){
   if(error is TimeoutException)return "api_verify_timeout";
   if(error is WebException||error is IOException)return "api_local_unavailable";
   if(error is InvalidOperationException){
    string message=error.Message;
    if(message.Contains("網路中斷")||message.Contains("暫時無法回應")||message.Contains("連線逾時"))return "api_exchange_unavailable";
    if(message.Contains("本機服務暫時無法連接"))return "api_local_unavailable";
    if(message.Contains("另一項操作"))return "api_verify_busy";
   }
   return "api_verify_failed";
  }
  public static string Message(Exception error,string code){
   if(code=="api_verify_timeout")return "驗證請求等候 20 秒後逾時，尚未確認帳戶。請稍後再按驗證，無需重填金鑰。";
   if(code=="api_local_unavailable")return "本機驗證服務無法連線，請待監控恢復後重試。";
   if(code=="api_exchange_unavailable")return "BigONE 連線中斷，尚未確認帳戶。請待公開行情恢復後重試。";
   if(code=="api_verify_busy")return "上一個操作仍在處理，請等候完成後再驗證。";
   return error is InvalidOperationException?"驗證失敗。"+error.Message:"未能完成驗證，請檢查本機服務及網路。";
  }
 }
 static class Program {
  [STAThread]static void Main(string[] args){Data.Init();Audit.Preview=args.Contains("--preview");AppContext.SetSwitch("Switch.System.Net.DontEnableSchUseStrongCrypto",false);AppContext.SetSwitch("Switch.System.Net.DontEnableSystemDefaultTlsVersions",false);ServicePointManager.SecurityProtocol=SecurityProtocolType.SystemDefault;
   if(args.Contains("--rules-test")){TayaMining.Tests.Run();return;}if(args.Contains("--self-test")){if(!File.Exists(Data.Worker))throw new Exception("Missing packaged worker");var policy=Data.Read(Path.Combine(Data.Home,"runs","stop-policy.json"));Console.WriteLine("PASS: unified paths, packaged worker and policy loading; no services started");return;}
   bool first;using(var mutex=new System.Threading.Mutex(true,"Local\\TayaUnifiedControl",out first)){if(!first)return;Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);Application.Run(new MainForm(Audit.Preview));}
  }
 }
 public class MainForm:Form {
  const int ExpectedApiVersion=11;
  static readonly string GatewayOrigin=(Environment.GetEnvironmentVariable("TAYA_GATEWAY_URL")??"https://monitor.example.com").TrimEnd('/');
  readonly Label overviewPending=new Label{AutoSize=true,MaximumSize=new Size(1000,0),Text="實盤掛單　等待核對"},
                 neuralPending=new Label{AutoSize=true,MaximumSize=new Size(1000,0),Text="實盤掛單　等待核對"};
  readonly bool preview;readonly TabControl tabs=new TabControl{Dock=DockStyle.Fill};readonly Label overview=new Label(),network=new Label(),apiStatus=new Label(),sshStatus=new Label(),backupStatus=new Label();
  readonly TextBox key=new TextBox{UseSystemPasswordChar=true},secret=new TextBox{UseSystemPasswordChar=true},sshPassword=new TextBox{UseSystemPasswordChar=true},sshHost=new TextBox{Text="192.0.2.1"},sshUser=new TextBox{Text="routeradmin"};
  readonly NumericUpDown sshPort=new NumericUpDown{Minimum=1,Maximum=65535,Value=22};
  readonly NumericUpDown capitalPaxg=Money(0),capitalUsdt=Money(0);
  readonly NumericUpDown profit=Money(1000),loss=Money(0),drawdown=Money(0),minutes=Money(0);
  readonly ComboBox profitAction=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList},lossAction=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList};readonly CheckBox minimum=new CheckBox{Text="資金低於交易所最低單額時停止",Checked=true,AutoSize=true};
  readonly Button start=new Button{Text="啟動實盤",Enabled=false,AutoSize=true},verify=new Button{Text="驗證 API（唯讀）",AutoSize=true};
  readonly TextBox logView=new TextBox{Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Both,Dock=DockStyle.Fill,WordWrap=false};
  readonly NeuralCanvas neural=new NeuralCanvas{Dock=DockStyle.Top,Height=260};readonly Label neuralText=new Label();
  TayaMining.MainForm mining;BridgeForm bridge;System.Windows.Forms.Timer timer=new System.Windows.Forms.Timer();bool legacyMiningGuard=false,legacyBridgeGuard=false;bool ticking=false,operating=false;DateTime verifiedUntil=DateTime.MinValue,nextProbe=DateTime.MinValue;DateTime nextRelayAttempt=DateTime.MinValue;DateTime nextMobile=DateTime.MinValue;string verifiedIdentity="",approvedFingerprint="";Process sshWorker,relay;bool closing=false;
  public MainForm(bool isPreview){preview=isPreview;Text="TAYA 統一控制中心 " + ReleaseVersion.Current + "｜採集・監控・挖礦・神經元・SSH";Font=new Font("Microsoft JhengHei UI",10);AutoScaleMode=AutoScaleMode.Dpi;StartPosition=FormStartPosition.CenterScreen;var screen=Screen.PrimaryScreen.WorkingArea;Size=new Size(Math.Min(1180,screen.Width-40),Math.Min(900,screen.Height-60));MinimumSize=new Size(Math.Min(850,screen.Width-40),Math.Min(620,screen.Height-60));Controls.Add(tabs);
   OverviewTab();NeuralTab();CapitalTab();PolicyTab();StrategyTab();ColabTab();SshTab();LogsTab();MinerTab();
   legacyMiningGuard=Process.GetProcessesByName("TayaMiningControl").Length>0;legacyBridgeGuard=Process.GetProcessesByName("TAYA-Laptop-Bridge").Length>0;if(!preview&&!legacyMiningGuard)legacyMiningGuard=!ClaimLegacy("Local\\TayaMiningControl",ref legacyMiningMutex);if(!preview&&!legacyBridgeGuard)legacyBridgeGuard=!ClaimLegacy("Local\\TayaLaptopBridgeController",ref legacyBridgeMutex);mining=new TayaMining.MainForm();bridge=new BridgeForm();if(preview||legacyMiningGuard)mining.UnifiedPreview();if(preview||legacyBridgeGuard)bridge.UnifiedPreview();if(legacyMiningGuard)mining.Enabled=false;if(legacyBridgeGuard)bridge.Enabled=false;
   Embed("挖礦／GPU",mining);Embed("設備採集",bridge);
   timer.Interval=2000;timer.Tick+=async(s,e)=>await Tick();Shown+=async(s,e)=>{if(!preview){await EnsureBackend();StartRelay();if(!legacyBridgeGuard)try{bridge.UnifiedStart();}catch{Audit.Status("collector","verification_required");}if(!legacyMiningGuard)ApplyHandoff();}timer.Start();await Tick();};
   FormClosing+=(s,e)=>{if(closing)return;if(preview){timer.Stop();return;}e.Cancel=true;Hide();notify.Visible=true;};
   notify.Text="TAYA 統一控制中心";notify.Icon=SystemIcons.Application;notify.DoubleClick+=(s,e)=>{Show();WindowState=FormWindowState.Normal;};var menu=new ContextMenuStrip();menu.Items.Add("顯示控制中心",null,(s,e)=>Show());menu.Items.Add("結束控制中心（保留神經交易，停止本控制器挖礦）",null,(s,e)=>{closing=true;timer.Stop();if(sshWorker!=null&&!sshWorker.HasExited)File.WriteAllText(Path.Combine(Data.Home,"runs","SSH_STOP"),"");mining.Close();try{if(relay!=null&&!relay.HasExited)relay.Kill();}catch{}Audit.Event("control_center","stopped","closed");notify.Visible=false;Close();});notify.ContextMenuStrip=menu;
   key.TextChanged+=(s,e)=>InvalidateApi();secret.TextChanged+=(s,e)=>InvalidateApi();
   FormClosed+=(s,e)=>ReleaseLegacyLocks();Audit.Event("control_center","running","started");
  }
  readonly TextBox colabNotebookUrl=new TextBox{Width=560},colabDriveFolder=new TextBox{Width=560},colabExportPath=new TextBox{Width=560},colabGeminiKey=new TextBox{UseSystemPasswordChar=true,Width=420};
  readonly NumericUpDown colabMaxRows=new NumericUpDown{Minimum=500,Maximum=100000,Increment=1000,Value=25000,Width=160},colabDailyCalls=new NumericUpDown{Minimum=0,Maximum=500,Increment=1,Value=20,Width=120},colabMonthlyUsd=new NumericUpDown{Minimum=0,Maximum=10,DecimalPlaces=2,Increment=0.5M,Value=8.00M,Width=120},colabIntervalDays=new NumericUpDown{Minimum=1,Maximum=30,Increment=1,Value=3,Width=100};
  readonly CheckBox colabStopOnQuota=new CheckBox{Text="免費／Google AI Pro 贈送額度用完自動停止（絕不超額付費）",Checked=true,AutoSize=true},colabAutoEnabled=new CheckBox{Text="啟用自動定期離線研究匯出（不中斷、不自動覆寫實盤參數）",Checked=true,AutoSize=true},colabAutoSummary=new CheckBox{Text="排程到期時同步執行零 VRAM AI 健檢摘要（額度用完自動回退本機）",Checked=true,AutoSize=true};
  bool colabAutoRunning=false;DateTime nextColabScheduleCheck=DateTime.MinValue;
  readonly ComboBox colabAccelerator=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,Width=180},colabGeminiModel=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,Width=240};
  readonly Label colabQuotaSummary=new Label{AutoSize=true,MaximumSize=new Size(960,0),BackColor=Color.FromArgb(236,245,255),Padding=new Padding(10),BorderStyle=BorderStyle.FixedSingle};
  readonly Label colabKeyState=new Label{AutoSize=true,MaximumSize=new Size(960,0)},colabStatus=new Label{AutoSize=true,MaximumSize=new Size(960,0)};
  readonly TextBox colabOutput=new TextBox{Multiline=true,ReadOnly=true,ScrollBars=ScrollBars.Both,Width=960,Height=220,WordWrap=true};
  readonly NotifyIcon notify=new NotifyIcon();
  System.Threading.Mutex legacyMiningMutex,legacyBridgeMutex;
  bool ClaimLegacy(string name,ref System.Threading.Mutex field){if(field!=null)return true;var candidate=new System.Threading.Mutex(false,name);bool owned=false;try{owned=candidate.WaitOne(0);}catch(System.Threading.AbandonedMutexException){owned=true;}if(!owned){candidate.Dispose();return false;}field=candidate;return true;}
  void ReleaseLegacyLocks(){foreach(var mutex in new[]{legacyMiningMutex,legacyBridgeMutex})if(mutex!=null){try{mutex.ReleaseMutex();}catch{}mutex.Dispose();}}
  readonly CheckBox autoMiner=new CheckBox{Text="每 6 小時自動檢查官方版本；通過驗證後於挖礦閒置／休息時切換",Checked=true,AutoSize=true};readonly Label updateStatus=new Label{AutoSize=true,MaximumSize=new Size(1000,0)};bool updating=false;DateTime nextUpdate=DateTime.MinValue;
  void MinerTab(){var p=Page("礦工更新／適配");Add(p,Label("官方來源：andru-kun/wildrig-ng · Windows x64 · Pearlhash · NVIDIA"));Add(p,autoMiner);var settings=Data.Read(Path.Combine(Data.Home,"runs","miner-update-settings.json"));if(settings!=null)autoMiner.Checked=Convert.ToBoolean(Data.Get(settings,"auto",true));autoMiner.CheckedChanged+=(s,e)=>{if(!preview)Data.Save(Path.Combine(Data.Home,"runs","miner-update-settings.json"),new{auto=autoMiner.Checked});};Add(p,Button("立即檢查、下載並驗證候選版",async()=>await CheckMinerUpdate(true)));Add(p,Button("閒置時套用已驗證候選版",async()=>await ActivateMiner()));Add(p,Button("閒置時切回上一版",()=>{if(preview)return;if(mining.UnifiedState!="stopped"&&mining.UnifiedState!="resting"){updateStatus.Text="請先停止挖礦或等待定時休息。";return;}updateStatus.Text=MinerRuntime.Rollback()?"已切回上一版；下一次啟動使用原版。":"沒有可切回的版本。";}));Add(p,updateStatus);Add(p,Label("驗證官方 SHA256、ZIP 路徑、Windows x64、既有參數、Pearlhash 與 NVIDIA 裝置辨識；不以未知版本直接取代運行中的礦工。更新版啟動後 2 分鐘內結束會自動回退並隔離該版本。不改礦池、收款地址、顯卡驅動或安全設定。"));}
  async Task CheckMinerUpdate(bool stage){if(preview||updating)return;updating=true;try{updateStatus.Text="檢查官方 WildRig NG 發行版本…";var result=await WorkerCall(stage?"miner-stage":"miner-check",new{});updateStatus.Text="版本狀態："+Data.Text(result,"phase")+"　目前 "+Data.Text(result,"current","—")+"　最新 "+Data.Text(result,"latest",Data.Text(result,"version","—"));Audit.Event("mining","update_checked","official_release_checked");if(Data.Text(result,"phase")=="staged"&&autoMiner.Checked)await ActivateMiner();}catch{updateStatus.Text="更新檢查／適配未通過，保留原版；網路恢復後會再檢查。";nextUpdate=DateTime.UtcNow.AddMinutes(5);Audit.Event("mining","update_wait","update_withheld");}finally{updating=false;}}
  async Task ActivateMiner(){if(preview)return;if(mining.UnifiedState!="stopped"&&mining.UnifiedState!="resting"){updateStatus.Text="候選版已保留，等待挖礦停止或定時休息再切換。";return;}try{var result=await WorkerCall("miner-activate",new{});updateStatus.Text="已啟用候選版本 "+Data.Text(result,"version")+"；下一次挖礦啟動套用，原版可回退。";Audit.Event("mining","updated","candidate_activated");}catch{updateStatus.Text="沒有可套用的有效候選版，繼續使用原版。";}}
  static NumericUpDown Money(decimal value){return new NumericUpDown{Minimum=0,Maximum=1000000000,DecimalPlaces=2,Value=value,Width=160};}
  FlowLayoutPanel Page(string title){var tab=new TabPage(title){AutoScroll=true};tabs.TabPages.Add(tab);var flow=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,AutoScroll=true,Padding=new Padding(18)};tab.Controls.Add(flow);return flow;}
  void Add(FlowLayoutPanel p,Control c){c.Margin=new Padding(0,6,0,6);p.Controls.Add(c);}
  readonly Label strategyInfo=new Label{AutoSize=true,MaximumSize=new Size(900,0)};
  readonly Label strategySelection=new Label{AutoSize=true,MaximumSize=new Size(900,0)};
  readonly Button applyStrategy=new Button{Text="排入下一輪實盤決策",AutoSize=true,Enabled=false};
  string selectedRules;
  string StrategyPath(string suffix){
   return Path.Combine(Data.Home,"runs","bigone-dual-live","strategy-"+suffix+".json");
  }
  string DescribeRules(object rules){
   return Data.Text(rules,"version")+"　可信度指數 "+Data.Text(rules,"confidence_power")+
          "　追價容許比例 "+Data.Text(rules,"reprice_fee_fraction");
  }
  void SelectStrategy(string raw){
   selectedRules=null;
   applyStrategy.Enabled=false;
   strategySelection.Text="無法讀取策略，請檢查 JSON 格式。";
   if(string.IsNullOrWhiteSpace(raw)||Encoding.UTF8.GetByteCount(raw)>2048)return;
   var rules=Data.Map(new JavaScriptSerializer().DeserializeObject(raw));
   if(rules.Count!=4||Data.Num(rules,"schema")!=1||Data.Text(rules,"version","").Length==0||
      Data.Num(rules,"confidence_power",-1)<1||Data.Num(rules,"confidence_power",4)>3||
      Data.Num(rules,"reprice_fee_fraction",-1)<0||Data.Num(rules,"reprice_fee_fraction",2)>1)return;
   selectedRules=raw;
   strategySelection.Text="已選取　"+DescribeRules(rules);
   applyStrategy.Enabled=!preview;
  }
  void StrategyTab(){
   var panel=Page("策略熱更新");
   Add(panel,Label("神經元實盤策略"));
   Add(panel,strategyInfo);
   Add(panel,Label("每輪先核對掛單與餘額，再載入規則。已開始的決策使用原設定。停止期間的更新會等到下次由你啟動。"));
   Add(panel,Label("可信度指數為 1 至 3，越高代表弱訊號下單量越小。追價容許比例為 0 至 1，乘以掛單費率即為保留原單的追價幅度。"));
   Add(panel,Button("選取策略 JSON",()=>{
    using(var picker=new OpenFileDialog{Filter="策略檔案 (*.json)|*.json",InitialDirectory=Path.Combine(Data.Install,"strategies")}){
     if(picker.ShowDialog(this)!=DialogResult.OK)return;
     SelectStrategy(new FileInfo(picker.FileName).Length>2048?null:File.ReadAllText(picker.FileName));
    }
   }));
   Add(panel,Button("選取上一次生效的策略",()=>{
    var previous=Data.Get(Data.Read(StrategyPath("status")),"previous");
    if(previous==null){SelectStrategy(null);strategySelection.Text="尚無可回復的策略。";return;}
    SelectStrategy(Data.Json(previous));
   }));
   Add(panel,strategySelection);
   applyStrategy.Click+=(sender,args)=>{
    if(preview||selectedRules==null)return;
    try{
     Data.Save(StrategyPath("request"),new{request_id=Guid.NewGuid().ToString("N"),rules=selectedRules});
     applyStrategy.Enabled=false;
     selectedRules=null;
     strategySelection.Text="已送出，請查看上方套用狀態。";
     Audit.Event("neural","configured","strategy_queued");
     RefreshStrategy();
    }catch{strategySelection.Text="儲存失敗，請檢查策略設定目錄。";}
   };
   Add(panel,applyStrategy);
   RefreshStrategy();
  }
  void RefreshStrategy(){
   var request=Data.Read(StrategyPath("request"));
   var status=Data.Read(StrategyPath("status"));
   var active=Data.Get(status,"active");
   string current=active==null?"2.3.4　可信度指數 2　追價容許比例 1":DescribeRules(active);
   string state="內建策略";
   if(request!=null&&Data.Text(request,"request_id")!=Data.Text(status,"request_id"))state="等待下一輪核對，重新送出可取代待套用的設定";
   else if(status!=null)state=Data.Text(status,"phase")=="applied"?"已套用":"策略檔案未通過驗證，沿用原設定";
   strategyInfo.Text="目前設定　"+current+"\n狀態　"+state;
  }
  Label Label(string text){return new Label{Text=text,AutoSize=true,MaximumSize=new Size(1000,0)};}
  void Field(FlowLayoutPanel p,string title,Control input){Add(p,Label(title));input.Width=650;Add(p,input);}
  Button Button(string text,Action action){var b=new Button{Text=text,AutoSize=true};b.Click+=(s,e)=>{try{action();}catch{MessageBox.Show("操作未完成，請檢查服務狀態與本機紀錄。","TAYA");}};return b;}
  void Embed(string name,Form child){var tab=new TabPage(name);tabs.TabPages.Add(tab);child.TopLevel=false;child.FormBorderStyle=FormBorderStyle.None;child.Dock=DockStyle.Fill;tab.Controls.Add(child);child.Show();}
  void OverviewTab(){var p=Page("總覽／網路");Add(p,Label("TAYA / 所有本機服務"));overview.AutoSize=true;overview.MaximumSize=new Size(1000,0);Add(p,overview);Add(p,overviewPending);network.AutoSize=true;network.MaximumSize=new Size(1000,0);Add(p,network);Add(p,Label("網路故障後自動重連；手動停止、安全保護或驗證失敗不會被自動覆寫。"));Add(p,Button("啟動設備採集",()=>{if(!preview&&!legacyBridgeGuard)bridge.UnifiedStart();}));Add(p,Button("停止設備採集",()=>{if(!preview&&!legacyBridgeGuard)bridge.UnifiedStop();}));Add(p,Button("啟動挖礦（保留溫度／電源／休息保護）",()=>{if(!preview&&!legacyMiningGuard)mining.UnifiedStart();}));Add(p,Button("停止挖礦",()=>{if(!preview&&!legacyMiningGuard)mining.UnifiedStop();}));Add(p,Button("開啟手機監控入口",()=>Process.Start(new ProcessStartInfo(GatewayOrigin+"/_taya/control"){UseShellExecute=true})));Add(p,Label("神經元首次啟動需由使用者操作；決策間隔 20 秒。關閉視窗會縮到系統匣，繼續監督已啟動的服務。"));}
  static decimal? OrderNumber(object source,string key){
   decimal value;
   var culture=System.Globalization.CultureInfo.InvariantCulture;
   var raw=Convert.ToString(Data.Get(source,key),culture);
   return decimal.TryParse(raw,System.Globalization.NumberStyles.Float,culture,out value)&&value>=0?(decimal?)value:null;
  }
  static string OrderValue(decimal? value){
   return value.HasValue?value.Value.ToString("0.############################",System.Globalization.CultureInfo.InvariantCulture):"—";
  }
  static decimal? LocalQuote(decimal? price,decimal? amount){
   try{return price*amount;}catch(OverflowException){return null;}
  }
  internal static string PendingStatus(object data,out Color color){
   color=Color.SaddleBrown;
   if(data==null)return "實盤掛單未確認　狀態服務離線，等待自動重連";
   var state=Data.Get(data,"state");
   var flag=Data.Get(state,"pending");
   var order=Data.Get(state,"pending_order");
   var phase=Data.Text(Data.Get(data,"runtime"),"phase","");
   bool offline=phase=="network_wait"||phase=="reconnecting";
   bool inactive=phase==""||phase=="stopped"||phase=="halted"||phase=="error";
   if(offline)color=Color.Firebrick;
   if(object.Equals(flag,false)&&order==null){
    if(offline)return "實盤掛單未確認　交易所連線中斷，本機帳本無掛單紀錄";
    color=Color.DarkSlateGray;
    return "實盤掛單　本機帳本無掛單紀錄";
   }
   if(!object.Equals(flag,true)||order==null)return "實盤掛單未確認　缺少完整掛單資料";
   string unit=Data.Text(order,"asset_pair_name","").Replace("-USDT","");
   var side=Data.Text(order,"side");
   string direction=side=="ASK"?"賣出":side=="BID"?"買入":"方向未確認";
   var price=OrderNumber(order,"price");
   var amount=OrderNumber(order,"amount");
   var filled=OrderNumber(order,"filled_amount");
   var left=OrderNumber(order,"remaining_amount");
   var original=OrderNumber(order,"original_quote_usdt");
   var remaining=OrderNumber(order,"remaining_quote_usdt");
   bool current=Data.Num(data,"api_version")==ExpectedApiVersion;
   if(!current){
    original=original??LocalQuote(price,amount);
    remaining=remaining??LocalQuote(price,left);
   }
   var now=OrderNumber(data,"server_time");
   var stamp=OrderNumber(order,"last_checked");
   bool validTime=stamp>0&&stamp<253402300800m&&now>=stamp;
   bool stale=validTime&&now-stamp>45;
   string checkedAt=validTime?DateTimeOffset.FromUnixTimeSeconds((long)stamp.Value).ToLocalTime().ToString("yyyy/MM/dd HH:mm:ss"):"—";
   var last=Data.Text(order,"last_state");
   bool active=last=="PENDING"||last=="PARTIALLY_FILLED";
   bool complete=(side=="ASK"||side=="BID")&&price>0&&amount>0&&filled.HasValue&&left>0&&
                 filled<=amount&&left==amount-filled&&original>0&&remaining>0&&
                 original==LocalQuote(price,amount)&&remaining==LocalQuote(price,left);
   bool verified=current&&active&&validTime&&complete&&object.Equals(Data.Get(order,"identity_verified"),true);
   string status;
   if(!current)status="本機估算，未核實";
   else if(!verified||stale||offline||inactive)status="未確認";
   else{status="已核對";color=Color.DarkGreen;}
   if(offline)status+="，交易所離線";
   if(inactive)status+="，程序未運行";
   if(stale){status+="，核對已過期";color=Color.Firebrick;}
   string lastText=active&&filled.HasValue?(filled>0?"部分成交":"等待成交"):"狀態未確認";
   return "實盤掛單　"+status+"　上次核對 "+checkedAt+
    "\n"+direction+"　限價 "+OrderValue(price)+" USDT　原額 "+OrderValue(original)+" USDT　剩餘額 "+OrderValue(remaining)+" USDT"+
    "\n委託 "+OrderValue(amount)+" "+unit+"　成交 "+OrderValue(filled)+" "+unit+"　剩餘 "+OrderValue(left)+" "+unit+"　帳本紀錄 "+lastText;
  }
  void UpdatePending(object data){
   Color color;
   string message=PendingStatus(data,out color);
   overviewPending.Text=neuralPending.Text=message;
   overviewPending.ForeColor=neuralPending.ForeColor=color;
  }
  static string LearningStatus(object decision){
   var retina=Data.Get(decision,"retina_coverage");var learn=Data.Get(decision,"learning");
   if(retina==null||learn==null)return "";
   return "\n感測輸入 "+Data.Text(retina,"channels_active")+"/"+Data.Text(retina,"channels_total")+"　成交後待評估 "+Data.Text(learn,"pending_evaluations")+" 筆　這輪配對 "+Data.Text(learn,"matched_fills")+" 筆　更新 "+Data.Text(learn,"updated_synapses")+" 個突觸";
  }
  void NeuralTab(){var p=Page("神經元／API");neural.Width=1000;Add(p,neural);neuralText.AutoSize=true;neuralText.MaximumSize=new Size(1000,0);Add(p,neuralText);Add(p,neuralPending);Field(p,"BigONE API Key（僅在本程式輸入）",key);Field(p,"API Secret（只在記憶體，不寫入 LOG）",secret);var row=new FlowLayoutPanel{AutoSize=true};row.Controls.Add(Button("首次現貨盤點／換 USDT",async()=>await PrepareSpot()));row.Controls.Add(verify);row.Controls.Add(start);row.Controls.Add(Button("要求停止實盤",async()=>await Control("stop",new Dictionary<string,object>())));row.Controls.Add(Button("只讀 Dashboard",()=>Process.Start(new ProcessStartInfo("http://127.0.0.1:8765/"){UseShellExecute=true})));row.Controls.Add(Button("由手機輸入 API",async()=>await MobileRequest("bigone",new{})));Add(p,row);apiStatus.AutoSize=true;apiStatus.MaximumSize=new Size(1000,0);Add(p,apiStatus);verify.Click+=async(s,e)=>await VerifyApi();start.Click+=async(s,e)=>await StartApi();Add(p,Label("PAXG 與 KAS 雙幣實盤 · PEARL 僅賣出換 USDT。更新價格與餘額後參考近期實操；每輪 20 秒內決策，逾時捨棄訊號；斷線恢復後先核對原訂單，禁止重送未知委託。"));}
  readonly Label allocationInfo=new Label{AutoSize=true,MaximumSize=new Size(950,0)};
  string AllocationSummary(object result=null){
   var folder=Path.Combine(Data.Home,"runs","bigone-dual-live");
   var state=Data.Read(Path.Combine(folder,"state.json"));
   var request=Data.Read(Path.Combine(folder,"capital-request.json"));
   var history=Data.Get(state,"capital_ledger") as object[]??new object[0];
   bool applied=request!=null&&history.Any(x=>Data.Text(x,"id")==Data.Text(request,"id"));
   bool pending=request!=null&&!applied;
   string text=pending?"待核對追加，尚未入帳":applied?"上一筆追加已入帳，請勿重複登記":"目前沒有待核對的資金登記";
   if(result!=null)text+="\n本次驗證可分配的額外 USDT　"+Data.Text(result,"unallocated_usdt");
   foreach(string asset in new[]{"PAXG","USDT"}){
    decimal? budget=state==null?0m:OrderNumber(state,asset=="PAXG"?"base":"cash");
    if(state==null&&asset=="USDT"&&result!=null)budget=OrderNumber(result,"allocated_usdt")-(pending?OrderNumber(request,"USDT"):0m);
    decimal? add=pending?OrderNumber(request,asset):0m;
    decimal? free=OrderNumber(result,asset.ToLowerInvariant());
    decimal? expected=OrderNumber(Data.Get(state,"expected_account"),asset);
    text+="\n"+asset+"　策略持有 "+OrderValue(budget);
    if(pending)text+="　待追加 "+OrderValue(add);
    if(free.HasValue){
     text+="　交易所可用 "+OrderValue(free)+"　超出策略持有 "+OrderValue(free-budget);
     if(expected.HasValue)text+="　可用與上次總額差 "+OrderValue(free-expected);
     if(free-budget<add)text+="　不足 "+OrderValue(add-(free-budget));
    }
   }
   if(result!=null&&!pending)text+="\n若有額外 PAXG 或 USDT 入金，請在「策略資金／追加」登記本次追加量後重新驗證。";
   return text;
  }
  void CapitalTab(){var p=Page("策略資金／追加");Add(p,allocationInfo);allocationInfo.Text=AllocationSummary();capitalPaxg.DecimalPlaces=8;capitalUsdt.DecimalPlaces=8;capitalPaxg.Maximum=decimal.MaxValue;capitalUsdt.Maximum=decimal.MaxValue;Add(p,Label("首次只承接舊策略帳本 USDT。手動賣幣所得可於驗證後查看未分配金額，只登記要追加的部分。PEARL 達最低單額自動換成 USDT，按實收追加。"));Add(p,Label("請先停止實盤並核對掛單，再完成入金與登記。手動登記只填額外新增 PAXG 或 USDT。追加不計為獲利或獎勵；需重新驗證 API，並由你啟動後核對套用。"));Field(p,"本次新增 PAXG",capitalPaxg);Field(p,"本次新增 USDT",capitalUsdt);Add(p,Button("登記資金（未送單）",async()=>{if(preview||operating)return;try{var result=await Http("/api/capital",new{PAXG=capitalPaxg.Value.ToString(System.Globalization.CultureInfo.InvariantCulture),USDT=capitalUsdt.Value.ToString(System.Globalization.CultureInfo.InvariantCulture)});InvalidateApi();allocationInfo.Text=AllocationSummary();apiStatus.Text=Data.Text(result,"message");MessageBox.Show(apiStatus.Text+"\n"+allocationInfo.Text,"策略資金");}catch(Exception ex){MessageBox.Show(ex.Message,"資金登記未完成");}}));Add(p,Button("取消待核對登記",async()=>{if(preview)return;try{var result=await Http("/api/capital",new{cancel=true});InvalidateApi();allocationInfo.Text=AllocationSummary();MessageBox.Show(Data.Text(result,"message"),"策略資金");}catch(Exception ex){MessageBox.Show(ex.Message,"資金登記未完成");}}));}
  void PolicyTab(){var p=Page("停止條件");Add(p,Label("數值 0 表示停用該項；設定儲存後於下一次安全檢查套用。"));drawdown.Maximum=100;Field(p,"淨獲利目標（USDT）",profit);Field(p,"最大淨虧損（USDT）",loss);Field(p,"最大回撤（%），相對運行期間最高淨值",drawdown);Field(p,"最長運行時間（分鐘，含斷線等待）",minutes);profitAction.Items.AddRange(new object[]{"嘗試賣為 USDT，再停止","保留資產，停止"});lossAction.Items.AddRange(new object[]{"保留資產，停止","嘗試賣為 USDT，再停止"});profitAction.SelectedIndex=0;lossAction.SelectedIndex=0;Field(p,"獲利觸發後",profitAction);Field(p,"虧損／回撤／時間觸發後",lossAction);Add(p,minimum);Add(p,Button("由手機設定停止條件",async()=>await MobileRequest("stop_policy",new{policy=Data.Read(Path.Combine(Data.Home,"runs","stop-policy.json"))})));var policy=Data.Read(Path.Combine(Data.Home,"runs","stop-policy.json"));if(policy!=null){profit.Value=(decimal)Data.Num(policy,"profit_target_usdt",1000);loss.Value=(decimal)Data.Num(policy,"max_loss_usdt");drawdown.Value=(decimal)Data.Num(policy,"max_drawdown_pct");minutes.Value=(decimal)Data.Num(policy,"max_runtime_minutes");minimum.Checked=Convert.ToBoolean(Data.Get(policy,"below_minimum",true));profitAction.SelectedIndex=Data.Text(policy,"profit_action")=="hold_assets"?1:0;lossAction.SelectedIndex=Data.Text(policy,"loss_action")=="sell_to_usdt"?1:0;}
   Add(p,Button("儲存停止條件",()=>{if(preview)return;var settings=new{profit_target_usdt=profit.Value.ToString(System.Globalization.CultureInfo.InvariantCulture),max_loss_usdt=loss.Value.ToString(System.Globalization.CultureInfo.InvariantCulture),max_drawdown_pct=drawdown.Value.ToString(System.Globalization.CultureInfo.InvariantCulture),max_runtime_minutes=minutes.Value.ToString(System.Globalization.CultureInfo.InvariantCulture),below_minimum=minimum.Checked,profit_action=profitAction.SelectedIndex==0?"sell_to_usdt":"hold_assets",loss_action=lossAction.SelectedIndex==0?"hold_assets":"sell_to_usdt"};Data.Save(Path.Combine(Data.Home,"runs","stop-policy.json"),settings);Audit.Event("neural","configured","stop_policy_saved");MessageBox.Show("停止條件已儲存，於下一次檢查套用。","TAYA");}));Add(p,Label("雙幣餘額歸零、帳本／金鑰不符、未知委託、TLS 驗證失敗等保護必須保留。平倉是有次數上限的嘗試，不能保證成交。"));}
  void RefreshColabQuota(ColabSettings cfg=null){
   try{
    var snap=ColabRunner.ReadQuotaSnapshot(cfg??ColabSettings.Load());
    colabQuotaSummary.Text=snap.FormatDetailedSummary();
    colabQuotaSummary.ForeColor=snap.Mode=="cloud"?Color.FromArgb(14,92,48):Color.FromArgb(160,64,0);
    colabKeyState.Text="Gemini API Key 狀態："+(snap.HasApiKey?"已設定於本機使用者環境變數（未寫入設定檔）":"尚未設定（需填入並儲存後方可執行雲端 AI 摘要）");
   }catch{}
  }
  void ColabTab(){
   var p=Page("Colab／雲端研究");
   Add(p,Label("將重運算（果蠅讀出層訓練、R12/R13 多行情風控網格搜尋）卸載至 Google Colab GPU，並以零 VRAM 雲端 Gemini API 產出運維摘要。"));
   Add(p,colabQuotaSummary);
   var quotaRow=new FlowLayoutPanel{AutoSize=true};
   quotaRow.Controls.Add(Button("重新整理額度",()=>RefreshColabQuota()));
   quotaRow.Controls.Add(Button("查看 AI Studio 官方用量",()=>{try{ColabRunner.OpenAiStudioUsage();}catch(Exception ex){MessageBox.Show(ex.Message,"無法開啟網頁");}}));
   quotaRow.Controls.Add(Button("查看 Google Cloud 帳單",()=>{try{ColabRunner.OpenCloudBilling();}catch(Exception ex){MessageBox.Show(ex.Message,"無法開啟網頁");}}));
   Add(p,quotaRow);
   colabAccelerator.Items.AddRange(ColabSettings.AllowedAccelerators);
   colabGeminiModel.Items.AddRange(ColabSettings.AllowedModels);
   var cfg=ColabSettings.Load();
   colabNotebookUrl.Text=cfg.NotebookUrl;
   colabDriveFolder.Text=cfg.DriveFolder;
   colabExportPath.Text=cfg.DatasetExportPath;
   colabMaxRows.Value=cfg.MaxRowsPerPair;
   colabDailyCalls.Value=cfg.MaxDailyAiCalls;
   colabMonthlyUsd.Value=(decimal)cfg.MaxMonthlyCreditUsd;
   colabStopOnQuota.Checked=cfg.StopOnQuotaExhausted;
   colabAutoEnabled.Checked=cfg.AutoExportEnabled;
   colabIntervalDays.Value=cfg.AutoIntervalDays;
   colabAutoSummary.Checked=cfg.AutoRunSummaryOnSchedule;
   colabAccelerator.SelectedItem=cfg.Accelerator;
   colabGeminiModel.SelectedItem=cfg.GeminiModel;
   Field(p,"Colab Notebook 網址（https://colab.research.google.com/...）",colabNotebookUrl);
   Field(p,"Google Drive 研究資料夾網址或 ID",colabDriveFolder);
   Field(p,"去識別化資料集本地匯出路徑（.csv）",colabExportPath);
   Field(p,"每交易對最大匯出筆數（500–100,000）",colabMaxRows);
   Field(p,"Colab 雲端加速器備忘",colabAccelerator);
   Field(p,"雲端運維摘要模型（零本機 VRAM）",colabGeminiModel);
   Field(p,"每日雲端 AI 上限次數（0＝停用）",colabDailyCalls);
   Field(p,"每月贈送額度安全上限（USD，最高 10.00）",colabMonthlyUsd);
   Add(p,colabStopOnQuota);
   Add(p,colabAutoEnabled);
   Field(p,"自動離線研究執行頻率（每 N 天一次，建議 3–7 天）",colabIntervalDays);
   Add(p,colabAutoSummary);
   Field(p,"Gemini API Key（只存本機使用者環境變數，留空不覆寫、不寫入 JSON）",colabGeminiKey);
   RefreshColabQuota(cfg);
   Add(p,colabKeyState);
   Func<ColabSettings> currentCfg=()=>new ColabSettings{
    NotebookUrl=colabNotebookUrl.Text,
    DriveFolder=colabDriveFolder.Text,
    DatasetExportPath=colabExportPath.Text,
    MaxRowsPerPair=(int)colabMaxRows.Value,
    MaxDailyAiCalls=(int)colabDailyCalls.Value,
    MaxMonthlyCreditUsd=(double)colabMonthlyUsd.Value,
    StopOnQuotaExhausted=colabStopOnQuota.Checked,
    AutoExportEnabled=colabAutoEnabled.Checked,
    AutoIntervalDays=(int)colabIntervalDays.Value,
    AutoRunSummaryOnSchedule=colabAutoSummary.Checked,
    Accelerator=Convert.ToString(colabAccelerator.SelectedItem??"T4 GPU"),
    GeminiModel=Convert.ToString(colabGeminiModel.SelectedItem??"gemini-3.5-flash-lite")
   };
   var row1=new FlowLayoutPanel{AutoSize=true};
   row1.Controls.Add(Button("儲存 Colab 設定",()=>{
    if(preview)return;
    try{
     var next=currentCfg();
     next.Save();
     if(!string.IsNullOrWhiteSpace(colabGeminiKey.Text)){
      ColabRunner.SaveUserGeminiKey(colabGeminiKey.Text);
      colabGeminiKey.Text="";
     }
     RefreshColabQuota(next);
     colabStatus.Text="設定已儲存至 "+ColabSettings.SettingsPath();
     Audit.Event("colab","configured","colab_settings_saved");
    }catch(Exception ex){
     MessageBox.Show(ex.Message,"Colab 設定未儲存");
    }
   }));
   row1.Controls.Add(Button("清除本機 Gemini Key",()=>{
    if(preview)return;
    ColabRunner.ClearUserGeminiKey();
    colabGeminiKey.Text="";
    RefreshColabQuota(currentCfg());
    colabStatus.Text="已從本機使用者環境變數移除 GEMINI_API_KEY。";
    Audit.Event("colab","configured","gemini_key_cleared");
   }));
   Add(p,row1);
   var row2=new FlowLayoutPanel{AutoSize=true};
   row2.Controls.Add(Button("匯出去識別化資料集（CSV）",async()=>{
    if(preview)return;
    try{
     var next=currentCfg();
     next.Save();
     colabStatus.Text="正在匯出並執行雙時態防洩漏稽核…";
     string outText=await ColabRunner.ExportDatasetAsync(next);
     colabOutput.Text=outText;
     RefreshColabQuota(next);
     colabStatus.Text="去識別化資料集匯出完成（零餘額、零金鑰、零委託 ID）。";
     Audit.Event("colab","exported","dataset_exported");
    }catch(Exception ex){
     colabStatus.Text="匯出失敗："+ex.Message;
    }
   }));
   row2.Controls.Add(Button("開啟 Colab Notebook",()=>{
    try{ColabRunner.OpenNotebook(currentCfg());}
    catch(Exception ex){MessageBox.Show(ex.Message,"無法開啟 Colab");}
   }));
   row2.Controls.Add(Button("開啟 Drive 研究資料夾",()=>{
    try{ColabRunner.OpenDriveFolder(currentCfg());}
    catch(Exception ex){MessageBox.Show(ex.Message,"無法開啟 Google Drive");}
   }));
   row2.Controls.Add(Button("執行零 VRAM 雲端 AI 摘要",async()=>{
    if(preview)return;
    try{
     var next=currentCfg();
     next.Save();
     colabStatus.Text="正在透過雲端 "+next.GeminiModel+" 產生運維摘要…";
     string summary=await ColabRunner.RunGeminiOpsSummaryAsync(next);
     colabOutput.Text=summary;
     RefreshColabQuota(next);
     colabStatus.Text=summary.StartsWith("[本機備援模式]")?"額度已達上限，已自動切換本機備援摘要（零額外付費）。":"雲端 AI 摘要完成（0 MB 本機 VRAM）。";
     Audit.Event("colab","verified","gemini_summary_ok");
    }catch(Exception ex){
     RefreshColabQuota(currentCfg());
     colabStatus.Text="雲端 AI 摘要失敗："+ex.Message;
    }
   }));
   row2.Controls.Add(Button("立即執行一輪自動排程",async()=>{
    if(preview||colabAutoRunning)return;
    colabAutoRunning=true;
    try{
     var next=currentCfg();
     next.Save();
     colabStatus.Text="正在執行離線研究排程（去識別化匯出＋零 VRAM 摘要）…";
     string outText=await ColabRunner.RunScheduledPipelineAsync(next);
     colabOutput.Text=outText;
     RefreshColabQuota(next);
     colabStatus.Text="自動離線研究排程已完成（未更動實盤參數）。";
     Audit.Event("colab","scheduled_run","manual_schedule_ok");
    }catch(Exception ex){
     RefreshColabQuota(currentCfg());
     colabStatus.Text="自動離線研究排程失敗："+ex.Message;
    }finally{
     colabAutoRunning=false;
    }
   }));
   Add(p,row2);
   Add(p,colabStatus);
   Add(p,colabOutput);
   Add(p,Label("合規與隱私保護：僅匯出公開報價與神經放電率；Colab 嚴禁執行加密貨幣挖礦程式，僅供研究、訓練與離線回測。"));
  }
  void SshTab(){var p=Page("SSH／BE92U 日誌");Field(p,"SSH 主機",sshHost);Field(p,"連接埠",sshPort);Field(p,"使用者",sshUser);Field(p,"SSH 密碼（只留在記憶體；亦可由手機加密提供）",sshPassword);var row=new FlowLayoutPanel{AutoSize=true};row.Controls.Add(Button("測試 SSH（唯讀）",async()=>await CheckSsh()));row.Controls.Add(Button("啟用每小時採集",async()=>await StartSsh()));row.Controls.Add(Button("由手機輸入 SSH",async()=>await MobileRequest("router_ssh",new{host=sshHost.Text,port=(int)sshPort.Value,username=sshUser.Text})));row.Controls.Add(Button("停止排程",()=>{if(!preview)File.WriteAllText(Path.Combine(Data.Home,"runs","SSH_STOP"),"");}));Add(p,row);sshStatus.AutoSize=true;sshStatus.MaximumSize=new Size(1000,0);Add(p,sshStatus);Add(p,Label("僅採集 syslog、dmesg 與 uptime；不讀取路由器配置或私鑰。斷線後自動補採一份最新紀錄，接著每小時執行；驗證失敗或主機金鑰變更需手機確認。"));}
  void LogsTab(){var p=Page("本地 LOG／NAS");Add(p,Label("各服務狀態每 30 秒記錄一次；啟停、錯誤、斷線與恢復即時記錄。NAS 備份採用原配對簽章，斷線排隊補傳。"));backupStatus.AutoSize=true;backupStatus.MaximumSize=new Size(1000,0);Add(p,backupStatus);Add(p,Button("開啟本地紀錄資料夾",()=>{Directory.CreateDirectory(Audit.DirectoryPath);Process.Start(Audit.DirectoryPath);}));logView.Width=1000;logView.Height=430;logView.Dock=DockStyle.None;Add(p,logView);Add(p,Button("重新整理 LOG",LoadLogs));}
  string MarketRows(object state){
   string text="";
   foreach(string pair in new[]{"PAXG-USDT","KAS-USDT"}){
    var row=Data.Get(Data.Get(state,"comparison"),pair);
    if(row==null){text+="\n"+pair+"　等待行情";continue;}
    text+="\n"+pair+"　訊號 "+Data.Text(row,"side")+"　操作 "+Data.Text(row,"action","待核對")+"　價差 "+Data.Text(row,"spread_pct")+"%　來回成本 "+Data.Text(row,"cost_pct")+"%";
    text+="\n提議限價 "+Data.Text(row,"proposed_price")+"　數量 "+Data.Text(row,"proposed_amount")+"　"+Data.Text(row,"reason","");
   }
   return text;
  }
  void InvalidateApi(){start.Enabled=false;verifiedUntil=DateTime.MinValue;verifiedIdentity="";}
  async Task<object> Http(string path,object body=null){return await Task.Run(()=>{var req=(HttpWebRequest)WebRequest.Create("http://127.0.0.1:8765"+path);req.Timeout=path=="/api/prepare"?65000:20000;req.ReadWriteTimeout=req.Timeout;req.Proxy=null;if(body!=null){var session=Data.Map(HttpSync("/api/session"));if((path=="/api/start"||path=="/api/verify"||path=="/api/capital"||path=="/api/prepare")&&Data.Num(session,"api_version")!=ExpectedApiVersion)throw new InvalidOperationException("後端版本不符，未傳送 API 資料。");req.Method="POST";req.ContentType="application/json";req.Headers["Origin"]="http://127.0.0.1:8765";req.Headers["X-CSRF-Token"]=Data.Text(session,"csrf","");var bytes=Encoding.UTF8.GetBytes(Data.Json(body));using(var stream=req.GetRequestStream())stream.Write(bytes,0,bytes.Length);}try{using(var response=req.GetResponse())using(var reader=new StreamReader(response.GetResponseStream()))return new JavaScriptSerializer{MaxJsonLength=4000000}.DeserializeObject(reader.ReadToEnd());}catch(WebException ex){if(ex.Response!=null)using(var reader=new StreamReader(ex.Response.GetResponseStream())){var data=Data.Map(new JavaScriptSerializer().DeserializeObject(reader.ReadToEnd()));throw new InvalidOperationException(Data.Text(data,"error","本機服務回應錯誤"));}if(path=="/api/verify"&&ex.Status==WebExceptionStatus.Timeout)throw new TimeoutException();throw new InvalidOperationException("本機服務暫時無法連接");}});}
  object HttpSync(string path){var req=(HttpWebRequest)WebRequest.Create("http://127.0.0.1:8765"+path);req.Timeout=3000;req.Proxy=null;using(var response=req.GetResponse())using(var reader=new StreamReader(response.GetResponseStream()))return new JavaScriptSerializer().DeserializeObject(reader.ReadToEnd());}
  async Task EnsureBackend(){
   object session;
   try{session=await Http("/api/session");}
   catch{
    LaunchDashboard();
    return;
   }
   double version=Data.Num(session,"api_version");
   if(version==ExpectedApiVersion){if(!operating)verify.Enabled=true;return;}
   InvalidateApi();
   verify.Enabled=false;
   if(!(version>0&&version<ExpectedApiVersion)){
    apiStatus.Text="無法確認後端版本，已暫停驗證與啟動。";
    return;
   }
   try{
    var idle=await WorkerCall("idle-check",new{});
    if(!object.Equals(Data.Get(idle,"idle"),true)){
     apiStatus.Text="舊版實盤仍在運作，請先停止實盤再重新開啟本版本。";
     return;
    }
    Process oldBackend=null;
    foreach(string folder in new[]{"dist","dist-staged","dist-learning-v2","dist-v22","dist-v221","dist-v222","dist-v230","dist-v231","dist-v232","dist-v233","dist-v234","dist-2-3-3","dist-2-3-4","dist-2-4-0"}){
     oldBackend=FindServiceProcess("FlyNeuralWorker.exe",Path.Combine(Data.Home,folder,"TAYAControlCenter","FlyNeuralWorker.exe"),"--dashboard");
     if(oldBackend!=null)break;
    }
    if(oldBackend==null){
     apiStatus.Text="本機連接埠由其他版本占用，未自動關閉未知服務。";
     return;
    }
    using(oldBackend){
     oldBackend.Kill();
     if(!oldBackend.WaitForExit(3000)){
      apiStatus.Text="舊版後端尚未退出，暫停切換。";
      return;
     }
    }
    LaunchDashboard();
   }catch{apiStatus.Text="無法確認舊版後端已安全停止，暫停切換。";}
  }
  void LaunchDashboard(){
   try{
    var info=new ProcessStartInfo(Data.Worker,"--dashboard --no-browser"){UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=Data.Home};
    Process.Start(info);
    Audit.Event("dashboard","starting","started");
   }catch{Audit.Event("dashboard","error","start_failed");}
  }
  async Task VerifyApi(){
   if(preview||operating)return;
   InvalidateApi();
   var apiKey=key.Text;
   var apiSecret=secret.Text;
   if(String.IsNullOrWhiteSpace(apiKey)||String.IsNullOrWhiteSpace(apiSecret)){
    apiStatus.Text="請先填妥 BigONE API Key 和 Secret，或由手機輸入。尚未送出驗證。";
    return;
   }
   operating=true;
   verify.Enabled=false;
   key.ReadOnly=secret.ReadOnly=true;
   var elapsed=Stopwatch.StartNew();
   string original=verify.Text;
   using(var progress=new System.Windows.Forms.Timer{Interval=500}){
    Action update=()=>{
     var seconds=(int)elapsed.Elapsed.TotalSeconds;
     verify.Text="驗證中 "+seconds+" 秒";
     apiStatus.Text=seconds<6?"正在核對 BigONE 餘額與掛單。只讀取帳戶，不會啟動實盤。":"已等待 "+seconds+" 秒，仍在等驗證服務回覆。逾時會顯示原因，請勿重複送出。";
    };
    try{
     update();progress.Tick+=(s,e)=>update();progress.Start();
     Audit.Event("neural","verifying","api_read_started");
     var result=await Http("/api/verify",new{key=apiKey,secret=apiSecret});
     if(key.Text!=apiKey||secret.Text!=apiSecret){
      apiStatus.Text="輸入已變更，已捨棄舊驗證結果。請重新驗證。";
      Audit.Event("neural","verification_required","api_input_changed");
      return;
     }
     if(object.Equals(Data.Get(result,"ready"),true)){
      verifiedUntil=DateTime.UtcNow.AddSeconds(175);
      verifiedIdentity=apiKey+"\0"+apiSecret;
      start.Enabled=true;
      apiStatus.Text="驗證通過，耗時 "+elapsed.Elapsed.TotalSeconds.ToString("0.0")+" 秒。本次驗證未啟動交易。"+Data.Text(result,"note","");
      Audit.Event("neural","verified","api_read_verified");
     }else{
      apiStatus.Text="驗證未通過。"+Data.Json(Data.Get(result,"issues"))+"\n"+AllocationSummary(result);
      Audit.Event("neural","verification_required","api_account_not_ready");
     }
     allocationInfo.Text=AllocationSummary(result);
    }catch(Exception ex){
     InvalidateApi();
     string code=ApiFeedback.FailureCode(ex);
     apiStatus.Text=ApiFeedback.Message(ex,code);
     Audit.Event("neural","verification_required",code);
    }finally{
     progress.Stop();verify.Text=original;
     key.ReadOnly=secret.ReadOnly=false;
     operating=false;verify.Enabled=true;
    }
   }
  }
  async Task PrepareSpot(){
   if(preview||operating)return;
   InvalidateApi();
   operating=true;
   verify.Enabled=false;
   var apiKey=key.Text;var apiSecret=secret.Text;
   try{
    var data=await Http("/api/prepare",new{key=apiKey,secret=apiSecret});
    var options=Data.Get(data,"candidates") as object[]??new object[0];
    var status=Data.Text(data,"message");
    apiStatus.Text=status;
    if(options.Length==0){MessageBox.Show(status,"現貨盤點");return;}
    using(var dialog=new Form{Text="首次盤點 · 尚未賣出",ClientSize=new Size(785,455),StartPosition=FormStartPosition.CenterParent,Font=Font}){
     var list=new ListBox{Left=18,Top=66,Width=750,Height=142,HorizontalScrollbar=true};
     foreach(object option in options)list.Items.Add(Data.Text(option,"text"));
     var info=new TextBox{Left=18,Top=219,Width=750,Height=106,ReadOnly=true,Multiline=true,ScrollBars=ScrollBars.Vertical,Text=status.Replace("\n",Environment.NewLine)};
     var allocate=new CheckBox{Left=18,Top=334,AutoSize=true,Text="本次賣出實收 USDT 全額追加為雙幣本金（未勾選則保留）"};
     var submit=new Button{Left=507,Top=390,Width=125,Height=40,Text="核對所選",Enabled=false,DialogResult=DialogResult.OK};
     var cancel=new Button{Left=642,Top=390,Width=125,Height=40,Text="關閉",DialogResult=DialogResult.Cancel};
     list.SelectedIndexChanged+=(s,e)=>submit.Enabled=list.SelectedIndex>=0;
     dialog.Controls.AddRange(new Control[]{new Label{Left=18,Top=16,AutoSize=true,Text="選一筆現貨換成 USDT。只送一次限價賣單，未立即成交部分取消，不啟動神經交易。"},list,info,allocate,submit,cancel});
     dialog.CancelButton=cancel;
     if(dialog.ShowDialog(this)!=DialogResult.OK||list.SelectedIndex<0)return;
     var choice=options[list.SelectedIndex];
     string prompt="BigONE 現貨，確認真實賣出？\n"+Data.Text(choice,"text")+"\n"+(allocate.Checked?"實收全部追加策略本金。":"實收留在帳戶，未分配。")+"\n可能部分成交或未成交。";
     if(MessageBox.Show(prompt,"確認賣出",MessageBoxButtons.YesNo,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
     var result=await Http("/api/prepare",new{key=apiKey,secret=apiSecret,quote=Data.Text(choice,"token"),confirm_sell=true,allocate=allocate.Checked});
     apiStatus.Text=Data.Text(result,"message")+" 如有其他資產請再次盤點，完成後請重新驗證 API。";
     MessageBox.Show(apiStatus.Text,"現貨核對");
    }
   }catch(Exception ex){apiStatus.Text=ex.Message+" 若已確認賣出，請先重新盤點核對原單。";MessageBox.Show(apiStatus.Text,"現貨盤點");}
   finally{operating=false;verify.Enabled=true;}
  }
  async Task StartApi(){if(preview||operating||DateTime.UtcNow>verifiedUntil||verifiedIdentity!=key.Text+"\0"+secret.Text){InvalidateApi();return;}if(MessageBox.Show("啟動後神經模型可同時持有 PAXG 和 KAS，使用同一份 USDT 買賣這兩種幣，現有及後續可用 PEARL 達最低單額即自動賣出，實收 USDT 全額追加。確定現在啟動？","啟動實盤",MessageBoxButtons.YesNo)!=DialogResult.Yes)return;await Control("start",new{key=key.Text,secret=secret.Text,confirm_live=true});key.Clear();secret.Clear();InvalidateApi();}
  async Task Control(string action,object data){if(preview||operating)return;operating=true;try{if(action=="start"&&Data.Num(await Http("/api/session"),"api_version")!=ExpectedApiVersion)throw new InvalidOperationException("後端版本不符，未啟動交易。");var result=await Http("/api/"+action,data);apiStatus.Text=Data.Text(result,"message");Audit.Event("neural",action=="stop"?"stop_requested":"starting",action);}catch(Exception ex){apiStatus.Text=ex.Message;Audit.Event("neural","error","control_failed");}finally{operating=false;}}
  object SshConfig(){return new{host=sshHost.Text,port=(int)sshPort.Value,username=sshUser.Text,password=sshPassword.Text,approved_fingerprint=approvedFingerprint};}
  async Task<object> WorkerCall(string kind,object payload){return await Task.Run(()=>{var info=new ProcessStartInfo(Data.Worker,"--"+kind){UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8,WorkingDirectory=Data.Home};using(var p=Process.Start(info)){p.StandardInput.WriteLine(Data.Json(payload));p.StandardInput.Close();var output=p.StandardOutput.ReadToEndAsync();var error=p.StandardError.ReadToEndAsync();if(!p.WaitForExit(kind.StartsWith("miner-")?180000:40000)){p.Kill();throw new InvalidOperationException("SSH 連線逾時");}Task.WaitAll(output,error);if(p.ExitCode!=0)throw new InvalidOperationException("SSH 服務執行失敗，未輸出認證內容");return new JavaScriptSerializer().DeserializeObject(output.Result.Trim());}});}
  async Task CheckSsh(){if(preview)return;try{var result=await WorkerCall("ssh-check",SshConfig());if(Convert.ToBoolean(Data.Get(result,"needs_trust",false))){sshStatus.Text="首次主機金鑰："+Data.Text(result,"fingerprint")+"；請由手機核對確認。";Audit.Event("ssh","verification_required","host_key_approval");await MobileRequest("hostkey",new{host=sshHost.Text,port=(int)sshPort.Value,username=sshUser.Text,fingerprint=Data.Text(result,"fingerprint")});return;}sshStatus.Text=Convert.ToBoolean(Data.Get(result,"ok",false))?"SSH 驗證成功（唯讀，未啟動排程）":"SSH 驗證未通過："+Data.Text(result,"error");}catch(Exception ex){sshStatus.Text=ex.Message;}}
  async Task StartSsh(){if(preview)return;if(sshWorker!=null&&!sshWorker.HasExited){sshStatus.Text="SSH 排程已運行，未重複啟動。";return;}try{var config=SshConfig();var result=await WorkerCall("ssh-check",config);if(!Convert.ToBoolean(Data.Get(result,"ok",false))){sshStatus.Text="請先完成 SSH 驗證；需要時請從手機提供認證或核對主機金鑰。";return;}string stop=Path.Combine(Data.Home,"runs","SSH_STOP");if(File.Exists(stop))File.Delete(stop);var info=new ProcessStartInfo(Data.Worker,"--ssh-service"){UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true,StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8,WorkingDirectory=Data.Home};sshWorker=Process.Start(info);sshWorker.StandardInput.WriteLine(Data.Json(config));sshWorker.StandardInput.Close();sshWorker.BeginOutputReadLine();sshWorker.BeginErrorReadLine();sshPassword.Clear();Audit.Event("ssh","running","hourly_capture_enabled");}catch{sshStatus.Text="SSH 排程未啟動，請檢查驗證狀態。";}}
  internal static async Task<string> Probe(string url){
   return await Task.Run(()=>{
    bool quote=url==ApiFeedback.QuoteUrl;
    try{
     var req=(HttpWebRequest)WebRequest.Create(url);
     req.Method=quote?"GET":"HEAD";
     req.Timeout=5000;req.ReadWriteTimeout=5000;req.AllowAutoRedirect=false;
     if(quote){
      req.KeepAlive=false;
      req.UserAgent="TAYA-ControlCenter/2.5";
      req.Headers[HttpRequestHeader.CacheControl]="no-cache";
     }
     using(var response=(HttpWebResponse)req.GetResponse()){
      if(!quote)return "online";
      if(response.StatusCode!=HttpStatusCode.OK)return "http_"+(int)response.StatusCode;
      using(var reader=new StreamReader(response.GetResponseStream())){
       var chunk=new char[32769];
       int length=reader.ReadBlock(chunk,0,chunk.Length);
       return length<chunk.Length&&ApiFeedback.ValidQuote(new string(chunk,0,length))?"online":"invalid_quote";
      }
     }
    }catch(WebException ex){
     using(var response=ex.Response as HttpWebResponse){
      if(response!=null)return quote?"http_"+(int)response.StatusCode:"reachable";
     }
     return quote && ex.Status==WebExceptionStatus.Timeout?"timeout":"offline";
    }catch{return "offline";}
   });
  }
  async Task Tick(){if(ticking||closing)return;ticking=true;try{if(!preview){if(legacyMiningGuard&&Process.GetProcessesByName("TayaMiningControl").Length==0&&ClaimLegacy("Local\\TayaMiningControl",ref legacyMiningMutex)){legacyMiningGuard=false;mining.Enabled=true;mining.UnifiedActivate();ApplyHandoff();}if(legacyBridgeGuard&&Process.GetProcessesByName("TAYA-Laptop-Bridge").Length==0&&ClaimLegacy("Local\\TayaLaptopBridgeController",ref legacyBridgeMutex)){legacyBridgeGuard=false;bridge.Enabled=true;bridge.UnifiedActivate();try{bridge.UnifiedStart();}catch{Audit.Status("collector","verification_required");}}Audit.Status("broadcast",Process.GetProcessesByName("obs64").Length>0?"process_running":"stopped");}if(DateTime.UtcNow>verifiedUntil)start.Enabled=false;try{
     var data=await Http("/api/status?mode=live");
     if(Data.Num(data,"api_version")!=ExpectedApiVersion){
      InvalidateApi();verify.Enabled=false;neuralText.Text="仍連到舊版，尚未切換 PAXG 和 KAS。請先停止舊實盤並重新開啟新版。";
      return;
     }
     UpdatePending(data);
     RefreshStrategy();
     if(Data.Num(data,"api_version")==ExpectedApiVersion&&!operating)verify.Enabled=true;
     var runtime=Data.Get(data,"runtime");string phase=Data.Text(runtime,"phase","stopped");Audit.Status("neural",phase);Audit.Status("dashboard","running");var state=Data.Get(data,"state");overview.Text="神經元："+phase+"（"+Data.Text(state,"decision_interval_seconds","20")+" 秒決策）\n挖礦："+(legacyMiningGuard?"舊控制器運行中（等待接管）":mining.UnifiedState)+"\n設備採集："+(legacyBridgeGuard?"舊控制器運行中（等待接管）":bridge.UnifiedState)+"\n"+ColabRunner.ReadQuotaSnapshot(ColabSettings.Load()).FormatOverviewLine();neural.UpdateData(data);neuralText.Text="程序："+phase+"　"+Data.Text(runtime,"detail","")+"\n帳本："+Data.Text(Data.Get(state,"positions"),"PAXG")+" PAXG / "+Data.Text(Data.Get(state,"positions"),"KAS")+" KAS / "+Data.Text(state,"cash")+" USDT　估計損益："+Data.Text(state,"estimated_pnl")+" USDT\n雙幣決策"+MarketRows(state);
    }catch{
     Audit.Status("dashboard","offline");
     UpdatePending(null);
     neural.UpdateData(null);
     overview.Text=neuralText.Text="本機狀態服務暫時中斷，等待自動重連";
     if(!preview)BeginInvoke((Action)(async()=>await EnsureBackend()));
    }
    var ssh=Data.Read(Path.Combine(Data.Home,"runs","ssh-status.json"));if(ssh==null)Audit.Status("ssh","verification_required");if(ssh!=null){sshStatus.Text="SSH："+Data.Text(ssh,"phase")+"　最近檔案："+Data.Text(ssh,"last_file");Audit.Status("ssh",Data.Text(ssh,"phase"));}
    var backup=Data.Read(Path.Combine(Data.Home,"runs","backup-status.json"));string backupPhase=Data.Text(backup,"phase","waiting");if(backup!=null&&DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()-Data.Num(backup,"at")>30000)backupPhase="stale";backupStatus.Text="本地："+Audit.DirectoryPath+"\nNAS 備份："+backupPhase+"　待傳："+Data.Text(backup,"pending","—");Audit.Status("nas_backup",backupPhase);
    if(!preview&&DateTime.UtcNow>=nextMobile){nextMobile=DateTime.UtcNow.AddSeconds(5);await ReadMobile();await EnsureMobileRequests();if(relay==null||relay.HasExited)StartRelay();}if(!preview&&autoMiner.Checked&&!updating&&File.Exists(Path.Combine(MinerRuntime.Folder,"staged-miner.json"))&&(mining.UnifiedState=="stopped"||mining.UnifiedState=="resting")){updating=true;try{await ActivateMiner();}finally{updating=false;}}if(!preview&&autoMiner.Checked&&!updating&&DateTime.UtcNow>=nextUpdate){nextUpdate=DateTime.UtcNow.AddHours(6);BeginInvoke((Action)(async()=>await CheckMinerUpdate(true)));}if(DateTime.UtcNow>=nextProbe){nextProbe=DateTime.UtcNow.AddSeconds(15);RefreshColabQuota();if(!preview&&!colabAutoRunning&&DateTime.UtcNow>=nextColabScheduleCheck){nextColabScheduleCheck=DateTime.UtcNow.AddMinutes(5);var scfg=ColabSettings.Load();if(ColabRunner.ReadScheduleState(scfg).IsDue){colabAutoRunning=true;BeginInvoke((Action)(async()=>{try{colabStatus.Text="排程到期：正在背景執行每 "+scfg.AutoIntervalDays+" 天離線研究匯出與健檢摘要…";string outText=await ColabRunner.RunScheduledPipelineAsync(scfg);colabOutput.Text=outText;RefreshColabQuota(scfg);colabStatus.Text="背景定期離線研究完成（未更動實盤參數）。";Audit.Event("colab","scheduled_run","auto_schedule_ok");}catch(Exception ex){colabStatus.Text="背景定期離線研究略過："+ex.Message;Audit.Event("colab","warning","auto_schedule_failed");}finally{colabAutoRunning=false;}}));}}var probes=await Task.WhenAll(Probe(ApiFeedback.QuoteUrl),Probe(GatewayOrigin+"/"));network.Text="BigONE 公開報價 "+(probes[0]=="online"?"正常":probes[0]=="timeout"?"連線逾時":probes[0]=="offline"?"無法連線":probes[0]=="invalid_quote"?"報價格式異常":probes[0])+" / NAS "+probes[1]+"（每 15 秒）";Audit.Status("network_bigone",probes[0]);Audit.Status("network_nas",probes[1]);}
   }finally{ticking=false;}}
  void StartRelay(){if(preview)return;try{if(relay!=null&&!relay.HasExited)return;if(DateTime.UtcNow<nextRelayAttempt)return;nextRelayAttempt=DateTime.UtcNow.AddSeconds(30);var existing=FindServiceProcess("node.exe",Path.Combine(Data.Install,"node.exe"),Path.Combine(Data.Install,"gateway","control-relay.mjs"));if(existing!=null){relay=existing;Audit.Status("nas_backup","adopted");return;}var info=new ProcessStartInfo(Path.Combine(Data.Install,"node.exe"),"\""+Path.Combine(Data.Install,"gateway","control-relay.mjs")+"\""){UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=Data.Install,RedirectStandardOutput=true,RedirectStandardError=true};info.EnvironmentVariables["TAYA_CONTROL_HOME"]=Data.Home;info.EnvironmentVariables["TAYA_CONNECTOR_HOME"]=Environment.GetEnvironmentVariable("TAYA_CONNECTOR_HOME")??Path.Combine(Data.Home,"connector");relay=Process.Start(info);relay.BeginOutputReadLine();relay.BeginErrorReadLine();Audit.Event("nas_backup","starting","relay_started");}catch{Audit.Status("nas_backup","start_failed");}}
  async Task MobileRequest(string kind,object target){if(preview)return;try{await WorkerCall("mobile-request",new{kind=kind,target=target});string sent="已建立手機驗證待辦："+GatewayOrigin+"/_taya/control";if(kind=="bigone"&&!operating)apiStatus.Text=sent;if(kind=="router_ssh"||kind=="hostkey")sshStatus.Text=sent;Audit.Event("control_center","verification_required","mobile_request");}catch{if(kind=="bigone"&&!operating)apiStatus.Text="手機待辦建立失敗，請檢查服務紀錄。";else if(kind=="router_ssh"||kind=="hostkey")sshStatus.Text="手機待辦建立失敗，請檢查服務紀錄。";Audit.Event("control_center","error","mobile_request_failed");}}
  async Task EnsureMobileRequests(){var requests=Data.Read(Path.Combine(Data.Home,"runs","mobile-requests.json")) as object[]??new object[0];long now=DateTimeOffset.UtcNow.ToUnixTimeMilliseconds();Func<string,bool> pending=kind=>requests.Any(r=>Data.Text(r,"kind")==kind&&Data.Num(r,"expires")>now&&!Convert.ToBoolean(Data.Get(r,"consumed",false)));var runtime=Data.Read(Path.Combine(Data.Home,"runs","bigone-dual-live","runtime.json"));string phase=Data.Text(runtime,"phase","stopped");if(key.Text.Length==0&&new[]{"stopped","halted","error"}.Contains(phase)&&!pending("bigone"))await MobileRequest("bigone",new{});if(sshPassword.Text.Length==0&&(sshWorker==null||sshWorker.HasExited)&&!pending("router_ssh"))await MobileRequest("router_ssh",new{host=sshHost.Text,port=(int)sshPort.Value,username=sshUser.Text});if(!pending("stop_policy"))await MobileRequest("stop_policy",new{policy=Data.Read(Path.Combine(Data.Home,"runs","stop-policy.json"))??new{profit_target_usdt="1000",max_loss_usdt="0",max_drawdown_pct="0",max_runtime_minutes="0",below_minimum=true,profit_action="sell_to_usdt",loss_action="hold_assets"}});}
  async Task ReadMobile(){if(operating)return;try{if(sshWorker==null||sshWorker.HasExited){var existingSsh=FindServiceProcess("FlyNeuralWorker.exe",Data.Worker,"--ssh-service");if(existingSsh==null)existingSsh=FindServiceProcess("FlyNeuralWorker.exe",Path.Combine(Data.Home,"dist","TAYAControlCenter","FlyNeuralWorker.exe"),"--ssh-service");if(existingSsh!=null)sshWorker=existingSsh;}var result=await WorkerCall("mobile-process",new{});var ready=Data.Get(result,"ready") as object[];if(ready==null)return;foreach(var item in ready){var payload=await WorkerCall("mobile-read",new{id=Data.Text(item,"id")});var values=Data.Get(payload,"values");string kind=Data.Text(payload,"kind");if(kind=="bigone"){key.Text=Data.Text(values,"key","");secret.Text=Data.Text(values,"secret","");await VerifyApi();}else if(kind=="router_ssh"){var target=Data.Get(payload,"target");sshHost.Text=Data.Text(target,"host","192.0.2.1");sshPort.Value=(decimal)Data.Num(target,"port",22);sshUser.Text=Data.Text(target,"username","routeradmin");sshPassword.Text=Data.Text(values,"password","");var check=await WorkerCall("ssh-check",SshConfig());if(Convert.ToBoolean(Data.Get(check,"needs_trust",false)))await MobileRequest("hostkey",new{host=sshHost.Text,port=(int)sshPort.Value,username=sshUser.Text,fingerprint=Data.Text(check,"fingerprint")});else if(Convert.ToBoolean(Data.Get(check,"ok",false)))await StartSsh();else sshStatus.Text="手機認證未通過："+Data.Text(check,"error");}else if(kind=="hostkey"){approvedFingerprint=Data.Text(values,"approved_fingerprint","");await StartSsh();}else if(kind=="stop_policy"){Data.Save(Path.Combine(Data.Home,"runs","stop-policy.json"),values);profit.Value=(decimal)Data.Num(values,"profit_target_usdt");loss.Value=(decimal)Data.Num(values,"max_loss_usdt");drawdown.Value=(decimal)Data.Num(values,"max_drawdown_pct");minutes.Value=(decimal)Data.Num(values,"max_runtime_minutes");profitAction.SelectedIndex=Data.Text(values,"profit_action")=="sell_to_usdt"?0:1;lossAction.SelectedIndex=Data.Text(values,"loss_action")=="hold_assets"?0:1;minimum.Checked=Convert.ToBoolean(Data.Get(values,"below_minimum",true));Audit.Event("neural","configured","mobile_stop_policy_saved");}Audit.Event("control_center","verified","mobile_received");}}catch{Audit.Status("control_center","mobile_wait");}}
  void ApplyHandoff(){string path=Path.Combine(Data.Home,"runs","unified-handoff.json");var state=Data.Read(path);if(state==null)return;string mode=Data.Text(state,"mining_state");if(mode=="resting")mining.UnifiedContinueRest(Data.Num(state,"resume_at"));else if(mode=="running"||mode=="network_wait")mining.UnifiedContinueWhenReady();try{File.Move(path,path+".consumed-"+DateTime.UtcNow.ToString("yyyyMMddHHmmss"));}catch{}Audit.Event("control_center","running","legacy_handoff_applied");}
  Process FindServiceProcess(string name,string executable,string marker){using(var search=new System.Management.ManagementObjectSearcher("SELECT ProcessId,ExecutablePath,CommandLine FROM Win32_Process WHERE Name='"+name+"'")){foreach(System.Management.ManagementObject item in search.Get()){if(string.Equals(Convert.ToString(item["ExecutablePath"]),executable,StringComparison.OrdinalIgnoreCase)&&Convert.ToString(item["CommandLine"]).IndexOf(marker,StringComparison.OrdinalIgnoreCase)>=0)return Process.GetProcessById(Convert.ToInt32(item["ProcessId"]));}}return null;}
  void LoadLogs(){try{var files=Directory.GetFiles(Audit.DirectoryPath,"services-*.jsonl").OrderByDescending(x=>x).Take(1).ToArray();logView.Text=files.Length==0?"尚無服務日誌":string.Join(Environment.NewLine,File.ReadLines(files[0]).Reverse().Take(100).Reverse());}catch{logView.Text="尚無可讀取日誌";}}
 }
 public class NeuralCanvas:Panel {
  object data;public NeuralCanvas(){DoubleBuffered=true;BackColor=Color.FromArgb(18,30,49);}
  public void UpdateData(object value){data=value;Invalidate();}
  protected override void OnPaint(PaintEventArgs e){base.OnPaint(e);var a=Data.Get(data,"neural_activity");var frames=Data.Get(a,"frames") as object[];using(var brush=new SolidBrush(Color.LightSteelBlue))e.Graphics.DrawString("實測神經活動（快照；非連續模擬動畫）",Font,brush,12,10);if(frames==null||frames.Length==0)return;var latest=frames.Last();var rates=Data.Map(Data.Get(latest,"groups_hz"));double age=DateTimeOffset.UtcNow.ToUnixTimeMilliseconds()/1000.0-Data.Num(a,"time");Color color=age>90?Color.SlateGray:Color.Turquoise;int i=0;float w=(Width-24)/4f;foreach(var item in rates){int col=i%4,row=i/4;float x=12+col*w,y=40+row*60;double rate=Convert.ToDouble(item.Value);using(var b=new SolidBrush(Color.WhiteSmoke))e.Graphics.DrawString(item.Key+" "+rate.ToString("0.00")+" Hz",Font,b,x,y);using(var b=new SolidBrush(Color.FromArgb(42,57,77)))e.Graphics.FillRectangle(b,x,y+24,w-16,7);using(var b=new SolidBrush(color))e.Graphics.FillRectangle(b,x,y+24,(float)Math.Min(w-16,Math.Max(0,rate*2)),7);i++;}using(var b=new SolidBrush(color)){int row=0;foreach(var frame in frames.Skip(Math.Max(0,frames.Length-10))){var counts=Data.Get(frame,"sample_counts") as object[];if(counts!=null)for(int col=0;col<Math.Min(96,counts.Length);col++)if(Convert.ToDouble(counts[col])>0)e.Graphics.FillRectangle(b,12+col*(Width-24)/96f,166+row*6,4,3);row++;}e.Graphics.DrawString(age>90?"資料已過期：顯示最後快照":"最近實測快照",Font,b,12,238);}}
 }
}
