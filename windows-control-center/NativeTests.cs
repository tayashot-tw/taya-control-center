using System;using System.IO;using System.Text;using System.Security.Cryptography;
namespace Unified {static class NativeTests {
 static void Assert(bool value,string name){if(!value)throw new Exception(name);}
 static void CheckApiFeedback(){
  const string good="{\"code\":0,\"data\":{\"asset_pair_name\":\"PAXG-USDT\",\"bid\":{\"price\":\"1790\"},\"ask\":{\"price\":\"1791\"}}}";
  Assert(ApiFeedback.ValidQuote(good),"healthy quote");
  foreach(var body in new[]{good.Replace("PAXG","KAS"),good.Replace("1790","0"),good.Replace("1791","1789"),good.Replace(":0,",":401,"),"{}","<!doctype html>","null",""})
   Assert(!ApiFeedback.ValidQuote(body),"invalid response must not show online");
  Exception[] errors={new TimeoutException(),new System.Net.WebException(),new InvalidOperationException("BigONE 網路中斷"),new InvalidOperationException("另一項操作尚未完成"),new InvalidOperationException("BigONE HTTP 401")};
  string[] expected={"api_verify_timeout","api_local_unavailable","api_exchange_unavailable","api_verify_busy","api_verify_failed"};
  for(int i=0;i<errors.Length;i++){
   string code=ApiFeedback.FailureCode(errors[i]);
   Assert(code==expected[i]&&!String.IsNullOrWhiteSpace(ApiFeedback.Message(errors[i],code)),"read-only verification response");
  }
 }
 static void CheckColabSettings(string temp){
  Data.Home=temp;
  var ok=new ColabSettings{
   NotebookUrl="https://colab.research.google.com/drive/1ExampleNotebookId12345",
   DriveFolder="1ExampleDriveFolderId12345",
   DatasetExportPath=Path.Combine(temp,"runs","colab-export","sample.csv"),
   MaxRowsPerPair=15000,
   MaxDailyAiCalls=15,
   MaxMonthlyCreditUsd=8.0,
   StopOnQuotaExhausted=true,
   Accelerator="L4 GPU",
   GeminiModel="gemini-3.5-flash-lite"
  };
  ok.Save();
  string raw=File.ReadAllText(ColabSettings.SettingsPath());
  Assert(raw.IndexOf("api_key",StringComparison.OrdinalIgnoreCase)<0,"colab settings must never store api_key");
  var loaded=ColabSettings.Load();
  Assert(loaded.NotebookUrl==ok.NotebookUrl && loaded.DriveFolder==ok.DriveFolder && loaded.MaxRowsPerPair==15000 && loaded.MaxDailyAiCalls==15 && loaded.MaxMonthlyCreditUsd==8.0 && loaded.StopOnQuotaExhausted && loaded.Accelerator=="L4 GPU" && loaded.GeminiModel=="gemini-3.5-flash-lite","colab settings round-trip");
  bool badBudget=false;
  try{new ColabSettings{DatasetExportPath=ok.DatasetExportPath,MaxMonthlyCreditUsd=25.0}.Validate();}catch{badBudget=true;}
  Assert(badBudget,"budget above included 10 USD credit rejected");
  foreach(var badUrl in new[]{"http://colab.research.google.com/drive/123","https://evil.example.com/nb","javascript:alert(1)","file:///C:/Windows/win.ini"}){
   bool failed=false;
   try{new ColabSettings{NotebookUrl=badUrl,DatasetExportPath=ok.DatasetExportPath}.Validate();}catch{failed=true;}
   Assert(failed,"unsafe colab url must be rejected: "+badUrl);
  }
  bool badRows=false;
  try{new ColabSettings{DatasetExportPath=ok.DatasetExportPath,MaxRowsPerPair=10}.Validate();}catch{badRows=true;}
  Assert(badRows,"out-of-range max_rows_per_pair rejected");
  bool badModel=false;
  try{new ColabSettings{DatasetExportPath=ok.DatasetExportPath,GeminiModel="gemini-2.0-flash"}.Validate();}catch{badModel=true;}
  Assert(badModel,"deprecated or unknown gemini model rejected");
  bool badExt=false;
  try{new ColabSettings{DatasetExportPath=Path.Combine(temp,"bad.exe")}.Validate();}catch{badExt=true;}
  Assert(badExt,"non-csv export path rejected");
  string todayUtc=DateTime.UtcNow.ToString("yyyy-MM-dd");
  string monthUtc=DateTime.UtcNow.ToString("yyyy-MM");
  Data.Save(ColabRunner.GuardPath(),new{date_utc=todayUtc,calls_today=4,month_utc=monthUtc,estimated_month_usd=0.002,halted_for_quota=false,last_reason="ok"});
  var snap=ColabRunner.ReadQuotaSnapshot(ok);
  Assert(snap.CallsToday==4 && snap.RemainingDailyCalls==11 && snap.RemainingMonthlyUsd<=8.0 && snap.RemainingMonthlyUsd>7.99,"quota snapshot remaining counts");
  Data.Save(ColabRunner.GuardPath(),new{date_utc=todayUtc,calls_today=15,month_utc=monthUtc,estimated_month_usd=0.01,halted_for_quota=true,last_reason="429"});
  var snapFull=ColabRunner.ReadQuotaSnapshot(ok);
  Assert(snapFull.RemainingDailyCalls==0 && snapFull.Mode=="local_fallback","exhausted quota switches to local_fallback");
  bool badDays=false;
  try{new ColabSettings{DatasetExportPath=ok.DatasetExportPath,AutoIntervalDays=0}.Validate();}catch{badDays=true;}
  Assert(badDays,"interval_days < 1 rejected");
  ok.AutoExportEnabled=true;ok.AutoIntervalDays=3;ok.Save();
  var loadedSched=ColabSettings.Load();
  Assert(loadedSched.AutoExportEnabled && loadedSched.AutoIntervalDays==3,"schedule settings round-trip");
  DateTime refNow=DateTime.UtcNow;
  Data.Save(ColabRunner.ScheduleStatePath(),new{last_run_utc=refNow.AddDays(-2).ToString("yyyy-MM-ddTHH:mm:ssZ"),last_status="ok"});
  Assert(!ColabRunner.ReadScheduleState(loadedSched,refNow).IsDue,"2 days elapsed should not trigger 3-day schedule");
  Data.Save(ColabRunner.ScheduleStatePath(),new{last_run_utc=refNow.AddDays(-3).AddMinutes(-1).ToString("yyyy-MM-ddTHH:mm:ssZ"),last_status="ok"});
  Assert(ColabRunner.ReadScheduleState(loadedSched,refNow).IsDue,"3+ days elapsed should trigger 3-day schedule");
  Console.WriteLine("PASS: colab settings validation, URL allowlist, quota snapshot, 3-day schedule, and no-secret persistence");
 }
 static string Hash(string path){using(var input=File.OpenRead(path))using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();}
 [STAThread]static void Main(){Audit.Preview=true;CheckApiFeedback();Console.WriteLine("PASS: verification errors and quote health");TayaMining.Tests.Run();string temp=Path.Combine(Path.GetTempPath(),"taya-native-test-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(temp);Data.Home=temp;CheckColabSettings(temp);MinerRuntime.Folder=Path.Combine(temp,"miners");Directory.CreateDirectory(MinerRuntime.Folder);string exe=Path.Combine(MinerRuntime.Folder,"wildrig.exe");File.WriteAllText(exe,"offline fixture");string manifest=Path.Combine(MinerRuntime.Folder,"active-miner.json");Data.Save(manifest,new{version="1.0.12",exe=exe,sha256=Hash(exe),previous=new{version="1.0.11",bundled=true}});string hash,version;Assert(MinerRuntime.Resolve("bundled.exe",out hash,out version)==exe,"candidate resolve");Assert(version=="1.0.12","candidate version");Assert(MinerRuntime.Rollback(),"rollback exists");Assert(MinerRuntime.Resolve("bundled.exe",out hash,out version)=="bundled.exe","bundled rollback");Assert(File.Exists(Path.Combine(MinerRuntime.Folder,"quarantined-versions.json")),"failed version quarantined");Data.Save(manifest,new{version="1.0.12",exe=exe,sha256=new string('0',64)});bool refused=false;try{MinerRuntime.Resolve("bundled.exe",out hash,out version);}catch{refused=true;}Assert(refused,"changed candidate refused");Data.Save(manifest,new{version="1.0.12",exe=Path.Combine(temp,"outside.exe"),sha256=new string('0',64)});refused=false;try{MinerRuntime.Resolve("bundled.exe",out hash,out version);}catch{refused=true;}Assert(refused,"outside executable refused");Console.WriteLine("PASS: native miner resolution, rollback, quarantine and hash/path protection. No miner started.");Directory.Delete(temp,true);}
}}
