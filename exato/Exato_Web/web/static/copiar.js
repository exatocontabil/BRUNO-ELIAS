/* Botão "Copiar o texto": copia o conteúdo da caixa indicada em data-alvo e avisa. */
(function(){
  var b=document.getElementById('copiar'); if(!b) return;
  b.addEventListener('click',function(){
    var t=document.getElementById(b.getAttribute('data-alvo')),av=document.getElementById('copiado'); if(!t) return;
    function ok(){if(av){av.hidden=false;setTimeout(function(){av.hidden=true;},3000);}}
    t.focus(); t.select();
    try{ if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(t.value).then(ok,function(){document.execCommand('copy');ok();});return;} document.execCommand('copy'); ok(); }catch(e){}
  });
})();
