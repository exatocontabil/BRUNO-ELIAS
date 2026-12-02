"""Exato Web: pedido do usuário (Auditoria > buscar só os XML que faltam) passa na frente da busca automática: roda entre uma empresa e a próxima."""
import os, sys, tempfile, threading, time
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_pri_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'k'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes')); sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from web import cofre as cm
from web.app import criar_app
from ajuda_web import gerar_a1
app = criar_app(importador=cm.ImportadorFalso()); core = app.state.core; motor = app.state.motor; cofre = app.state.cofre; core.init_database()
CNPJS = ['11222333000181', '45723174000110', '11444777000161', '54865676000177']
for i, c in enumerate(CNPJS): core.db_register_company(c, f'EMPRESA {i} LTDA'); cofre.guardar(c, gerar_a1(c, 's'), 's')
ordem = []
def falso(cnpj, thumb, fams=None, recomecar=False):
    ordem.append(cnpj); time.sleep(0.4); return {'ok': True, 'estado': 'x', 'novos': 0, 'duplicados': 0, 'adiado': False, 'results': {}, 'vinculo': False}
motor.buscar_xml = falso
# 1) rodada em andamento: o pedido entra na fila e roda ANTES das empresas que faltam (depois da que está sendo buscada)
th = threading.Thread(target=lambda: motor.rodada(tipos=('nfe',), manual=True)); th.start()
while not ordem: time.sleep(0.02)          # a 1ª empresa está sendo buscada
def pedido(): ordem.append('PRIORIDADE'); assert motor.estado['rodando']
assert motor.enfileirar_prioritario(pedido) == 'fila'
th.join(30); motor.aguardar_pos()
assert ordem[0] == CNPJS[0] or ordem[0] in CNPJS; assert ordem.index('PRIORIDADE') == 1, ordem          # logo depois da empresa em curso, antes das outras 3
assert len(ordem) == 5 and not motor.estado['rodando'] and motor._trava.acquire(blocking=False); motor._trava.release()
# 2) sem rodada: roda já, em linha própria, e libera a busca
feito = threading.Event(); ordem.clear()
assert motor.enfileirar_prioritario(lambda: (ordem.append('SOZINHO'), feito.set())) == 'agora'
assert feito.wait(5); time.sleep(0.3)
assert not motor.estado['rodando'] and motor._trava.acquire(blocking=False); motor._trava.release()
# 3) pedido que chega no instante em que a rodada acaba não fica esquecido
ordem.clear(); motor._trava.acquire(); motor.estado['rodando'] = True
motor.enfileirar_prioritario(lambda: ordem.append('TARDE'))
motor.estado.update(rodando=False); motor._trava.release(); motor._drenar_se_ocioso(); time.sleep(0.5)
assert ordem == ['TARDE'] and motor._trava.acquire(blocking=False); motor._trava.release()
# 4) o painel de andamento da rodada volta ao normal depois do pedido
ordem.clear(); alvo = {}
def pedido2(): motor.estado.update(empresa='OUTRA', indice=1, total=1)
def captura(cnpj, thumb, fams=None, recomecar=False):
    if len(ordem) == 0: motor.enfileirar_prioritario(pedido2)
    ordem.append(cnpj); alvo[len(ordem)] = (motor.estado.get('indice'), motor.estado.get('total')); return {'ok': True, 'estado': 'x', 'novos': 0, 'duplicados': 0, 'adiado': False, 'results': {}, 'vinculo': False}
motor.buscar_xml = captura; motor.rodada(tipos=('nfe',), manual=True); motor.aguardar_pos()
assert alvo[2] == (2, 4), alvo          # "2 de 4", não "1 de 1"
print('Exato Web (prioridade na busca): OK')
