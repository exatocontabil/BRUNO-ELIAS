"""Exato Web: tarefas demoradas em segundo plano (auditoria de empresa com muitas notas não depende de um pedido aberto) e lista de auditorias leve."""
import json, os, sys, tempfile, threading, time
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_tar_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_EXIGIR_2FA'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'x'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes')); sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from fastapi.testclient import TestClient
from web import config, cofre as cm, auditoria as aud, tarefas as tf
from web.app import criar_app

def esperar(t, tid, seg=5):
    for _ in range(int(seg * 50)):
        e = t.estado(tid)
        if not e['rodando']: return e
        time.sleep(0.02)
    raise AssertionError('tarefa não terminou')
erros = []; t = tf.Tarefas(registrar_erro=erros.append)
# sucesso: devolve o destino, conta as etapas, e o pedido que a iniciou responde na hora
liberar = threading.Event(); etapas = []
def lenta(avisar): avisar('Etapa 1'); etapas.append(1); liberar.wait(5); avisar('Etapa 2'); return '/auditoria/xyz'
tid = t.iniciar('Auditando', lenta, 7, voltar='/auditoria', chave='aud:1'); assert tid
time.sleep(0.1); e = t.estado(tid); assert e['rodando'] and e['etapa'] == 'Etapa 1' and not e['pronto'] and e['titulo'] == 'Auditando'
assert t.iniciar('Auditando', lenta, 7, chave='aud:1') is None          # a mesma chave não roda duas vezes ao mesmo tempo
assert t.iniciar('Outra', lambda a: None, 7, chave='aud:2')             # outra chave pode
liberar.set(); e = esperar(t, tid); assert e['pronto'] and e['destino'] == '/auditoria/xyz' and not e['erro'] and e['etapa'] == 'Etapa 2'
assert t.iniciar('Auditando', lambda a: None, 7, chave='aud:1')          # terminou: libera a chave
# erro para a pessoa (em português), com para onde voltar; e erro inesperado vira mensagem clara + registro para o suporte
def com_erro(avisar): raise tf.TarefaErro('O Excel está errado.', '/auditoria?x=1')
tid = t.iniciar('A', com_erro, 7, voltar='/inicio'); e = esperar(t, tid); assert e['erro'] == 'O Excel está errado.' and e['voltar'] == '/auditoria?x=1' and not e['pronto']
def quebra(avisar): raise RuntimeError('detalhe tecnico')
tid = t.iniciar('A', quebra, 7); e = esperar(t, tid); assert 'detalhe tecnico' not in e['erro'] and 'guardado para o suporte' in e['erro'] and len(erros) == 1
# só a própria pessoa (ou administrador) vê a tarefa
tid = t.iniciar('A', lambda a: None, 7); esperar(t, tid)
assert t.estado(tid, 7) and t.estado(tid, 8) is None and t.estado(tid, 8, admin=True) and t.estado('nao-existe') is None

# telas: acesso restrito e página de andamento
app = criar_app(importador=cm.ImportadorFalso()); core = app.state.core; config.EXIGIR_2FA = False
app.state.motor.cfg['primeiros_passos'] = {'concluido': True}
core.db_auth_register_user('Ana', 'ana@exemplo.com.br', 'SenhaForte#2026'); core.db_auth_register_user('Beto', 'beto@exemplo.com.br', 'SenhaForte#2026')
def cliente(email):
    c = TestClient(app, base_url='http://testserver', follow_redirects=False); c.get('/login'); tk = c.cookies.get('exato_csrf'); c.post('/login', data={'email': email, 'senha': 'SenhaForte#2026', 'csrf': tk}); return c
ana = cliente('ana@exemplo.com.br'); beto = cliente('beto@exemplo.com.br'); anon = TestClient(app, base_url='http://testserver', follow_redirects=False)
uid_ana = core.db_auth_get_user('ana@exemplo.com.br')['id']
tid = app.state.tarefas.iniciar('Auditando as notas', lambda a: (a('Comparando...'), time.sleep(0.3), '/auditoria/abc')[-1], uid_ana, voltar='/auditoria')
r = ana.get('/tarefa/' + tid); assert r.status_code == 200 and 'Auditando as notas' in r.text and 'tarefa.js' in r.text and 'Pode sair desta página' in r.text
assert ana.get(f'/tarefa/{tid}/estado').json()['titulo'] == 'Auditando as notas'
assert beto.get(f'/tarefa/{tid}/estado').status_code == 404 and beto.get('/tarefa/' + tid).status_code == 303           # outra pessoa não vê
assert anon.get(f'/tarefa/{tid}/estado').status_code == 401 and anon.get('/tarefa/' + tid).status_code == 303
time.sleep(0.6); assert ana.get(f'/tarefa/{tid}/estado').json()['destino'] == '/auditoria/abc'

# lista de auditorias leve: não lê as linhas de cada auditoria (empresa com milhares de notas)
pasta = aud.pasta_auditorias() / '20260930_100000_11222333000181'; pasta.mkdir(parents=True)
resumo = {'id': pasta.name, 'cnpj': '11222333000181', 'empresa': 'GRANDE LTDA', 'periodo': ['2026-09-01', '2026-09-30'], 'tipos': ['nfe'], 'criada_em': '2026-09-30T10:00:00', 'status': 'ok', 'pdf': 'x.pdf',
          'linhas': [{'situacao': 'Conciliado', 'numero': str(i)} for i in range(10000)]}
(pasta / 'resumo.json').write_text(json.dumps(resumo), encoding='utf-8')
h = aud.historico(10); assert len(h) == 1 and h[0].get('carregando') and h[0]['cnpj'] == '11222333000181' and h[0]['criada_em'] == '2026-09-30T10:00:00' and 'linhas' not in h[0]          # a lista abre NA HORA (a antiga aparece como "carregando")
for _ in range(100):
    if (pasta / 'resumo_leve.json').exists() and not aud._construindo['ativo']: break
    time.sleep(0.05)
h = aud.historico(10); assert len(h) == 1 and h[0]['empresa'] == 'GRANDE LTDA' and not h[0].get('carregando') and 'linhas' not in h[0]          # preparada em segundo plano: agora tem tudo
assert (pasta / 'resumo_leve.json').stat().st_size < 2000 and json.loads((pasta / 'resumo_leve.json').read_text())['linhas_total'] == 10000
(pasta / 'resumo.json').write_text('arquivo enorme que nao deve ser lido pela lista', encoding='utf-8')
assert aud.historico(10)[0]['empresa'] == 'GRANDE LTDA'                                   # a lista usa só o arquivo leve
pasta2 = aud.pasta_auditorias() / '20260930_110000_11222333000181'; pasta2.mkdir(); aud._gravar(pasta2, dict(resumo, id=pasta2.name, linhas=[{'a': 1}]))
assert [x['id'] for x in aud.historico(10)][:2] == [pasta2.name, pasta.name]
aud.atualizar(pasta2.name, busca={'mensagem': 'x'}); assert json.loads((pasta2 / 'resumo_leve.json').read_text())['busca'] == {'mensagem': 'x'} and 'linhas' in json.loads((pasta2 / 'resumo.json').read_text())          # atualizar mantém os dois
# a tela da lista de auditorias abre mesmo com auditorias antigas sem resumo leve
novo = aud.pasta_auditorias() / '20260930_120000_11222333000181'; novo.mkdir(); (novo / 'resumo.json').write_text(json.dumps(dict(resumo, id=novo.name, linhas=[])), encoding='utf-8')
r = ana.get('/auditoria'); assert r.status_code == 200 and 'Carregando' in r.text
# telas lentas ficam anotadas (sem dados de ninguém) para o suporte
import web.app as _wa
log_lento = config.DADOS / 'logs' / 'lentidao.log'; assert not log_lento.exists()
import types as _t2
app.state.registrar_lenta(_t2.SimpleNamespace(method='GET', url=_t2.SimpleNamespace(path='/auditoria')), 7.42)
linha = log_lento.read_text(encoding='utf-8').strip(); assert linha.endswith('7.4 s  GET /auditoria') and 'ana' not in linha and '@' not in linha          # só a tela e o tempo, nada de pessoa
log_lento.write_bytes(b'x' * (1024 * 1024 + 10)); app.state.registrar_lenta(_t2.SimpleNamespace(method='POST', url=_t2.SimpleNamespace(path='/x')), 4.0)
assert (config.DADOS / 'logs' / 'lentidao.log.1').exists() and log_lento.stat().st_size < 200          # passou de 1 MB: recomeça
print('Exato Web (tarefas em segundo plano): OK')
