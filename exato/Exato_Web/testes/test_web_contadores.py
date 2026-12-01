"""Exato Web: vários certificados de contador (pessoa). A busca testa um por um quando a SEFAZ diz que o certificado não é o contador da empresa, e lembra qual funcionou."""
import os, sys, tempfile
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_cont_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'k'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes')); sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from web import cofre as cm
from web.app import criar_app
from ajuda_web import gerar_a1
imp = cm.ImportadorFalso(); app = criar_app(importador=imp); core = app.state.core; motor = app.state.motor; cofre = app.state.cofre; core.init_database()
A = '11222333000181'; B = '45723174000110'; core.db_register_company(A, 'EMPRESA A LTDA'); core.db_register_company(B, 'EMPRESA B LTDA')
i1 = cofre.guardar(cofre.vaga_escritorio('CONTADOR UM:08456890960'), gerar_a1('08456890960', 's1', nome='CONTADOR UM'), 's1')
i2 = cofre.guardar(cofre.vaga_escritorio('CONTADORA DOIS:11144477735'), gerar_a1('11144477735', 's2', nome='CONTADORA DOIS'), 's2')
i3 = cofre.guardar(cofre.vaga_escritorio('CONTADOR TRES:52998224725'), gerar_a1('52998224725', 's3', nome='CONTADOR TRES'), 's3')
assert (i1['id'], i2['id'], i3['id']) == ('escritorio', 'escritorio-2', 'escritorio-3') and cofre.ids_escritorio() == ['escritorio', 'escritorio-2', 'escritorio-3']
assert cofre.vaga_escritorio('CONTADOR UM:08456890960') == 'escritorio' and cofre.vaga_escritorio('OUTRO NOME:11144477735') == 'escritorio-2'          # a mesma pessoa (CPF) renova a sua vaga
assert motor.certificados_para(A) == ['escritorio', 'escritorio-2', 'escritorio-3'] and motor.certificado_para(A) == 'escritorio'
cofre.guardar(A, gerar_a1(A, 'sa', nome='EMPRESA A LTDA'), 'sa'); assert motor.certificados_para(A)[0] == A          # o da própria empresa vem primeiro
motor.cfg.setdefault('cert_escritorio_por_empresa', {})[B] = 'escritorio-3'; assert motor.certificados_para(B)[:2] == ['escritorio-3', 'escritorio']          # o que já funcionou vem primeiro
motor.cfg['cert_escritorio_por_empresa'].pop(B)
# a busca: o 1º e o 2º contador não são o contador da empresa B (a SEFAZ recusa); o 3º é
thumbs = {i['thumbprint']: i['id'] for i in (i1, i2, i3)}; tentados = []
def falso(cnpj, thumb, fams=None, recomecar=False):
    tentados.append(thumbs.get(thumb)); ok = thumbs.get(thumb) == 'escritorio-3'
    return {'ok': ok, 'estado': 'Concluído', 'novos': 1 if ok else 0, 'duplicados': 0, 'adiado': False, 'results': {}, 'vinculo': not ok}
motor.buscar_xml = falso
r = motor.rodada(only=[B], tipos=('nfe',), manual=True); motor.aguardar_pos()
assert tentados == ['escritorio', 'escritorio-2', 'escritorio-3'], tentados          # testou um por um até achar
assert motor.cfg['cert_escritorio_por_empresa'][B] == 'escritorio-3' and r['xml_novos'] == 1 and r['xml_ok'] == 1, (motor.cfg['cert_escritorio_por_empresa'], r)
tentados.clear(); r = motor.rodada(only=[B], tipos=('nfe',), manual=True); motor.aguardar_pos()
assert tentados == ['escritorio-3'], tentados          # da próxima vez começa pelo que funcionou
# nenhum serve: tenta todos uma vez e termina com observação (sem repetir sem fim)
def nenhum(cnpj, thumb, fams=None, recomecar=False): tentados.append(thumbs.get(thumb)); return {'ok': False, 'estado': 'x', 'novos': 0, 'duplicados': 0, 'adiado': False, 'results': {}, 'vinculo': True}
motor.buscar_xml = nenhum; tentados.clear(); motor.cfg['cert_escritorio_por_empresa'].pop(B)
r = motor.rodada(only=[B], tipos=('nfe',), manual=True); motor.aguardar_pos(); assert tentados == ['escritorio', 'escritorio-2', 'escritorio-3'] and r['xml_obs'] == 1, (tentados, r)
# empresa com certificado próprio: não usa os dos contadores
tentados.clear(); motor.buscar_xml = lambda c, t, f=None, rec=False: (tentados.append('proprio'), {'ok': True, 'estado': 'x', 'novos': 0, 'duplicados': 0, 'adiado': False, 'results': {}, 'vinculo': False})[1]
motor.rodada(only=[A], tipos=('nfe',), manual=True); motor.aguardar_pos(); assert tentados == ['proprio']
# ---- definir qual contador cuida de cada empresa (tela Contadores)
from fastapi.testclient import TestClient
from web import config
core.db_auth_register_user('Admin', 'admin@exemplo.com.br', 'SenhaForte#2026'); config.EXIGIR_2FA = False
c = TestClient(app, base_url='http://testserver', follow_redirects=False)
assert c.get('/contadores').status_code == 303          # só logado
c.get('/login'); tk = c.cookies.get('exato_csrf'); c.post('/login', data={'email': 'admin@exemplo.com.br', 'senha': 'SenhaForte#2026', 'csrf': tk}); tk = c.cookies.get('exato_csrf') or tk
pg = c.get('/contadores').text; assert 'Contador de cada empresa' in pg and 'Contador Um'.title() in pg and 'Certificado próprio' in pg and 'name="c_' + B in pg and 'name="c_' + A not in pg          # A tem certificado próprio
assert '/contadores' in c.get('/certificados').text and 'Contadores' in c.get('/situacao').text          # no menu e na tela de certificados
motor.cfg['cert_escritorio_por_empresa'].pop(B, None)
r = c.post('/contadores', data={'csrf': 'falso', 'c_' + B: 'escritorio-2'}); assert 'erro=' in r.headers['location'] and not motor.cfg.get('contador_por_empresa')          # sem CSRF não grava
r = c.post('/contadores', data={'csrf': tk, 'c_' + B: 'escritorio-2', 'c_123': 'escritorio', 'c_' + A: 'escritorio-inexistente'}); assert 'ok=' in r.headers['location']
assert motor.cfg['contador_por_empresa'] == {B: 'escritorio-2'}          # inválidos são ignorados
assert motor.certificados_para(B) == ['escritorio-2'] and motor.contador_definido(B) == 'escritorio-2'          # definido: SÓ esse contador
tentados.clear(); motor.buscar_xml = falso; motor.rodada(only=[B], tipos=('nfe',), manual=True); motor.aguardar_pos()
assert tentados == ['escritorio-2'], tentados          # a busca não testa os outros
assert 'selected' in c.get('/contadores').text and 'CONTADORA DOIS'.title() in c.get('/contadores').text
# contador definido venceu ou foi removido: volta ao automático
cofre.remover('escritorio-2')
assert motor.contador_definido(B) is None and motor.certificados_para(B) == ['escritorio', 'escritorio-3']
r = c.post('/contadores', data={'csrf': tk}); assert not motor.cfg['contador_por_empresa']          # tudo em "Automático"
print('Exato Web (vários contadores): OK')
