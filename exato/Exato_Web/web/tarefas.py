"""Tarefas demoradas em segundo plano (auditoria de empresa com milhares de notas, etc.).

Por que existe: um pedido que o navegador fica esperando por minutos acaba derrubado no meio do caminho (o navegador, o endereço seguro ou o firewall do escritório cortam
conexões paradas), e a pessoa vê "o site demorou para responder" mesmo com o Exato trabalhando. Aqui o pedido responde NA HORA e a página de andamento consulta o resultado a cada
poucos segundos. Sair da página não interrompe nada. Fica só na memória (se o Exato reiniciar, a tarefa em curso se perde: o resultado de uma auditoria já gravada continua na lista)."""
import threading, time, uuid
from datetime import datetime


class TarefaErro(Exception):
    """Erro para mostrar à pessoa (em português). `volta`: para onde o botão "Voltar" leva."""
    def __init__(self, msg, volta=''): super().__init__(msg); self.volta = volta


class Tarefas:
    def __init__(self, registrar_erro=None):
        self._d = {}; self._trava = threading.Lock(); self._registrar = registrar_erro

    def _limpar(self):
        agora = time.time()
        for k in [k for k, t in self._d.items() if not t['rodando'] and agora - t.get('fim_s', agora) > 2 * 3600]: self._d.pop(k, None)

    def iniciar(self, titulo, funcao, usuario_id, voltar='/', chave=''):
        """Começa `funcao(avisar)` em segundo plano. `funcao` devolve o endereço para onde a pessoa vai quando termina (ou None = `voltar`).
        Com `chave`, só uma tarefa dessa chave roda por vez (devolve None se já há uma)."""
        with self._trava:
            self._limpar()
            if chave and any(t['chave'] == chave and t['rodando'] for t in self._d.values()): return None
            tid = uuid.uuid4().hex[:16]
            t = {'id': tid, 'titulo': titulo, 'usuario': usuario_id, 'voltar': voltar, 'chave': chave, 'rodando': True, 'etapa': 'Começando...', 'erro': '', 'destino': '', 'pronto': False, 'inicio_s': time.time(), 'inicio': datetime.now().isoformat(timespec='seconds')}
            self._d[tid] = t
        def avisar(txt): t['etapa'] = str(txt)[:200]
        def rodar():
            try:
                destino = funcao(avisar); t['destino'] = destino or voltar; t['pronto'] = True
            except TarefaErro as e: t['erro'] = str(e); t['voltar'] = e.volta or voltar
            except Exception as e:
                t['erro'] = 'Não foi possível concluir. O detalhe foi guardado para o suporte.'
                try:
                    if self._registrar: self._registrar(e)
                except Exception: pass
            finally: t['rodando'] = False; t['fim_s'] = time.time()
        threading.Thread(target=rodar, daemon=True, name='tarefa-' + tid).start(); return tid

    def estado(self, tid, usuario_id=None, admin=False):
        """Cópia do estado (ou None se não existe ou não é desta pessoa)."""
        t = self._d.get(str(tid))
        if not t or (usuario_id is not None and not admin and t['usuario'] != usuario_id): return None
        fim = t.get('fim_s') or time.time()
        return {'id': t['id'], 'titulo': t['titulo'], 'rodando': t['rodando'], 'etapa': t['etapa'], 'erro': t['erro'], 'pronto': t['pronto'], 'destino': t['destino'], 'voltar': t['voltar'], 'segundos': int(fim - t['inicio_s'])}
