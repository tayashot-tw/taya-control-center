package tw.taya.edgeaiportal;

import java.net.URI;

final class PortalOrigins {
 static final String REVIEW="https://review.example.com";
 static boolean monitor(String url){return exact(url,"monitor.example.com");}
 static boolean allowed(String url,boolean reviewing){return monitor(url)||(reviewing&&exact(url,"review.example.com"));}
 private static boolean exact(String url,String host){
  try{
   URI uri=new URI(url);
   return "https".equalsIgnoreCase(uri.getScheme())&&host.equalsIgnoreCase(uri.getHost())
    &&(uri.getPort()==-1||uri.getPort()==443)&&uri.getRawUserInfo()==null
    &&!url.contains("\\");
  }catch(Exception invalid){return false;}
 }
}
