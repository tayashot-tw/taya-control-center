using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Diagnostics;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

namespace Unified {
 public sealed class ColabSettings {
  public static readonly string[] AllowedModels=new[]{
   "gemini-3.5-flash-lite",
   "gemini-3.1-flash-lite",
   "gemini-helium",
   "gemini-4-neon"
  };
  public static readonly string[] AllowedAccelerators=new[]{
   "T4 GPU",
   "L4 GPU",
   "A100 GPU",
   "CPU"
  };

  public string NotebookUrl="";
  public string DriveFolder="";
  public string DatasetExportPath="";
  public int MaxRowsPerPair=25000;
  public int MaxDailyAiCalls=20;
  public double MaxMonthlyCreditUsd=8.0;
  public bool StopOnQuotaExhausted=true;
  public bool AutoExportEnabled=true;
  public int AutoIntervalDays=3;
  public bool AutoRunSummaryOnSchedule=true;
  public string Accelerator="T4 GPU";
  public string GeminiModel="gemini-3.5-flash-lite";

  public static string SettingsPath(){
   return Path.Combine(Data.Home,"runs","colab-settings.json");
  }

  public static string DefaultExportPath(){
   return Path.Combine(Data.Home,"runs","colab-export","taya_neural_market_dataset.csv");
  }

  public static bool IsAllowedColabOrDriveUrl(string value){
   if(string.IsNullOrWhiteSpace(value))return true;
   Uri uri;
   if(!Uri.TryCreate(value.Trim(),UriKind.Absolute,out uri))return false;
   if(!string.Equals(uri.Scheme,Uri.UriSchemeHttps,StringComparison.OrdinalIgnoreCase))return false;
   string host=uri.Host.ToLowerInvariant();
   return host=="colab.research.google.com" || host=="drive.google.com";
  }

  public static bool IsValidDriveFolder(string value){
   if(string.IsNullOrWhiteSpace(value))return true;
   string v=value.Trim();
   if(IsAllowedColabOrDriveUrl(v))return true;
   return Regex.IsMatch(v,"^[A-Za-z0-9_-]{10,128}$");
  }

  public static bool IsValidExportPath(string value){
   if(string.IsNullOrWhiteSpace(value))return false;
   string v=value.Trim();
   if(v.IndexOfAny(Path.GetInvalidPathChars())>=0)return false;
   if(!v.EndsWith(".csv",StringComparison.OrdinalIgnoreCase))return false;
   try{
    string full=Path.GetFullPath(v);
    return !string.IsNullOrWhiteSpace(Path.GetDirectoryName(full));
   }catch{
    return false;
   }
  }

  public void Validate(){
   NotebookUrl=(NotebookUrl??"").Trim();
   DriveFolder=(DriveFolder??"").Trim();
   DatasetExportPath=string.IsNullOrWhiteSpace(DatasetExportPath)?DefaultExportPath():DatasetExportPath.Trim();
   Accelerator=string.IsNullOrWhiteSpace(Accelerator)?"T4 GPU":Accelerator.Trim();
   GeminiModel=string.IsNullOrWhiteSpace(GeminiModel)?"gemini-3.5-flash-lite":GeminiModel.Trim();

   if(!IsAllowedColabOrDriveUrl(NotebookUrl))
    throw new InvalidOperationException("Colab Notebook 網址僅允許 https://colab.research.google.com/ 或 https://drive.google.com/。");
   if(!IsValidDriveFolder(DriveFolder))
    throw new InvalidOperationException("Google Drive 資料夾請填寫有效的 https://drive.google.com/ 網址或資料夾 ID。");
   if(!IsValidExportPath(DatasetExportPath))
    throw new InvalidOperationException("資料集匯出路徑必須為有效的本機 .csv 檔案路徑。");
   if(MaxRowsPerPair<500 || MaxRowsPerPair>100000)
    throw new InvalidOperationException("每交易對匯出筆數須介於 500 至 100,000 之間。");
   if(MaxDailyAiCalls<0 || MaxDailyAiCalls>500)
    throw new InvalidOperationException("每日雲端 AI 上限次數須介於 0 至 500 之間。");
   if(double.IsNaN(MaxMonthlyCreditUsd) || double.IsInfinity(MaxMonthlyCreditUsd) || MaxMonthlyCreditUsd<0 || MaxMonthlyCreditUsd>10.0)
    throw new InvalidOperationException("每月贈送額度上限須介於 0 至 10.00 USD（不超過 Google AI Pro 贈送額度）。");
   if(AutoIntervalDays<1 || AutoIntervalDays>30)
    throw new InvalidOperationException("自動離線研究間隔須介於 1 至 30 天之間（建議 3–7 天）。");
   if(!AllowedModels.Contains(GeminiModel))
    throw new InvalidOperationException("不支援的 Gemini 模型選擇。");
   if(!AllowedAccelerators.Contains(Accelerator))
    throw new InvalidOperationException("不支援的 Colab 加速器類型。");
  }

  public static ColabSettings Load(){
   var cfg=new ColabSettings{DatasetExportPath=DefaultExportPath()};
   var raw=Data.Read(SettingsPath());
   if(raw==null)return cfg;
   cfg.NotebookUrl=Data.Text(raw,"notebook_url","");
   cfg.DriveFolder=Data.Text(raw,"drive_folder","");
   string path=Data.Text(raw,"dataset_export_path","");
   cfg.DatasetExportPath=string.IsNullOrWhiteSpace(path)?DefaultExportPath():path;
   int rows=(int)Math.Round(Data.Num(raw,"max_rows_per_pair",25000));
   cfg.MaxRowsPerPair=rows>=500 && rows<=100000?rows:25000;
   int calls=(int)Math.Round(Data.Num(raw,"max_daily_ai_calls",20));
   cfg.MaxDailyAiCalls=calls>=0 && calls<=500?calls:20;
   double budget=Data.Num(raw,"max_monthly_credit_usd",8.0);
   cfg.MaxMonthlyCreditUsd=budget>=0 && budget<=10.0?budget:8.0;
   cfg.StopOnQuotaExhausted=Convert.ToBoolean(Data.Get(raw,"stop_on_quota_exhausted",true));
   cfg.AutoExportEnabled=Convert.ToBoolean(Data.Get(raw,"auto_export_enabled",true));
   int days=(int)Math.Round(Data.Num(raw,"auto_interval_days",3));
   cfg.AutoIntervalDays=days>=1 && days<=30?days:3;
   cfg.AutoRunSummaryOnSchedule=Convert.ToBoolean(Data.Get(raw,"auto_run_summary_on_schedule",true));
   string acc=Data.Text(raw,"accelerator","T4 GPU");
   cfg.Accelerator=AllowedAccelerators.Contains(acc)?acc:"T4 GPU";
   string model=Data.Text(raw,"gemini_model","gemini-3.5-flash-lite");
   cfg.GeminiModel=AllowedModels.Contains(model)?model:"gemini-3.5-flash-lite";
   return cfg;
  }

  public void Save(){
   Validate();
   // Never persist API keys into colab-settings.json; store only non-secret research parameters.
   Data.Save(SettingsPath(),new{
    schema=2,
    notebook_url=NotebookUrl,
    drive_folder=DriveFolder,
    dataset_export_path=DatasetExportPath,
    max_rows_per_pair=MaxRowsPerPair,
    max_daily_ai_calls=MaxDailyAiCalls,
    max_monthly_credit_usd=MaxMonthlyCreditUsd,
    stop_on_quota_exhausted=StopOnQuotaExhausted,
    auto_export_enabled=AutoExportEnabled,
    auto_interval_days=AutoIntervalDays,
    auto_run_summary_on_schedule=AutoRunSummaryOnSchedule,
    accelerator=Accelerator,
    gemini_model=GeminiModel
   });
  }
 }

 public static class ColabRunner {
  public static bool HasGeminiKey(){
   string val=Environment.GetEnvironmentVariable("GEMINI_API_KEY",EnvironmentVariableTarget.User);
   if(string.IsNullOrWhiteSpace(val))val=Environment.GetEnvironmentVariable("GEMINI_API_KEY");
   return !string.IsNullOrWhiteSpace(val);
  }

  public static void SaveUserGeminiKey(string apiKey){
   string trimmed=(apiKey??"").Trim();
   if(trimmed.Length==0)return;
   if(trimmed.Length<16 || trimmed.Any(char.IsWhiteSpace))
    throw new InvalidOperationException("Gemini API Key 格式無效（不可含空白字元）。");
   Environment.SetEnvironmentVariable("GEMINI_API_KEY",trimmed,EnvironmentVariableTarget.User);
   Environment.SetEnvironmentVariable("GEMINI_API_KEY",trimmed,EnvironmentVariableTarget.Process);
  }

  public static void ClearUserGeminiKey(){
   Environment.SetEnvironmentVariable("GEMINI_API_KEY",null,EnvironmentVariableTarget.User);
   Environment.SetEnvironmentVariable("GEMINI_API_KEY",null,EnvironmentVariableTarget.Process);
  }

  static string ResolvePython(){
   string venv=Path.Combine(Data.Home,".venv","Scripts","python.exe");
   if(File.Exists(venv))return venv;
   return "python.exe";
  }

  public static Task<string> ExportDatasetAsync(ColabSettings cfg){
   cfg.Validate();
   return Task.Run(()=>{
    string script=Path.Combine(Data.Home,"export_colab_dataset.py");
    if(!File.Exists(script))throw new FileNotFoundException("找不到去識別化匯出腳本："+script);
    string runDir=Path.Combine(Data.Home,"runs","bigone-dual-live");
    string args="\""+script+"\" --run-dir \""+runDir+"\" --out \""+cfg.DatasetExportPath+"\" --max-per-pair "+cfg.MaxRowsPerPair;
    return RunPython(args,60000);
   });
  }

  static string FindLatestMinerLog(){
   try{
    string root=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"TAYA","ControlCenter","miners");
    if(!Directory.Exists(root))return null;
    return Directory.GetFiles(root,"trial-mining.log",SearchOption.AllDirectories)
     .OrderByDescending(f=>File.GetLastWriteTimeUtc(f))
     .FirstOrDefault();
   }catch{
    return null;
   }
  }

  public static Task<string> RunGeminiOpsSummaryAsync(ColabSettings cfg){
   cfg.Validate();
   return Task.Run(()=>{
    string script=Path.Combine(Data.Home,"ai_ops_summary.py");
    if(!File.Exists(script))throw new FileNotFoundException("找不到雲端運維摘要腳本："+script);
    string runDir=Path.Combine(Data.Home,"runs","bigone-dual-live");
    string routerDir=Path.Combine(Data.Home,"runs","service-logs","router");
    string args="\""+script+"\" --run-dir \""+runDir+"\" --router-dir \""+routerDir+"\" --model \""+cfg.GeminiModel+"\" --max-daily-calls "+cfg.MaxDailyAiCalls;
    string minerLog=FindLatestMinerLog();
    if(!string.IsNullOrWhiteSpace(minerLog))args+=" --miner-log \""+minerLog+"\"";
    if(!cfg.StopOnQuotaExhausted)args+=" --allow-paid-models";
    return RunPython(args,45000);
   });
  }

  static string RunPython(string args,int timeoutMs){
   var info=new ProcessStartInfo(ResolvePython(),args){
    UseShellExecute=false,
    CreateNoWindow=true,
    WorkingDirectory=Data.Home,
    RedirectStandardOutput=true,
    RedirectStandardError=true,
    StandardOutputEncoding=Encoding.UTF8,
    StandardErrorEncoding=Encoding.UTF8
   };
   string userKey=Environment.GetEnvironmentVariable("GEMINI_API_KEY",EnvironmentVariableTarget.User);
   if(!string.IsNullOrWhiteSpace(userKey))info.EnvironmentVariables["GEMINI_API_KEY"]=userKey;
   using(var proc=Process.Start(info)){
    var stdout=proc.StandardOutput.ReadToEndAsync();
    var stderr=proc.StandardError.ReadToEndAsync();
    if(!proc.WaitForExit(timeoutMs)){
     try{proc.Kill();}catch{}
     throw new TimeoutException("執行逾時，請稍後重試。");
    }
    Task.WaitAll(stdout,stderr);
    if(proc.ExitCode!=0){
     string err=(stderr.Result??"").Trim();
     if(err.Length==0)err=(stdout.Result??"").Trim();
     throw new InvalidOperationException(err.Length>0?err:("執行失敗（ExitCode "+proc.ExitCode+"）"));
    }
    return (stdout.Result??"").Trim();
   }
  }

  public static void OpenNotebook(ColabSettings cfg){
   cfg.Validate();
   if(string.IsNullOrWhiteSpace(cfg.NotebookUrl))
    throw new InvalidOperationException("請先填寫 Colab Notebook 網址並儲存。");
   Process.Start(new ProcessStartInfo(cfg.NotebookUrl){UseShellExecute=true});
  }

  public static void OpenDriveFolder(ColabSettings cfg){
   cfg.Validate();
   if(string.IsNullOrWhiteSpace(cfg.DriveFolder))
    throw new InvalidOperationException("請先填寫 Google Drive 研究資料夾網址或 ID。");
   string url=ColabSettings.IsAllowedColabOrDriveUrl(cfg.DriveFolder)
    ?cfg.DriveFolder
    :"https://drive.google.com/drive/folders/"+cfg.DriveFolder;
   Process.Start(new ProcessStartInfo(url){UseShellExecute=true});
  }

  public static void OpenAiStudioUsage(){
   Process.Start(new ProcessStartInfo("https://aistudio.google.com/usage"){UseShellExecute=true});
  }

  public static void OpenCloudBilling(){
   Process.Start(new ProcessStartInfo("https://console.cloud.google.com/billing"){UseShellExecute=true});
  }

  public static string GuardPath(){
   return Path.Combine(Data.Home,"runs","gemini-usage-guard.json");
  }

  public static string ScheduleStatePath(){
   return Path.Combine(Data.Home,"runs","colab-schedule-state.json");
  }

  public static ColabScheduleState ReadScheduleState(ColabSettings cfg,DateTime? nowUtc=null){
   var c=cfg??ColabSettings.Load();
   DateTime now=nowUtc??DateTime.UtcNow;
   var raw=Data.Read(ScheduleStatePath());
   DateTime? lastRun=null;
   string lastStatus="尚未執行";
   if(raw!=null){
    string ts=Data.Text(raw,"last_run_utc","");
    DateTime parsed;
    if(!string.IsNullOrWhiteSpace(ts) && DateTime.TryParse(ts,System.Globalization.CultureInfo.InvariantCulture,System.Globalization.DateTimeStyles.AdjustToUniversal|System.Globalization.DateTimeStyles.AssumeUniversal,out parsed)){
     lastRun=parsed.ToUniversalTime();
    }
    string st=Data.Text(raw,"last_status","");
    if(!string.IsNullOrWhiteSpace(st))lastStatus=st;
   }
   DateTime? nextRun=null;
   bool due=false;
   if(c.AutoExportEnabled){
    if(lastRun.HasValue){
     nextRun=lastRun.Value.AddDays(c.AutoIntervalDays);
     due=now>=nextRun.Value;
    }else{
     nextRun=now;
     due=true;
    }
   }
   return new ColabScheduleState{
    Enabled=c.AutoExportEnabled,
    IntervalDays=c.AutoIntervalDays,
    RunSummary=c.AutoRunSummaryOnSchedule,
    LastRunUtc=lastRun,
    NextRunUtc=nextRun,
    IsDue=due,
    LastStatus=lastStatus
   };
  }

  public static async Task<string> RunScheduledPipelineAsync(ColabSettings cfg){
   cfg.Validate();
   var sb=new StringBuilder();
   string exportOut=await ExportDatasetAsync(cfg);
   sb.AppendLine("[1/2] 去識別化資料集匯出與雙時態稽核完成：");
   sb.AppendLine(exportOut);
   string status="ok";
   if(cfg.AutoRunSummaryOnSchedule){
    string summary=await RunGeminiOpsSummaryAsync(cfg);
    sb.AppendLine();
    sb.AppendLine("[2/2] 零 VRAM 維運摘要完成：");
    sb.AppendLine(summary);
    if(summary.StartsWith("[本機備援模式]"))status="local_fallback";
   }
   DateTime now=DateTime.UtcNow;
   Data.Save(ScheduleStatePath(),new{
    schema=1,
    last_run_utc=now.ToString("yyyy-MM-ddTHH:mm:ssZ"),
    next_run_utc=now.AddDays(cfg.AutoIntervalDays).ToString("yyyy-MM-ddTHH:mm:ssZ"),
    interval_days=cfg.AutoIntervalDays,
    last_status=status
   });
   return sb.ToString().Trim();
  }

  public static ColabQuotaSnapshot ReadQuotaSnapshot(ColabSettings cfg){
   var c=cfg??ColabSettings.Load();
   string todayUtc=DateTime.UtcNow.ToString("yyyy-MM-dd");
   string monthUtc=DateTime.UtcNow.ToString("yyyy-MM");
   var raw=Data.Read(GuardPath());
   int callsToday=0;
   double estMonthUsd=0.0;
   bool halted=false;
   string lastReason="";
   if(raw!=null){
    if(string.Equals(Data.Text(raw,"date_utc",""),todayUtc,StringComparison.Ordinal)){
     callsToday=Math.Max(0,(int)Math.Round(Data.Num(raw,"calls_today",0)));
     halted=Convert.ToBoolean(Data.Get(raw,"halted_for_quota",false));
     lastReason=Data.Text(raw,"last_reason","");
    }
    if(string.Equals(Data.Text(raw,"month_utc",""),monthUtc,StringComparison.Ordinal)){
     estMonthUsd=Math.Max(0.0,Data.Num(raw,"estimated_month_usd",0.0));
    }
   }
   int remainingCalls=Math.Max(0,c.MaxDailyAiCalls-callsToday);
   double remainingUsd=Math.Max(0.0,Math.Round(c.MaxMonthlyCreditUsd-estMonthUsd,4));
   bool hasKey=HasGeminiKey();
   bool exhausted=halted || c.MaxDailyAiCalls<=0 || remainingCalls<=0 || remainingUsd<=0.0 || !hasKey;
   string mode=exhausted?"local_fallback":"cloud";

   bool dsExists=false;
   string dsSummary="尚未匯出本機 CSV";
   try{
    if(!string.IsNullOrWhiteSpace(c.DatasetExportPath) && File.Exists(c.DatasetExportPath)){
     var fi=new FileInfo(c.DatasetExportPath);
     dsExists=true;
     dsSummary=string.Format("{0:0.00} MB（更新 {1:MM/dd HH:mm}）",fi.Length/1048576.0,fi.LastWriteTime);
    }
   }catch{}

   var sched=ReadScheduleState(c);

   return new ColabQuotaSnapshot{
    DateUtc=todayUtc,
    MonthUtc=monthUtc,
    CallsToday=callsToday,
    MaxDailyCalls=c.MaxDailyAiCalls,
    RemainingDailyCalls=remainingCalls,
    EstimatedMonthUsd=Math.Round(estMonthUsd,4),
    MaxMonthlyCreditUsd=Math.Round(c.MaxMonthlyCreditUsd,2),
    RemainingMonthlyUsd=Math.Round(remainingUsd,4),
    HaltedForQuota=halted,
    HasApiKey=hasKey,
    Mode=mode,
    LastReason=lastReason,
    DatasetExists=dsExists,
    DatasetSummary=dsSummary,
    ScheduleSummary=sched.FormatLine()
   };
  }
 }

 public sealed class ColabScheduleState {
  public bool Enabled;
  public int IntervalDays=3;
  public bool RunSummary=true;
  public DateTime? LastRunUtc;
  public DateTime? NextRunUtc;
  public bool IsDue;
  public string LastStatus="尚未執行";

  public string FormatLine(){
   if(!Enabled)return "自動排程：已停用（手動執行）";
   string lastStr=LastRunUtc.HasValue?LastRunUtc.Value.ToLocalTime().ToString("MM/dd HH:mm"):"尚未執行";
   string nextStr=NextRunUtc.HasValue?NextRunUtc.Value.ToLocalTime().ToString("MM/dd HH:mm"):"即將執行";
   return string.Format("自動離線研究：每 {0} 天一次（上次 {1}〔{2}〕｜下次 {3}；不覆寫實盤參數）",
    IntervalDays,lastStr,LastStatus,nextStr);
  }
 }

 public sealed class ColabQuotaSnapshot {
  public string DateUtc="";
  public string MonthUtc="";
  public int CallsToday;
  public int MaxDailyCalls;
  public int RemainingDailyCalls;
  public double EstimatedMonthUsd;
  public double MaxMonthlyCreditUsd;
  public double RemainingMonthlyUsd;
  public bool HaltedForQuota;
  public bool HasApiKey;
  public string Mode="cloud";
  public string LastReason="";
  public bool DatasetExists;
  public string DatasetSummary="";
  public string ScheduleSummary="";

  public string FormatDetailedSummary(){
   string modeDesc=Mode=="cloud"
    ?"雲端免費／AI Pro 額度運作中（0 MB 本機 VRAM）"
    :(!HasApiKey
      ?"本機備援模式（尚未設定 GEMINI_API_KEY，零雲端費用）"
      :"本機備援模式（免費／AI Pro 額度已達上限並鎖定，零額外付費、核心程序不中斷）");
   string reasonNote=string.IsNullOrWhiteSpace(LastReason)?"":"　最近紀錄："+LastReason;
   return
    "【雲端／Google AI Pro 額度狀態】 "+modeDesc+"\n"+
    string.Format("今日剩餘 AI 呼叫：{0} / {1} 次（已用 {2} 次，UTC {3}）　｜　本月剩餘額度上限：US$ {4:0.00} / {5:0.00}（估計已用 US$ {6:0.0000}）",
     RemainingDailyCalls,MaxDailyCalls,CallsToday,DateUtc,RemainingMonthlyUsd,MaxMonthlyCreditUsd,EstimatedMonthUsd)+"\n"+
    "去識別化資料集："+DatasetSummary+"　｜　Gemini Key："+(HasApiKey?"已於本機環境變數就緒":"未設定")+reasonNote+"\n"+
    ScheduleSummary;
  }

  public string FormatOverviewLine(){
   string shortMode=Mode=="cloud"?"雲端免費額度運作中":"本機備援（零額外付費）";
   return string.Format("雲端 AI／Colab：{0}（今日剩餘 {1}/{2} 次｜本月剩餘上限 US$ {3:0.00}）",
    shortMode,RemainingDailyCalls,MaxDailyCalls,RemainingMonthlyUsd);
  }
 }
}
