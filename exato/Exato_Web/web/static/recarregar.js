/* Recarrega a página depois de alguns segundos (usado enquanto o Exato termina um trabalho em segundo plano).
   Com um elemento #recarregar (data-segundos) usa esse tempo; sem ele, 4 segundos. */
(function(){var e=document.getElementById('recarregar'); var s=e?(parseInt(e.getAttribute('data-segundos')||'8',10)||8):4; setTimeout(function(){location.reload();},s*1000);})();
