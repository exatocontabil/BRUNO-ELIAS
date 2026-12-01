/* Recarrega a página depois de alguns segundos (usado enquanto o Exato termina uma conferência em segundo plano). */
(function(){var e=document.getElementById('recarregar'); if(!e) return; var s=parseInt(e.getAttribute('data-segundos')||'8',10)||8; setTimeout(function(){location.reload();},s*1000);})();
