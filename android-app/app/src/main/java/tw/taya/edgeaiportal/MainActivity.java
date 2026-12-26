package tw.taya.edgeaiportal;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.*;
import android.widget.*;
import org.json.*;
import java.io.*;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;

public class MainActivity extends Activity {
 private static final String ORIGIN="https://monitor.example.com";
 private static final int INK=Color.rgb(24,42,59);
 private final Handler ui=new Handler(Looper.getMainLooper());
 private final ScheduledExecutorService network=Executors.newScheduledThreadPool(3);
 private final AtomicBoolean refreshing=new AtomicBoolean(false);
 private LinearLayout root, mainPanel, cards;
 private WebView web;
 private TextView connection;
 private Button logout;
 private volatile boolean miningBusy=false;
 private ScheduledFuture<?> poll;
 private volatile boolean authenticated=false, foreground=false, verifying=false;
 private volatile int epoch=0;
 private volatile String mode="LOGIN";

 private int dp(int n){return (int)(n*getResources().getDisplayMetrics().density);}
 private TextView text(String s,int size){TextView v=new TextView(this);v.setText(s);v.setTextSize(size);v.setTextColor(INK);v.setPadding(0,dp(4),0,dp(4));return v;}
 private LinearLayout column(){LinearLayout l=new LinearLayout(this);l.setOrientation(LinearLayout.VERTICAL);return l;}
 private Button button(String label,Runnable action){Button b=new Button(this);b.setText(label);b.setAllCaps(false);b.setOnClickListener(v->action.run());return b;}
 private void notice(String value){Toast.makeText(this,value,Toast.LENGTH_LONG).show();}
 private void onUi(Runnable action){ui.post(()->{if(!isFinishing()&&!isDestroyed())action.run();});}
 private void detach(View v){if(v!=null&&v.getParent() instanceof ViewGroup)((ViewGroup)v.getParent()).removeView(v);}
 private LinearLayout row(){LinearLayout l=new LinearLayout(this);l.setOrientation(LinearLayout.HORIZONTAL);return l;}
 private void weighted(LinearLayout parent,View child){parent.addView(child,new LinearLayout.LayoutParams(0,ViewGroup.LayoutParams.WRAP_CONTENT,1));}

 @Override public void onCreate(Bundle state){
  super.onCreate(state);
  getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
  root=column();root.setBackgroundColor(Color.rgb(244,247,250));
  root.setPadding(dp(16),dp(12),dp(16),dp(8));setContentView(root);
  root.setOnApplyWindowInsetsListener((v,insets)->{v.setPadding(dp(16),Math.max(dp(12),insets.getSystemWindowInsetTop()),dp(16),Math.max(dp(8),insets.getSystemWindowInsetBottom()));return insets;});
  root.requestApplyInsets();
  createWebView();showLogin("請在 App 內登入監控管理員帳號");
 }
 private boolean trusted(Uri uri){return PortalOrigins.allowed(uri.toString(),mode.equals("REVIEW"));}
 private void createWebView(){
  web=new WebView(this);WebView.setWebContentsDebuggingEnabled(false);
  WebSettings settings=web.getSettings();settings.setJavaScriptEnabled(true);settings.setDomStorageEnabled(true);
  settings.setAllowFileAccess(false);settings.setAllowContentAccess(false);settings.setGeolocationEnabled(false);
  settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);settings.setSafeBrowsingEnabled(true);
  settings.setJavaScriptCanOpenWindowsAutomatically(false);settings.setSupportMultipleWindows(false);
  settings.setSaveFormData(false);web.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
  CookieManager.getInstance().setAcceptCookie(true);CookieManager.getInstance().setAcceptThirdPartyCookies(web,false);
  web.setWebChromeClient(new WebChromeClient(){@Override public void onPermissionRequest(PermissionRequest request){request.deny();}});
  web.setWebViewClient(new WebViewClient(){
   @Override public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest request){
    if(trusted(request.getUrl()))return false;
    onUi(()->notice("此 App 僅開啟 TAYA 的安全服務"));return true;
   }
   @Override public WebResourceResponse shouldInterceptRequest(WebView view,WebResourceRequest request){
    if(trusted(request.getUrl()))return null;
    return new WebResourceResponse("text/plain","UTF-8",403,"Blocked",Collections.emptyMap(),new ByteArrayInputStream(new byte[0]));
   }
   @Override public void onReceivedSslError(WebView view,SslErrorHandler handler,SslError error){handler.cancel();onUi(()->notice("憑證驗證失敗，請確認手機時間與服務憑證"));}
   @Override public void onReceivedError(WebView view,WebResourceRequest request,WebResourceError error){if(request.isForMainFrame())onUi(()->notice("頁面暫時無法連線，請使用重新載入"));}
   @Override public void onPageFinished(WebView view,String url){
    Uri uri=Uri.parse(url);if(!PortalOrigins.monitor(url))return;
    if(uri.getPath()!=null&&uri.getPath().equals("/_taya/login")){
     if(mode.equals("CHARTS"))showLogin("登入已到期，請重新登入");else if(mode.equals("LOGIN"))verifyLogin(true);return;
    }
    if(mode.equals("LOGIN"))verifyLogin();
   }
  });
 }
 private void showLogin(String message){
  epoch++;authenticated=false;verifying=false;mode="LOGIN";
  stopPolling();mainPanel=null;detach(web);root.removeAllViews();
  root.addView(text("TAYA 控制中心",24));root.addView(text(message,14));
  root.addView(web,new LinearLayout.LayoutParams(-1,0,1));
  root.addView(button("重新載入登入頁",()->web.loadUrl(ORIGIN+"/_taya/login")));
  web.loadUrl(ORIGIN+"/_taya/login");
 }
 private void verifyLogin(){verifyLogin(false);}
 private void verifyLogin(boolean silent){
  if(verifying)return;verifying=true;final int expected=epoch;
  network.execute(()->{try{api("/_taya/me",null,10000);onUi(()->{if(epoch!=expected)return;verifying=false;authenticated=true;CookieManager.getInstance().flush();showMain();});}
   catch(Exception e){onUi(()->{if(epoch==expected){verifying=false;if(!silent)notice("尚未完成登入，請確認帳號與 MFA");}});}});
 }
 private void showMain(){
  web.stopLoading();mode="APP";detach(web);root.removeAllViews();
  if(mainPanel==null)buildMain();
  detach(mainPanel);ScrollView page=new ScrollView(this);page.setFillViewport(true);page.addView(mainPanel,new ScrollView.LayoutParams(-1,-2));root.addView(page,new LinearLayout.LayoutParams(-1,-1));startPolling();
 }
 private void buildMain(){
  mainPanel=column();
  LinearLayout header=row();weighted(header,text("TAYA 控制中心",22));logout=button("登出",this::logout);header.addView(logout);mainPanel.addView(header);
  connection=text("正在連線至 NAS…",13);mainPanel.addView(connection);
  LinearLayout tools=row();weighted(tools,button("更新監控",this::refresh));weighted(tools,button("原生監控圖表",this::showCharts));weighted(tools,button("設定",this::showSettings));mainPanel.addView(tools);
  mainPanel.addView(button("神經交易／挖礦 Dashboard",this::showFly));
  mainPanel.addView(button("手機驗證中心",this::showControl));
  mainPanel.addView(button("ATAK 帳號審核",this::showReview));
  mainPanel.addView(button("Colab／雲端研究設定",this::showColabConfig));
  cards=column();mainPanel.addView(cards,new LinearLayout.LayoutParams(-1,-2));card("筆電挖礦控制","正在讀取挖礦狀態…");
 }
 private void showColabConfig(){
  if(!authenticated)return;final int expected=epoch;
  network.execute(()->{try{
   final JSONObject cfg=api("/_taya/colab/config",null,12000);
   onUi(()->{if(epoch!=expected||!authenticated)return;openColabDialog(cfg);});
  }catch(AuthExpired e){onUi(()->{if(epoch==expected)showLogin("登入已到期，請重新登入");});}
   catch(Forbidden e){onUi(()->{if(epoch==expected)notice("管理 Colab 設定須完成 OpenTAKServer 二階段驗證");});}
   catch(Exception e){onUi(()->{if(epoch==expected)notice("無法讀取 Colab 設定："+e.getMessage());});}});
 }
 private void openColabDialog(JSONObject cfg){
  ScrollView scroll=new ScrollView(this);
  LinearLayout panel=column();panel.setPadding(dp(20),dp(10),dp(20),dp(10));scroll.addView(panel);
  final String curNb=cfg.optString("notebookUrl","");
  final String curDrv=cfg.optString("driveFolder","");
  JSONObject usage=cfg.optJSONObject("usage");
  int callsToday=usage!=null?usage.optInt("callsToday",0):0;
  int remCalls=usage!=null?usage.optInt("remainingDailyCalls",cfg.optInt("maxDailyAiCalls",20)):cfg.optInt("maxDailyAiCalls",20);
  double remUsd=usage!=null?usage.optDouble("remainingMonthlyUsd",cfg.optDouble("maxMonthlyCreditUsd",8.0)):cfg.optDouble("maxMonthlyCreditUsd",8.0);
  String modeText=(usage!=null&&"local_fallback".equals(usage.optString("mode","cloud")))
   ?"本機備援中（雲端已停呼・零超額）":"雲端免費／Pro 額度內正常";
  String status="目前模式："+modeText
   +"\n今日剩餘雲端次數："+remCalls+" / "+cfg.optInt("maxDailyAiCalls",20)+" 次（今日已用 "+callsToday+" 次）"
   +"\n本月剩餘安全額度：US$"+String.format(java.util.Locale.US,"%.2f",remUsd)+" / US$"+String.format(java.util.Locale.US,"%.2f",cfg.optDouble("maxMonthlyCreditUsd",8.0))+"（Pro 贈送 US$10/月）"
   +"\nColab 計算單元：Google AI Pro 200 CU/月（無官方查詢 API，可點下方直連查看）"
   +"\n目前模型："+cfg.optString("geminiModel","gemini-3.5-flash-lite")
   +(cfg.isNull("updatedAt")?"":"\n上次更新："+cfg.optString("updatedAt","—"));
  panel.addView(text(status,13));
  LinearLayout quick=row();
  weighted(quick,button("開啟 Colab",()->{
   if(curNb.startsWith("https://")){try{startActivity(new Intent(Intent.ACTION_VIEW,Uri.parse(curNb)));}catch(Exception e){notice("找不到瀏覽器");}}
   else notice("尚未設定 Colab Notebook 網址");
  }));
  weighted(quick,button("開啟 Drive",()->{
   if(!curDrv.isEmpty()){
    String u=curDrv.startsWith("https://")?curDrv:("https://drive.google.com/drive/folders/"+curDrv);
    try{startActivity(new Intent(Intent.ACTION_VIEW,Uri.parse(u)));}catch(Exception e){notice("找不到瀏覽器");}
   } else notice("尚未設定 Google Drive 研究資料夾");
  }));
  panel.addView(quick);
  LinearLayout quotaLinks=row();
  weighted(quotaLinks,button("查 AI Studio 額度",()->{
   try{startActivity(new Intent(Intent.ACTION_VIEW,Uri.parse("https://aistudio.google.com/usage")));}catch(Exception e){notice("找不到瀏覽器");}
  }));
  weighted(quotaLinks,button("查雲端贈送點數",()->{
   try{startActivity(new Intent(Intent.ACTION_VIEW,Uri.parse("https://console.cloud.google.com/billing")));}catch(Exception e){notice("找不到瀏覽器");}
  }));
  panel.addView(quotaLinks);
  panel.addView(text("Colab Notebook 網址（https://colab.research.google.com/...）",13));
  final EditText nbInput=new EditText(this);nbInput.setSingleLine(true);nbInput.setText(curNb);nbInput.setHint("https://colab.research.google.com/drive/...");
  panel.addView(nbInput);
  panel.addView(text("Google Drive 研究資料夾網址或 ID",13));
  final EditText drvInput=new EditText(this);drvInput.setSingleLine(true);drvInput.setText(curDrv);drvInput.setHint("資料夾 ID 或 https://drive.google.com/drive/folders/...");
  panel.addView(drvInput);
  panel.addView(text("雲端運維摘要模型（零本機 VRAM）",13));
  final String[] models=new String[]{"gemini-3.5-flash-lite","gemini-3.1-flash-lite","gemini-helium","gemini-4-neon"};
  final Spinner modelSpin=new Spinner(this);
  modelSpin.setAdapter(new ArrayAdapter<>(this,android.R.layout.simple_spinner_dropdown_item,models));
  String curModel=cfg.optString("geminiModel","gemini-3.5-flash-lite");
  for(int i=0;i<models.length;i++)if(models[i].equals(curModel)){modelSpin.setSelection(i);break;}
  panel.addView(modelSpin);
  panel.addView(text("每日雲端 AI 上限次數（0＝停用，上限 500）",13));
  final EditText dailyInput=new EditText(this);dailyInput.setSingleLine(true);
  dailyInput.setInputType(android.text.InputType.TYPE_CLASS_NUMBER);
  dailyInput.setText(String.valueOf(cfg.optInt("maxDailyAiCalls",20)));
  panel.addView(dailyInput);
  panel.addView(text("每月贈送額度上限（USD，最高 10.00）",13));
  final EditText usdInput=new EditText(this);usdInput.setSingleLine(true);
  usdInput.setInputType(android.text.InputType.TYPE_CLASS_NUMBER|android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL);
  usdInput.setText(String.valueOf(cfg.optDouble("maxMonthlyCreditUsd",8.0)));
  panel.addView(usdInput);
  final CheckBox stopBox=new CheckBox(this);
  stopBox.setText("免費／Pro 贈送額度用完自動停止並回本機（不中斷程序、絕不超額付費）");
  stopBox.setChecked(cfg.optBoolean("stopOnQuotaExhausted",true));
  panel.addView(stopBox);
  panel.addView(text("安全原則：Gemini API Key 僅存筆電本機使用者環境變數，不經由 NAS 或 App 傳輸。",12));
  android.app.AlertDialog dialog=new android.app.AlertDialog.Builder(this)
   .setTitle("Colab／雲端研究設定")
   .setView(scroll)
   .setNegativeButton("取消",null)
   .setPositiveButton("儲存設定",null)
   .show();
  dialog.getButton(android.app.AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->{
   final String nb=nbInput.getText().toString().trim();
   final String drv=drvInput.getText().toString().trim();
   final String mdl=String.valueOf(modelSpin.getSelectedItem());
   int daily;double usd;
   try{daily=Integer.parseInt(dailyInput.getText().toString().trim());}catch(Exception e){dailyInput.setError("請輸入 0–500 整數");return;}
   try{usd=Double.parseDouble(usdInput.getText().toString().trim());}catch(Exception e){usdInput.setError("請輸入 0–10.00 數值");return;}
   if(daily<0||daily>500){dailyInput.setError("須介於 0–500");return;}
   if(usd<0||usd>10.0){usdInput.setError("不可超過 10.00 USD 贈送額度");return;}
   dialog.dismiss();
   saveColabConfig(nb,drv,mdl,daily,usd,stopBox.isChecked());
  });
 }
 private void saveColabConfig(String nb,String drv,String mdl,int daily,double usd,boolean stopOnQuota){
  if(!authenticated)return;final int expected=epoch;
  network.execute(()->{try{
   JSONObject payload=new JSONObject()
    .put("notebookUrl",nb)
    .put("driveFolder",drv)
    .put("geminiModel",mdl)
    .put("maxDailyAiCalls",daily)
    .put("maxMonthlyCreditUsd",usd)
    .put("stopOnQuotaExhausted",stopOnQuota)
    .put("fallbackLocalOnExhausted",true);
   api("/_taya/colab/config",payload,15000);
   onUi(()->{if(epoch==expected&&authenticated)notice("已儲存 Colab／雲端研究設定");});
  }catch(AuthExpired e){onUi(()->{if(epoch==expected)showLogin("登入已到期，請重新登入");});}
   catch(Forbidden e){onUi(()->{if(epoch==expected)notice("管理 Colab 設定須完成 OpenTAKServer 二階段驗證");});}
   catch(Exception e){onUi(()->{if(epoch==expected)notice("儲存失敗："+e.getMessage());});}});
 }
 private void showSettings(){
  final int expected=epoch;
  network.execute(()->{try{
   JSONObject state=api("/_taya/me",null,10000);
   onUi(()->{if(epoch!=expected||!authenticated)return;
    final CheckBox keep=new CheckBox(this);keep.setText("保持登入（不自動登出）");keep.setChecked(state.optBoolean("keepSignedIn",false));
    LinearLayout panel=column();panel.setPadding(dp(20),dp(8),dp(20),dp(8));panel.addView(keep);
    panel.addView(text("關閉後將恢復 30 分鐘登入期限。手動登出、驗證服務登入失效或 NAS 閘道重新啟動後，仍須重新登入。",14));
    new android.app.AlertDialog.Builder(this).setTitle("App 設定").setView(panel).setNegativeButton("取消",null).setPositiveButton("儲存",(dialog,which)->{
     final boolean enabled=keep.isChecked();network.execute(()->{try{
      api("/_taya/session-preferences",new JSONObject().put("keepSignedIn",enabled),10000);
      onUi(()->{if(epoch==expected&&authenticated)notice(enabled?"已設定不自動登出":"已恢復 30 分鐘登入期限");});
     }catch(AuthExpired e){onUi(()->{if(epoch==expected)showLogin("登入已到期，請重新登入");});}
      catch(Exception e){onUi(()->{if(epoch==expected)notice("設定未儲存，請確認 NAS 已更新並重試");});}});
    }).show();
   });
  }catch(AuthExpired e){onUi(()->{if(epoch==expected)showLogin("登入已到期，請重新登入");});}
   catch(Exception e){onUi(()->{if(epoch==expected)notice("無法載入設定，請確認連線後重試");});}});
 }
 private void showReview(){
  if(!authenticated)return;final int expected=epoch;
  network.execute(()->{try{
   JSONObject status=api("/_taya/review/capabilities",null,12000);
   onUi(()->{if(epoch!=expected||!authenticated)return;if(status.optBoolean("ready"))openReview();else notice("審核共用登入服務尚未就緒，請稍後再試；監控登入已保留。");});
  }catch(Exception e){onUi(()->{if(epoch==expected)notice(e instanceof Forbidden?"請先完成監控 App 的二階段驗證":"審核共用登入服務尚未更新或暫時無法連線；監控登入已保留。");});}});
 }
 private void openReview(){
  if(!authenticated)return;web.stopLoading();mode="REVIEW";detach(web);root.removeAllViews();
  LinearLayout bar=row();weighted(bar,button("返回監控",this::showMain));weighted(bar,button("重新載入",()->web.reload()));weighted(bar,button("登出 App",this::logout));root.addView(bar);
  root.addView(text("ATAK 帳號審核",20));
  root.addView(text("沿用監控 App 的管理員與二階段驗證授權；返回監控可繼續使用。",13));
  root.addView(web,new LinearLayout.LayoutParams(-1,0,1));web.loadUrl(ORIGIN+"/_taya/review/start");
 }
 private void showFly(){
  if(!authenticated)return;mode="CHARTS";detach(web);root.removeAllViews();
  LinearLayout bar=row();weighted(bar,button("返回監控",this::showMain));weighted(bar,button("登出",this::logout));root.addView(bar);
  root.addView(web,new LinearLayout.LayoutParams(-1,0,1));web.loadUrl(ORIGIN+"/_taya/fly");
 }
 private void showControl(){
  if(!authenticated)return;mode="CHARTS";detach(web);root.removeAllViews();
  LinearLayout bar=row();weighted(bar,button("返回監控",this::showMain));weighted(bar,button("登出",this::logout));root.addView(bar);
  root.addView(web,new LinearLayout.LayoutParams(-1,0,1));web.loadUrl(ORIGIN+"/_taya/control");
 }
 private void showCharts(){
  if(!authenticated)return;mode="CHARTS";detach(web);root.removeAllViews();
  LinearLayout bar=row();weighted(bar,button("返回監控",this::showMain));weighted(bar,button("登出",this::logout));root.addView(bar);
  root.addView(web,new LinearLayout.LayoutParams(-1,0,1));web.loadUrl(ORIGIN+"/?view=devices");
 }
 private void startPolling(){if(!foreground||!authenticated||poll!=null)return;poll=network.scheduleWithFixedDelay(this::refresh,0,30,TimeUnit.SECONDS);}
 private void stopPolling(){if(poll!=null){poll.cancel(false);poll=null;}}
 private void refresh(){
  if(!authenticated||!refreshing.compareAndSet(false,true))return;final int expected=epoch;
  network.execute(()->{
   try{
    JSONObject devices;try{devices=api("/_taya/devices-status",null,10000);}catch(AuthExpired e){throw e;}catch(Exception e){devices=new JSONObject();}
    JSONObject router=null,ots=null;try{router=api("/_taya/router",null,10000);}catch(AuthExpired e){throw e;}catch(Exception ignored){}
    try{ots=api("/_taya/ots-status",null,10000);}catch(AuthExpired e){throw e;}catch(Exception ignored){}
    JSONObject mining;try{mining=api("/_taya/mining/status",null,10000);}catch(AuthExpired e){throw e;}catch(Forbidden e){mining=new JSONObject().put("requiresMfa",true);}catch(Exception e){mining=new JSONObject().put("unavailable",true);}
    try{mining.put("pool",api("/_taya/mining/pool",null,12000));}catch(AuthExpired e){throw e;}catch(Exception e){mining.put("poolUnavailable",true);}
    try{mining.put("ups",api("/_taya/ups-status",null,8000));}catch(AuthExpired e){throw e;}catch(Exception e){mining.put("upsUnavailable",true);}
    final JSONObject routerData=router,otsData=ots,miningData=mining,deviceData=devices;
    onUi(()->{if(epoch!=expected||!authenticated)return;render(deviceData,routerData,otsData,miningData);});
   }catch(AuthExpired e){onUi(()->{if(epoch==expected)showLogin("登入已到期，請重新登入");});}
   catch(Exception e){onUi(()->{if(epoch==expected&&connection!=null)connection.setText("監控暫時無法更新，畫面為上次取得的資料");});}
   finally{refreshing.set(false);}
  });
 }
 private String pct(JSONObject info,String key){return !(info.opt(key) instanceof Number)?"—":String.format(Locale.TAIWAN,"%.1f%%",info.optDouble(key));}
 private void card(String title,String detail){LinearLayout card=column();card.setPadding(dp(12),dp(8),dp(12),dp(8));card.setBackgroundColor(Color.WHITE);card.addView(text(title,17));card.addView(text(detail,14));LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);p.bottomMargin=dp(8);cards.addView(card,p);}
 private void render(JSONObject data,JSONObject router,JSONObject ots,JSONObject mining){
  cards.removeAllViews();miningCard(mining);poolCard(mining.optJSONObject("pool"));upsCard(mining.optJSONObject("ups"));JSONArray list=data.optJSONArray("devices");
  if(list!=null)for(int i=0;i<list.length();i++){
   JSONObject device=list.optJSONObject(i);if(device==null)continue;JSONObject info=device.optJSONObject("info");if(info==null)info=new JSONObject();
   String name=device.optString("name","設備"),status=device.optString("status","unknown");String line=(status.equals("up")?"在線":"狀態："+status)+" · CPU "+pct(info,"cpu")+" · RAM "+pct(info,"memory")+"\n磁碟 "+pct(info,"disk");
   if(info.opt("temperature") instanceof Number)line+=" · 溫度 "+String.format(Locale.TAIWAN,"%.1f°C",info.optDouble("temperature"));
   card(name,line);
  }
  if(router!=null){card("路由器採集","採集狀態："+router.optString("state","unknown"));}
  if(ots!=null){card("OpenTAKServer","API 正常 · 版本 "+ots.optString("version","—"));}
  connection.setText("更新："+java.text.DateFormat.getTimeInstance().format(new Date())+" · NAS 安全連線");
 }
 private String miningNumber(JSONObject state,String key,String unit){return state.opt(key) instanceof Number?String.format(Locale.TAIWAN,"%.1f",state.optDouble(key))+unit:"—";}
 private void miningCard(JSONObject data){
  LinearLayout panel=column();panel.setPadding(dp(12),dp(8),dp(12),dp(8));panel.setBackgroundColor(Color.WHITE);panel.addView(text("筆電挖礦 · Pearl（PRL）",17));cards.addView(panel);
  if(data.optBoolean("requiresMfa")){panel.addView(text("須重新登入並完成 OpenTAKServer 二階段驗證，才能讀取與控制挖礦。",14));panel.addView(button("登出並重新驗證",this::logout));return;}
  if(data.optBoolean("unavailable")){panel.addView(text("挖礦服務暫時無法連線，請確認 NAS 已更新。",14));return;}
  boolean paired=data.optBoolean("paired"),online=data.optBoolean("online");JSONObject state=data.optJSONObject("status");if(state==null)state=new JSONObject();
  boolean running=state.optBoolean("running"),resting=state.optBoolean("resting");
  panel.addView(text(!paired?"尚未配對筆電":!online?"筆電未連線；下方可能是上次回報資料":running?"礦工程序執行中":resting?"定時休息中 · 剩餘約 "+((state.optInt("restSeconds")+59)/60)+" 分鐘":"挖礦已停止",14));
  if(!paired)panel.addView(text("請在電腦端匯出配對公開金鑰，完成 NAS 配對後開啟同步。",12));
  if(data.optJSONObject("status")!=null)panel.addView(text(state.optString("gpu","NVIDIA GPU")+"\n溫度 "+miningNumber(state,"temperature","°C")+" · 功耗 "+miningNumber(state,"watts"," W")+" · GPU "+miningNumber(state,"usage","%")+"\n功率上限 "+miningNumber(state,"powerLimit"," W"),13));
  boolean ready=online&&data.isNull("pending")&&!miningBusy;
  LinearLayout actions=row();Button start=button("啟動挖礦",()->miningCommand("start",null,null));start.setEnabled(ready&&!running&&!resting&&state.optBoolean("configured")&&state.optBoolean("onAC")&&state.opt("temperature") instanceof Number&&state.optDouble("temperature")<85);
  Button stop=button("停止挖礦",()->miningCommand("stop",null,null));stop.setEnabled(ready&&(running||resting));weighted(actions,start);weighted(actions,stop);panel.addView(actions);
  JSONObject schedule=state.optJSONObject("schedule");
  if(schedule!=null){
   String status=schedule.optBoolean("enabled")?"每挖礦 "+schedule.optString("hours")+" 小時，休息 "+schedule.optInt("minutes")+" 分鐘":"已關閉";
   panel.addView(text("定時休息 · "+status,13));
   Button editSchedule=button("設定定時休息",()->editMiningSchedule(schedule));
   editSchedule.setEnabled(ready&&!running&&!resting);
   panel.addView(editSchedule);
   if(running||resting)panel.addView(text("先停止挖礦即可修改休息設定。",12));
  }else if(online)panel.addView(text("請更新筆電端以同步定時休息設定。",12));
  final int min=Math.max(65,state.optInt("minPower",65)),max=Math.min(115,state.optInt("maxPower",115));
  Button adjust=button("調整 GPU 功率",()->{EditText value=new EditText(this);value.setInputType(android.text.InputType.TYPE_CLASS_NUMBER);value.setHint(min+"–"+max+" W");new android.app.AlertDialog.Builder(this).setTitle("GPU 功率上限").setView(value).setNegativeButton("取消",null).setPositiveButton("套用",(dialog,which)->{try{int watts=Integer.parseInt(value.getText().toString());if(watts<min||watts>max)throw new NumberFormatException();miningCommand("power",watts,null);}catch(NumberFormatException e){notice("請輸入 "+min+"–"+max+" W 的整數");}}).show();});adjust.setEnabled(ready&&state.optBoolean("powerSupported")&&min<=max);panel.addView(adjust);
  if(!state.optBoolean("powerSupported"))panel.addView(text("驅動未提供可調整的功率上限。",12));
  JSONObject result=data.optJSONObject("lastResult");if(!data.isNull("pending"))panel.addView(text("指令已排入，等待筆電確認…",12));else if(result!=null)panel.addView(text(result.optBoolean("ok")?"筆電已確認指令完成":"筆電未完成指令："+result.optString("error","請確認電腦端"),12));
 }
 private void poolCard(JSONObject data){
  if(data==null){card("PearlHash 礦池帳戶","暫時無法讀取，請確認 NAS 已更新並完成 MFA。");return;}
  if(data.optBoolean("unavailable")){card("PearlHash 礦池帳戶",data.optString("error","PearlHash 暫時無法讀取，請至礦池原頁確認"));}
  else{
   JSONObject rates=data.optJSONObject("hashrate");
   String detail="Pearlhash.io · "+data.optString("method","—")+"\n在線礦工 "+data.optInt("workers_online")+" · 5m 算力 "+(rates==null?"—":String.format(Locale.TAIWAN,"%.2f TH/s",rates.optDouble("avg_5m")/1e12))+"\n可支付 "+data.optString("balance","—")+" · 待結算 "+data.optString("pending","—")+" PEARL\n已支付 "+data.optString("paid","—")+" · 近 7 日收益 "+data.optString("earnings_total","—")+" PEARL\n資料時間 "+data.optString("observedAt","—");
   card("PearlHash 礦池帳戶",detail);
  }
  final String poolUrl=data.optString("url",data.optString("accountUrl",""));
  if(poolUrl.startsWith("https://pearlhash.io/")){
   cards.addView(button("開啟礦池帳戶原頁",()->{try{startActivity(new Intent(Intent.ACTION_VIEW,Uri.parse(poolUrl)));}catch(Exception e){notice("找不到瀏覽器");}}));
  }
 }
 private void upsCard(JSONObject data){
  if(data==null){card("UPS 用電與預估電費","暫時無法讀取 UPS，電費估算不可用。");return;}
  JSONObject day=data.optJSONObject("day"),month=data.optJSONObject("month30");
  if(!(data.opt("watts") instanceof Number)||day==null||month==null){card("UPS 用電與預估電費","UPS 未提供足夠功率資料，無法估算電費。");return;}
  card("UPS 用電與預估電費",String.format(Locale.TAIWAN,"%s · %s功率 %.1f W\n每日約 %.2f 度／NT$%.2f\n每月（30 天）約 %.2f 度／NT$%.2f\n單價 NT$2／度。以目前功率持續運作推算，非累計實際帳單；涵蓋 UPS 所有連接設備，不含 UPS 本身損耗。",data.optString("model","UPS"),data.optBoolean("estimated")?"估算":"回報",data.optDouble("watts"),day.optDouble("kwh"),day.optDouble("cost"),month.optDouble("kwh"),month.optDouble("cost")));
 }
 private void editMiningSchedule(JSONObject schedule){
  LinearLayout fields=column();fields.setPadding(dp(24),0,dp(24),0);
  android.widget.CheckBox enabled=new android.widget.CheckBox(this);
  enabled.setText("啟用定時休息");enabled.setChecked(schedule.optBoolean("enabled"));fields.addView(enabled);
  EditText hours=new EditText(this),minutes=new EditText(this);
  hours.setInputType(android.text.InputType.TYPE_CLASS_NUMBER|android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL);
  minutes.setInputType(android.text.InputType.TYPE_CLASS_NUMBER);
  hours.setHint("挖礦時數（0.1–168 小時）");hours.setText(schedule.optString("hours"));
  minutes.setHint("休息時間（1–1440 分鐘）");minutes.setText(schedule.optString("minutes"));
  fields.addView(text("每次挖礦（小時）",13));fields.addView(hours);
  fields.addView(text("休息（分鐘）",13));fields.addView(minutes);
  android.app.AlertDialog dialog=new android.app.AlertDialog.Builder(this).setTitle("定時休息")
   .setView(fields).setNegativeButton("取消",null).setPositiveButton("儲存",null).show();
  dialog.getButton(android.app.AlertDialog.BUTTON_POSITIVE).setOnClickListener(view->{
   double miningHours;
   try{
    java.math.BigDecimal value=new java.math.BigDecimal(hours.getText().toString().trim()).stripTrailingZeros();
    if(value.scale()>1||value.compareTo(new java.math.BigDecimal("0.1"))<0||value.compareTo(java.math.BigDecimal.valueOf(168))>0)throw new NumberFormatException();
    miningHours=value.doubleValue();
   }catch(NumberFormatException e){hours.setError("請輸入 0.1–168 小時，最多一位小數");return;}
   int restMinutes;
   try{restMinutes=Integer.parseInt(minutes.getText().toString().trim());if(restMinutes<1||restMinutes>1440)throw new NumberFormatException();}
   catch(NumberFormatException e){minutes.setError("請輸入 1–1440 分鐘的整數");return;}
   try{
    JSONObject settings=new JSONObject().put("enabled",enabled.isChecked()).put("hours",miningHours).put("minutes",restMinutes);
    miningCommand("schedule",null,settings);dialog.dismiss();
   }catch(org.json.JSONException e){notice("無法讀取定時休息設定");}
  });
 }
 private void miningCommand(String action,Integer watts,JSONObject settings){
  if(!authenticated||miningBusy)return;miningBusy=true;final int expected=epoch;
  network.execute(()->{try{JSONObject body=new JSONObject().put("action",action);if(watts!=null)body.put("watts",watts);if(settings!=null)body.put("settings",settings);api("/_taya/mining/command",body,12000);onUi(()->{if(epoch==expected)notice("指令已排入，等待筆電確認；請更新狀態查看結果");});}
   catch(AuthExpired e){onUi(()->{if(epoch==expected)showLogin("登入已到期，請重新登入");});}
   catch(Forbidden e){onUi(()->{if(epoch==expected)notice("請重新登入並完成二階段驗證");});}
   catch(Exception e){onUi(()->{if(epoch==expected)notice("指令未送出，請確認筆電連線與設定，或等待前一指令完成");});}
   finally{miningBusy=false;onUi(()->{if(epoch==expected&&authenticated)refresh();});}
  });
 }
 private void logout(){
  if(!authenticated)return;final int expected=epoch;if(logout!=null)logout.setEnabled(false);
  network.execute(()->{try{api("/_taya/auth/logout",new JSONObject(),10000);onUi(()->{if(epoch!=expected)return;authenticated=false;stopPolling();web.stopLoading();web.clearHistory();WebStorage.getInstance().deleteAllData();CookieManager.getInstance().removeAllCookies(ok->{CookieManager.getInstance().flush();showLogin("已登出");});});}
   catch(Exception e){onUi(()->{if(epoch==expected){if(logout!=null)logout.setEnabled(true);notice("登出未完成，請確認連線後重試");}});}});
 }
 private static class AuthExpired extends IOException {}
 private static class Forbidden extends IOException {}
 private JSONObject api(String path,JSONObject body,int timeout)throws Exception{
  if(!path.startsWith("/_taya/")||path.contains(".."))throw new IOException("Invalid API path");
  HttpURLConnection connection=(HttpURLConnection)new URL(ORIGIN+path).openConnection();
  connection.setInstanceFollowRedirects(false);connection.setUseCaches(false);connection.setConnectTimeout(10000);connection.setReadTimeout(timeout);connection.setRequestProperty("Accept","application/json");connection.setRequestProperty("Cache-Control","no-store");
  String cookies=CookieManager.getInstance().getCookie(ORIGIN);if(cookies!=null)connection.setRequestProperty("Cookie",cookies);
  try{
   if(body!=null){connection.setRequestMethod("POST");connection.setDoOutput(true);connection.setRequestProperty("Origin",ORIGIN);connection.setRequestProperty("Content-Type","application/json; charset=utf-8");byte[] bytes=body.toString().getBytes(StandardCharsets.UTF_8);connection.setFixedLengthStreamingMode(bytes.length);try(OutputStream out=connection.getOutputStream()){out.write(bytes);}}
   int status=connection.getResponseCode();if(status==401||status==302)throw new AuthExpired();if(status==403)throw new Forbidden();if(status<200||status>=300)throw new IOException("HTTP "+status);
   for(Map.Entry<String,List<String>> header:connection.getHeaderFields().entrySet())if("Set-Cookie".equalsIgnoreCase(header.getKey()))for(String value:header.getValue())CookieManager.getInstance().setCookie(ORIGIN,value);
   CookieManager.getInstance().flush();
   try(InputStream input=connection.getInputStream();ByteArrayOutputStream output=new ByteArrayOutputStream()){byte[] buffer=new byte[4096];int n;while((n=input.read(buffer))!=-1){if(output.size()+n>262144)throw new IOException("Response too large");output.write(buffer,0,n);}return new JSONObject(new String(output.toByteArray(),StandardCharsets.UTF_8));}
  }finally{connection.disconnect();}
 }

 @Override protected void onResume(){super.onResume();foreground=true;if(web!=null)web.onResume();startPolling();}
 @Override protected void onPause(){foreground=false;stopPolling();if(web!=null)web.onPause();super.onPause();}
 @Override protected void onDestroy(){stopPolling();network.shutdownNow();ui.removeCallbacksAndMessages(null);if(web!=null){detach(web);web.destroy();}super.onDestroy();}
 @Override public void onBackPressed(){if(mode.equals("CHARTS")||mode.equals("REVIEW"))showMain();else if(mode.equals("LOGIN")&&web.canGoBack())web.goBack();else super.onBackPressed();}
}
