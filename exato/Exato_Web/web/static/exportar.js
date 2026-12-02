/* Tela "Baixar XMLs (ZIP)": acompanha em tempo real os ZIPs que estão sendo gerados (sem recarregar a página inteira).
   Atualiza "Gerando • X de Y" a cada 2 s; quando um ZIP fica pronto (ou dá erro), recarrega a tela uma vez para mostrar o botão Baixar e os detalhes. */
(function(){
  var linhas=Array.prototype.slice.call(document.querySelectorAll('tr[data-estado="gerando"]')); if(!linhas.length) return;
  var acabou=false;
  function texto(e){var t='Gerando';if(e.total){t+=' • '+(e.feito||0)+' de '+e.total;var p=Math.floor(100*(e.feito||0)/e.total);t+=' ('+Math.min(p,99)+'%)';}else t+='...';return t;}
  function ver(l){
    return fetch('/exportar/estado?jid='+encodeURIComponent(l.getAttribute('data-job')),{credentials:'same-origin',cache:'no-store'}).then(function(r){
      if(r.status===401){location.reload();return null;} return r.ok?r.json():null;
    }).then(function(e){
      if(!e||acabou) return; var span=l.querySelector('[data-situacao]');
      if(e.estado==='pronto'||e.estado==='erro'){acabou=true;location.reload();return;}
      if(span)span.textContent=texto(e);
    }).catch(function(){});
  }
  function ciclo(){if(acabou) return; if(!document.hidden)Promise.all(linhas.map(ver)); setTimeout(ciclo,2000);}
  document.addEventListener('visibilitychange',function(){if(!document.hidden&&!acabou)linhas.forEach(ver);});
  setTimeout(ciclo,800);
})();
