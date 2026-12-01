/* Tela "Contador de cada empresa": procurar empresa na lista e aplicar um contador a todas as empresas que estão aparecendo. */
(function(){
  var campo=document.getElementById('filtro-emp'),corpo=document.getElementById('linhas-emp'),massa=document.getElementById('em-massa'),botao=document.getElementById('aplicar-massa'); if(!corpo) return;
  function visiveis(){return Array.prototype.filter.call(corpo.rows,function(r){return !r.hidden;});}
  if(campo)campo.addEventListener('input',function(){var t=campo.value.trim().toLowerCase();Array.prototype.forEach.call(corpo.rows,function(r){r.hidden=!!t&&(r.getAttribute('data-busca')||'').indexOf(t)<0;});});
  if(botao&&massa)botao.addEventListener('click',function(){var n=0;visiveis().forEach(function(r){var s=r.querySelector('select[data-contador]');if(s){s.value=massa.value;n++;}});botao.textContent='Aplicado a '+n+' (clique em Salvar)';});
})();
