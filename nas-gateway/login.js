const message=document.querySelector('#message');
async function submit(form,path,data){
 const button=form.querySelector('button');button.disabled=true;message.textContent='驗證中…';
 try{const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});if(!(response.headers.get('Content-Type')||'').includes('application/json'))throw Error('網站維護或連線暫時中斷，請稍後重新載入登入頁（HTTP '+response.status+'）');const result=await response.json();
 if(!response.ok)throw Error(result.error||'驗證失敗');
 if(result.mfa){document.querySelector('#password').value='';document.querySelector('#login').hidden=true;document.querySelector('#mfa').hidden=false;message.textContent=result.method==='email'?'請輸入郵件中的驗證碼。':'請輸入驗證器中的驗證碼。';document.querySelector('#code').focus();}
 else{document.querySelector('#password').value='';document.querySelector('#code').value='';const next=new URLSearchParams(location.search).get('next');location.assign(['/_taya/overview','/_taya/fly','/_taya/control'].includes(next)?next:'/_taya/overview');}
 }catch(error){message.textContent=error.message;}finally{button.disabled=false;}
}
document.querySelector('#login').onsubmit=e=>{e.preventDefault();submit(e.target,'/_taya/auth/login',{username:document.querySelector('#username').value,password:document.querySelector('#password').value});};
document.querySelector('#mfa').onsubmit=e=>{e.preventDefault();submit(e.target,'/_taya/auth/mfa',{code:document.querySelector('#code').value});};
