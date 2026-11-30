/* Andamento de uma tarefa demorada: consulta o Exato a cada poucos segundos, mostra a etapa e leva ao resultado quando termina. */
(function(){
  var card=document.getElementById('tf-card'); if(!card) return;
  var url=card.getAttribute('data-estado'),etapa=document.getElementById('tf-etapa'),tempo=document.getElementById('tf-tempo'),erro=document.getElementById('tf-erro'),msg=document.getElementById('tf-msg'),volta=document.getElementById('tf-volta'),link=document.getElementById('tf-link'),barra=document.getElementById('tf-barra');
  var falhas=0;
  function mm(s){return s>=60?Math.floor(s/60)+' min '+('0'+(s%60)).slice(-2)+' s':s+' s';}
  function ciclo(){
    fetch(url,{cache:'no-store',credentials:'same-origin'}).then(function(r){
      if(r.status===404){throw new Error('sumiu');}
      return r.json();
    }).then(function(e){
      falhas=0;
      if(e.pronto){location.href=e.destino;return;}
      if(e.erro){etapa.textContent='Não foi possível concluir.';msg.textContent=e.erro;erro.hidden=false;barra.hidden=true;if(e.voltar)link.href=e.voltar;volta.hidden=false;return;}
      etapa.textContent=e.etapa||'Trabalhando...';tempo.textContent='Trabalhando há '+mm(e.segundos||0)+'. Pode levar alguns minutos quando a empresa tem muitas notas. Pode sair desta página: o Exato continua e o resultado fica guardado.';
      setTimeout(ciclo,2000);
    }).catch(function(x){
      if(x&&x.message==='sumiu'){etapa.textContent='Esta tarefa não está mais na memória do Exato.';msg.textContent='O Exato pode ter reiniciado. Se era uma auditoria, confira a lista de auditorias: ela pode ter terminado.';erro.hidden=false;barra.hidden=true;volta.hidden=false;return;}
      falhas++; if(falhas>40){etapa.textContent='Perdi a conexão com o Exato.';msg.textContent='Recarregue a página em alguns instantes.';erro.hidden=false;barra.hidden=true;return;}
      setTimeout(ciclo,3000);
    });
  }
  setTimeout(ciclo,800);
})();
