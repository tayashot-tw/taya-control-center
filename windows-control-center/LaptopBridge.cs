using System;using System.IO;using System.Linq;using System.Diagnostics;using System.Drawing;using System.Management;using System.Windows.Forms;using System.Collections.Generic;
static class Program {
 [STAThread]static void Main(){bool first;using(var mutex=new System.Threading.Mutex(true,"Local\\TayaLaptopBridgeController",out first)){if(!first){MessageBox.Show("設備採集控制程式已開啟。","TAYA");return;}Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);Application.Run(new BridgeForm());}}
}
class BridgeForm:Form {
 static readonly string AgentRoot=Environment.GetEnvironmentVariable("TAYA_AGENT_ROOT")??Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"agent");
 static readonly string GatewayUrl=(Environment.GetEnvironmentVariable("TAYA_GATEWAY_URL")??"https://monitor.example.com").TrimEnd('/');
 readonly string root=AppDomain.CurrentDomain.BaseDirectory;
 bool wantAgent=false;DateTime nextRestart=DateTime.MinValue;
 public void UnifiedPreview(){timer.Stop();}
 public void UnifiedActivate(){timer.Start();}
 public void UnifiedStart(){StartAgent();}
 public void UnifiedStop(){StopAgent();}
 public string UnifiedState {get{return agentIds.Count>0?"running":"stopped";}}
 readonly Label monitor=new Label(),note=new Label();readonly TextBox log=new TextBox();readonly Timer timer=new Timer();bool working=false;Process agentProcess;DateTime lastInventory=DateTime.MinValue;List<int> agentIds=new List<int>();
 string Node{get{return Path.Combine(root,"node.exe");}}string AgentScript{get{return Path.Combine(AgentRoot,"start-windows-agent.mjs");}}
 public BridgeForm(){Text="TAYA 設備監控採集控制";Width=790;Height=600;MinimumSize=new Size(700,520);Font=new Font("Microsoft JhengHei UI",10);
  var panel=new FlowLayoutPanel{Dock=DockStyle.Fill,FlowDirection=FlowDirection.TopDown,WrapContents=false,AutoScroll=true,Padding=new Padding(18)};Controls.Add(panel);
  Add(panel,new Label{Text="TAYA / FA608PP 設備監控採集",Font=new Font(Font.FontFamily,20,FontStyle.Bold),AutoSize=true});
  Add(panel,new Label{Text="管理 FA608PP Beszel 設備監控採集連線（Armor EdgeAI 模組已移除）。啟動採集不會開始挖礦或實盤交易。",AutoSize=true,MaximumSize=new Size(710,0)});
  Add(panel,new Label{Text="FA608PP 設備監控",AutoSize=true,Font=new Font(Font,FontStyle.Bold)});Add(panel,monitor);
  var b=new FlowLayoutPanel{AutoSize=true};b.Controls.Add(Button("啟動監控採集",StartAgent));b.Controls.Add(Button("關閉監控採集",StopAgent));b.Controls.Add(Button("重新整理",()=>RefreshStatus(true)));b.Controls.Add(Button("開啟 NAS 監控頁",()=>Process.Start(new ProcessStartInfo(GatewayUrl+"/_taya/overview"){UseShellExecute=true})));Add(panel,b);
  Add(panel,new Label{Text="關閉採集不會關閉挖礦。視窗最小化時仍持續執行；關閉視窗會詢問是否停止採集。",AutoSize=true,MaximumSize=new Size(710,0)});
  Add(panel,note);log.Multiline=true;log.ReadOnly=true;log.ScrollBars=ScrollBars.Vertical;log.Width=710;log.Height=180;Add(panel,log);
  foreach(var label in new[]{monitor,note}){label.AutoSize=true;label.MaximumSize=new Size(710,0);}
  timer.Interval=3000;timer.Tick+=(s,e)=>RefreshStatus(false);timer.Start();Shown+=(s,e)=>RefreshStatus(true);
  FormClosing+=(s,e)=>{if(Inventory(AgentScript).Count==0)return;var result=MessageBox.Show("是否停止監控採集後關閉？\n選否：保留背景程序；選取消：返回控制視窗。","TAYA",MessageBoxButtons.YesNoCancel);if(result==DialogResult.Cancel){e.Cancel=true;return;}if(result==DialogResult.Yes)StopAgent();};
 }
 void Add(Control p,Control c){c.Margin=new Padding(0,5,0,5);p.Controls.Add(c);}Button Button(string text,Action action){var b=new Button{Text=text,AutoSize=true};b.Click+=(s,e)=>{if(working)return;working=true;try{action();RefreshStatus(true);}catch(Exception ex){note.Text=ex.Message;MessageBox.Show(ex.Message,"TAYA");}finally{working=false;}};return b;}
 void Write(string text){log.AppendText(DateTime.Now.ToString("HH:mm:ss")+" "+text+Environment.NewLine);if(log.TextLength>16000)log.Text=log.Text.Substring(log.TextLength-10000);}
 List<int> Inventory(params string[] scripts){var ids=new List<int>();using(var search=new ManagementObjectSearcher("SELECT ProcessId,CommandLine FROM Win32_Process WHERE Name='node.exe' OR Name='powershell.exe'")){foreach(ManagementObject item in search.Get()){string line=Convert.ToString(item["CommandLine"]);if(scripts.Any(s=>line.IndexOf(s,StringComparison.OrdinalIgnoreCase)>=0)){int id=Convert.ToInt32(item["ProcessId"]);if(id!=Process.GetCurrentProcess().Id)ids.Add(id);}}}return ids;}
 void Kill(IEnumerable<int> ids){foreach(int id in ids.Distinct())try{var p=Process.GetProcessById(id);p.Kill();if(!p.WaitForExit(5000))throw new Exception("程序尚未停止："+id);}catch(ArgumentException){} }
 void StartAgent(){wantAgent=true;if(Inventory(AgentScript).Count>0){Write("監控採集監督程序已執行，已納入監督。");return;}if(!File.Exists(AgentScript))throw new Exception("找不到原監控採集程式。");agentProcess=Process.Start(new ProcessStartInfo(Node,"\""+AgentScript+"\" --supervise"){UseShellExecute=false,CreateNoWindow=true,WorkingDirectory=AgentRoot});Write("已啟動監控採集；沿用原 LAN 位址與 NAS 公開金鑰。");Unified.Audit.Event("collector","running","started");}
 void StopAgent(){wantAgent=false;Kill(Inventory(AgentScript));string expected=Path.Combine(AgentRoot,"vendor","windows-agent","beszel-agent.exe");using(var search=new ManagementObjectSearcher("SELECT ProcessId,ExecutablePath FROM Win32_Process WHERE Name='beszel-agent.exe'")){foreach(ManagementObject item in search.Get())if(string.Equals(Convert.ToString(item["ExecutablePath"]),expected,StringComparison.OrdinalIgnoreCase))Kill(new[]{Convert.ToInt32(item["ProcessId"])});}Write("已關閉此部署的監控採集程序。");Unified.Audit.Event("collector","stopped","manual_stop");}
 void RefreshStatus(bool force){try{if(force||(DateTime.Now-lastInventory).TotalSeconds>9){agentIds=Inventory(AgentScript);lastInventory=DateTime.Now;}
  monitor.Text=agentIds.Count>0?"監控採集監督程序執行中；NAS 收取狀態請以網頁為準":"監控採集監督程序未執行（網頁可能顯示 DOWN）";
  Unified.Audit.Status("collector",agentIds.Count>0?"running":"stopped");
  if(DateTime.UtcNow>=nextRestart){nextRestart=DateTime.UtcNow.AddSeconds(30);if(wantAgent&&agentIds.Count==0)try{StartAgent();}catch{Unified.Audit.Event("collector","waiting","restart_failed");}}
 }catch(Exception ex){note.Text="狀態檢查失敗："+ex.GetType().Name;}}
}
