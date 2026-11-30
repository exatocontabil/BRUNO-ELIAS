/* Tela de entrada: "Salvar a senha neste computador".
   O Exato NUNCA guarda a senha de ninguém. Com a opção marcada, o formulário é enviado do jeito normal e o PRÓPRIO NAVEGADOR (Chrome, Edge...) pergunta se pode guardar a senha no cofre dele, neste computador (é o único jeito de a pergunta do navegador aparecer e não sumir com a troca de página).
   Sem a opção marcada, a entrada é feita em segundo plano, para o navegador não perguntar nada; se falhar, o erro aparece aqui mesmo. O e-mail fica lembrado só quando a opção está marcada. */
(function(){
  var form=document.querySelector('form[action="/login"]'); if(!form) return;
  var linha=document.getElementById('salvar-linha'),cb=document.getElementById('salvar-senha'),email=form.elements['email'],senha=form.elements['senha'],botao=form.querySelector('button');
  var chave='exato_lembrar_email';
  function guardado(){try{return localStorage.getItem(chave)||'';}catch(e){return '';}}
  function lembrar(v){try{if(v)localStorage.setItem(chave,v);else localStorage.removeItem(chave);}catch(e){}}
  if(!linha||!cb||!email||!senha) return;
  linha.hidden=false; var ajuda=document.getElementById('salvar-ajuda'); if(ajuda)ajuda.hidden=false;
  var antes=guardado(); if(antes&&!email.value){email.value=antes;cb.checked=true;try{senha.focus();}catch(e){}}
  var podeFetch=!!(window.fetch&&window.URLSearchParams&&window.FormData);
  function erro(texto){
    var caixa=document.getElementById('entrar-erro');
    if(!caixa){caixa=document.createElement('div');caixa.id='entrar-erro';caixa.className='aviso erro';caixa.setAttribute('role','alert');caixa.appendChild(document.createElement('span'));form.insertBefore(caixa,form.firstChild);}
    caixa.firstChild.textContent=texto;caixa.hidden=false;
  }
  function textoDoErro(html){
    try{var d=new DOMParser().parseFromString(html,'text/html');var s=d.querySelector('.aviso.erro span');if(s&&s.textContent.trim())return s.textContent.trim();}catch(e){}
    return 'Não foi possível entrar. Confira o e-mail e a senha.';
  }
  form.addEventListener('submit',function(ev){
    if(cb.checked){lembrar(email.value);return;}          // envio normal: o navegador oferece guardar a senha
    lembrar('');
    if(!podeFetch) return;
    ev.preventDefault(); if(botao)botao.disabled=true;
    fetch(form.action,{method:'POST',body:new URLSearchParams(new FormData(form)),credentials:'same-origin'}).then(function(r){
      var ok=r.redirected&&!/\/login\/?(\?.*)?$/.test(new URL(r.url).pathname);
      if(!ok){return r.text().then(function(h){erro(textoDoErro(h));if(botao)botao.disabled=false;try{senha.value='';senha.focus();}catch(e){}});}
      location.assign(r.url);
    }).catch(function(){form.submit();});          // sem rede/erro inesperado: volta ao envio normal
  });
})();
