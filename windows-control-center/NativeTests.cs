using System;using System.IO;using System.Text;using System.Security.Cryptography;
namespace Unified {static class NativeTests {
 static void Assert(bool value,string name){if(!value)throw new Exception(name);}
 static void CheckApiFeedback(){
  const string good="{\"code\":0,\"data\":{\"asset_pair_name\":\"KAS-USDT\",\"bid\":{\"price\":\"0.0241\"},\"ask\":{\"price\":\"0.0242\"}}}";
  Assert(ApiFeedback.ValidQuote(good),"healthy quote");
  foreach(var body in new[]{good.Replace("KAS","PAXG"),good.Replace("0.0241","0"),good.Replace("0.0242","0.0240"),good.Replace(":0,",":401,"),"{}","<!doctype html>","null",""})
   Assert(!ApiFeedback.ValidQuote(body),"invalid response must not show online");
  Exception[] errors={new TimeoutException(),new System.Net.WebException(),new InvalidOperationException("BigONE 網路中斷"),new InvalidOperationException("另一項操作尚未完成"),new InvalidOperationException("BigONE HTTP 401")};
  string[] expected={"api_verify_timeout","api_local_unavailable","api_exchange_unavailable","api_verify_busy","api_verify_failed"};
  for(int i=0;i<errors.Length;i++){
   string code=ApiFeedback.FailureCode(errors[i]);
   Assert(code==expected[i]&&!String.IsNullOrWhiteSpace(ApiFeedback.Message(errors[i],code)),"read-only verification response");
  }
 }
 static string Hash(string path){using(var input=File.OpenRead(path))using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(input)).Replace("-","").ToLowerInvariant();}
 [STAThread]static void Main(){Audit.Preview=true;CheckApiFeedback();Console.WriteLine("PASS: verification errors and quote health");TayaMining.Tests.Run();string temp=Path.Combine(Path.GetTempPath(),"taya-native-test-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(temp);Data.Home=temp;MinerRuntime.Folder=Path.Combine(temp,"miners");Directory.CreateDirectory(MinerRuntime.Folder);string exe=Path.Combine(MinerRuntime.Folder,"wildrig.exe");File.WriteAllText(exe,"offline fixture");string manifest=Path.Combine(MinerRuntime.Folder,"active-miner.json");Data.Save(manifest,new{version="1.0.12",exe=exe,sha256=Hash(exe),previous=new{version="1.0.11",bundled=true}});string hash,version;Assert(MinerRuntime.Resolve("bundled.exe",out hash,out version)==exe,"candidate resolve");Assert(version=="1.0.12","candidate version");Assert(MinerRuntime.Rollback(),"rollback exists");Assert(MinerRuntime.Resolve("bundled.exe",out hash,out version)=="bundled.exe","bundled rollback");Assert(File.Exists(Path.Combine(MinerRuntime.Folder,"quarantined-versions.json")),"failed version quarantined");Data.Save(manifest,new{version="1.0.12",exe=exe,sha256=new string('0',64)});bool refused=false;try{MinerRuntime.Resolve("bundled.exe",out hash,out version);}catch{refused=true;}Assert(refused,"changed candidate refused");Data.Save(manifest,new{version="1.0.12",exe=Path.Combine(temp,"outside.exe"),sha256=new string('0',64)});refused=false;try{MinerRuntime.Resolve("bundled.exe",out hash,out version);}catch{refused=true;}Assert(refused,"outside executable refused");Console.WriteLine("PASS: native miner resolution, rollback, quarantine and hash/path protection. No miner started.");Directory.Delete(temp,true);}
}}
