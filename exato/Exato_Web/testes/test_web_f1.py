"""Exato Web, fase 1: login com verificação em duas etapas, limite de tentativas, CSRF, cofre A1 criptografado, empresas, situação da busca e documentos."""
import os, re, sys, tempfile, datetime, sqlite3
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'chave-de-teste'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes'))
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from web import config, seguranca, cofre as cofre_mod
from web.app import criar_app


from ajuda_web import gerar_a1


# ---- cofre (sem site)
fake = cofre_mod.ImportadorFalso(); app = criar_app(importador=fake); cofre = app.state.cofre; core = app.state.core
CN = '11222333000181'; PFX = gerar_a1(CN, 'senha-do-a1')
info = cofre.guardar(CN, PFX, 'senha-do-a1', enviado_por='teste')
assert info['titular_cnpj'] == CN and not info['vencido'] and len(info['thumbprint']) == 40
for p in Path(config.DADOS).rglob('*'):          # nada em claro no disco
    if p.is_file() and p.suffix != '.db': b = p.read_bytes(); assert b'senha-do-a1' not in b and PFX[:40] not in b, p
for senha_ruim in ('errada', ''):
    try: cofre.guardar(CN, PFX, senha_ruim); assert False
    except cofre_mod.CofreErro as e: assert 'senha está errada' in str(e)
try: cofre.guardar(CN, b'nao e certificado', 'x'); assert False
except cofre_mod.CofreErro: pass
try: cofre.guardar(CN, gerar_a1(CN, 's', dias=-5), 's'); assert False
except cofre_mod.CofreErro as e: assert 'venceu' in str(e)
try: cofre.guardar('123', PFX, 'senha-do-a1'); assert False
except cofre_mod.CofreErro: pass
with cofre.usar(CN) as th1:
    with cofre.usar(CN) as th2: assert th1 == th2 == info['thumbprint']
    assert fake.eventos.count(('remover', th1)) == 0          # ainda em uso pelo bloco de fora
assert fake.eventos[-1] == ('remover', info['thumbprint'])
try:
    with cofre.usar(CN) as _t: raise RuntimeError('falha na consulta')
except RuntimeError: pass
assert fake.eventos[-1][0] == 'remover'          # sempre retira, mesmo com erro
try:
    with cofre.usar('99888777000166'): pass
    assert False
except cofre_mod.CofreErro as e: assert 'não tem certificado' in str(e)
assert [c['id'] for c in cofre.listar()] == [CN]
# ---- usuários
core.db_auth_register_user('Maria Teste', 'maria@exemplo.com.br', 'SenhaForte#2026')
c = TestClient(app, base_url='http://testserver', follow_redirects=False)
def csrf(): c.get('/login'); return c.cookies.get('exato_csrf')
# sem login: tudo vai para o login
for rota in ('/situacao', '/empresas', '/certificados', '/documentos'): assert c.get(rota).status_code == 303 and c.get(rota).headers['location'] == '/login'
assert c.get('/saude').text == 'ok' and c.get('/openapi.json').status_code == 404 and c.get('/docs').status_code == 404
r = c.get('/login'); assert "frame-ancestors 'none'" in r.headers['content-security-policy'] and r.headers['x-frame-options'] == 'DENY'
# CSRF
assert c.post('/login', data={'email': 'maria@exemplo.com.br', 'senha': 'SenhaForte#2026', 'csrf': 'falso'}).status_code == 400
# senha errada (e limite de tentativas)
tk = csrf()
for i in range(5): assert c.post('/login', data={'email': 'maria@exemplo.com.br', 'senha': 'errada', 'csrf': tk}).status_code == 401
r = c.post('/login', data={'email': 'maria@exemplo.com.br', 'senha': 'SenhaForte#2026', 'csrf': tk}); assert r.status_code == 429 and 'Muitas tentativas' in r.text          # nem a senha certa entra bloqueado
app.state.limite.acertou('testclient', 'maria@exemplo.com.br'); app.state.limite._f.clear()
# login certo -> primeiro acesso exige ativar a verificação
r = c.post('/login', data={'email': 'maria@exemplo.com.br', 'senha': 'SenhaForte#2026', 'csrf': tk}); assert r.status_code == 303 and r.headers['location'] == '/conta/2fa' and 'exato_sessao' not in c.cookies
assert c.get('/situacao').status_code == 303          # ainda sem sessão
r = c.get('/conta/2fa'); seg = re.search(r'<code class="seg">([A-Z2-7]+)</code>', r.text).group(1)
assert '<svg' in r.text and 'scale(5)' in r.text          # QR code para o aplicativo ler
r = c.post('/conta/2fa', data={'codigo': '000000', 'csrf': tk}); assert r.status_code == 400
r = c.post('/conta/2fa', data={'codigo': seguranca.codigo_totp(seg), 'csrf': tk}); assert r.status_code == 303 and r.headers['location'] == '/situacao' and 'exato_sessao' in c.cookies
assert c.get('/situacao').status_code == 200
# sair e entrar de novo: agora pede o código, e o mesmo código não vale duas vezes
copia = c.cookies.get('exato_sessao'); c.post('/sair', data={'csrf': tk}); c.cookies.delete('exato_sessao')
c.cookies.set('exato_sessao', copia); assert c.get('/situacao').status_code == 303          # cookie copiado depois de sair não vale mais
c.cookies.delete('exato_sessao')
r = c.post('/login', data={'email': 'maria@exemplo.com.br', 'senha': 'SenhaForte#2026', 'csrf': tk}); assert r.headers['location'] == '/login/codigo'
r = c.post('/login/codigo', data={'codigo': seguranca.codigo_totp(seg), 'csrf': tk}); assert r.status_code == 401          # mesmo passo já usado na ativação
import time; novo = seguranca.codigo_totp(seg, time.time() + 30)
r = c.post('/login/codigo', data={'codigo': novo, 'csrf': tk}); assert r.status_code == 303 and 'exato_sessao' in c.cookies
# ---- telas
r = c.post('/empresas', data={'cnpj': '11.222.333/0001-80', 'nome': 'ruim', 'csrf': tk}); assert 'inv' in r.headers['location']
r = c.post('/empresas', data={'cnpj': CN, 'nome': 'EMPRESA TESTE LTDA', 'csrf': tk}); assert r.status_code == 303
assert c.post('/empresas', data={'cnpj': CN, 'nome': 'x', 'csrf': 'falso'}).headers['location'].startswith('/empresas?erro')          # CSRF
assert 'EMPRESA TESTE LTDA' in c.get('/empresas').text
r = c.post('/certificados', data={'empresa': CN, 'senha': 'senha-do-a1', 'csrf': tk}, files={'arquivo': ('a1.pfx', PFX, 'application/x-pkcs12')}); assert 'ok=' in r.headers['location']
r = c.post('/certificados', data={'empresa': CN, 'senha': 'errada', 'csrf': tk}, files={'arquivo': ('a1.pfx', PFX, 'application/x-pkcs12')}); assert 'erro=' in r.headers['location']
pg = c.get('/certificados').text; assert 'Guardado' in pg or 'EMPRESA TESTE' in pg and 'senha-do-a1' not in pg
# envio SEM escolher a empresa: certificado de empresa vai para a empresa; o de pessoa (CPF, do contador) vai para o escritório e substitui o anterior
CN2 = '45723174000110'; PFX2 = gerar_a1(CN2, 'senha2', nome='OUTRA EMPRESA LTDA')
r = c.post('/certificados', data={'empresa': '', 'senha': 'senha2', 'csrf': tk}, files={'arquivo': ('a1.pfx', PFX2, 'application/x-pkcs12')}); assert 'ok=' in r.headers['location'] and 'empresa' in r.headers['location'].lower() and cofre.info(CN2), r.headers['location']
PFX_CPF = gerar_a1('08456890960', 'senha3', nome='CONTADOR FULANO')          # 11 dígitos: pessoa, não empresa
r = c.post('/certificados', data={'empresa': '', 'senha': 'senha3', 'csrf': tk}, files={'arquivo': ('a1.pfx', PFX_CPF, 'application/x-pkcs12')}); assert 'ok=' in r.headers['location'] and 'escrit' in r.headers['location'].lower() and cofre.info('escritorio'), r.headers['location']
PFX_CPF2 = gerar_a1('08456890960', 'senha4', nome='CONTADOR NOVO')          # mesma pessoa (mesmo CPF): renova a vaga
r = c.post('/certificados', data={'empresa': '', 'senha': 'senha4', 'csrf': tk}, files={'arquivo': ('a1.pfx', PFX_CPF2, 'application/x-pkcs12')}); assert 'renovou' in __import__('urllib.parse', fromlist=['unquote']).unquote_plus(r.headers['location']).lower() and cofre.ids_escritorio() == ['escritorio'], r.headers['location']
PFX_CONT2 = gerar_a1('11144477735', 'senha5', nome='SEGUNDA CONTADORA')          # outra pessoa: vaga nova, a primeira continua guardada
r = c.post('/certificados', data={'empresa': '', 'senha': 'senha5', 'csrf': tk}, files={'arquivo': ('a2.pfx', PFX_CONT2, 'application/x-pkcs12')}); assert 'ok=' in r.headers['location'] and cofre.ids_escritorio() == ['escritorio', 'escritorio-2'], (r.headers['location'], cofre.ids_escritorio())
PFX_CONT3 = gerar_a1('52998224725', 'senha6', nome='TERCEIRO CONTADOR')
r = c.post('/certificados', data={'empresa': 'escritorio', 'senha': 'senha6', 'csrf': tk}, files={'arquivo': ('a3.pfx', PFX_CONT3, 'application/x-pkcs12')}); assert cofre.ids_escritorio() == ['escritorio', 'escritorio-2', 'escritorio-3']          # escolhendo "contador" à mão também entra numa vaga nova
pg = c.get('/certificados').text; assert 'Segunda Contadora' in pg.title() or 'SEGUNDA CONTADORA' in pg.upper() and 'Terceiro Contador' in pg.title()
r = c.post('/certificados/remover', data={'empresa': 'escritorio-2', 'csrf': tk}); assert cofre.ids_escritorio() == ['escritorio', 'escritorio-3']          # remover um não mexe nos outros
PFX_CONT4 = gerar_a1('11144477735', 'senha7', nome='SEGUNDA CONTADORA')
c.post('/certificados', data={'empresa': '', 'senha': 'senha7', 'csrf': tk}, files={'arquivo': ('a4.pfx', PFX_CONT4, 'application/x-pkcs12')}); assert cofre.ids_escritorio() == ['escritorio', 'escritorio-2', 'escritorio-3']          # a vaga livre é reaproveitada
r = c.post('/certificados', data={'empresa': '', 'senha': 'errada', 'csrf': tk}, files={'arquivo': ('a1.pfx', PFX_CPF, 'application/x-pkcs12')}); assert 'erro=' in r.headers['location']
assert 'Descobrir sozinho' in c.get('/certificados').text
assert 'Guardado' in c.get('/empresas').text
# situação da busca e documentos
con = sqlite3.connect(str(core.DB_PATH)); agora = datetime.datetime.now().isoformat(timespec='seconds')
con.execute("INSERT INTO documents(doc_id,cnpj,family,doc_type,direction,number,series,issued_at,value,status,access_key,xml,first_seen_at,last_seen_at) VALUES('d1',?,'nfe','NF-e','Saída','10','1','2026-10-10T10:00:00','150.00','Autorizado',?,?,?,?)", (CN, '4' * 44, b'<nfe>x</nfe>', agora, agora)); con.commit(); con.close()
r = c.get('/situacao'); assert r.status_code == 200 and 'EMPRESA TESTE LTDA' in r.text and 'Ainda não buscado' in r.text and 'até ' in r.text
r = c.get('/documentos'); assert 'NF-e' in r.text and '150.00' in r.text and '/documentos/d1/xml' in r.text
r = c.get('/documentos?empresa=' + CN + '&tipo=nfce'); assert '/documentos/d1/xml' not in r.text
r = c.get('/documentos?de=2026-10-01&ate=2026-10-31'); assert '/documentos/d1/xml' in r.text
r = c.get('/documentos?de=2026-11-01'); assert '/documentos/d1/xml' not in r.text and 'name="de" value="2026-11-01"' in r.text
r = c.get('/documentos?ate=2026-09-30'); assert '/documentos/d1/xml' not in r.text
r = c.get('/documentos?de=lixo&ate=2026-13-99'); assert r.status_code == 200 and '/documentos/d1/xml' in r.text          # data inválida é ignorada
r = c.get('/documentos/d1/xml'); assert r.status_code == 200 and r.content == b'<nfe>x</nfe>' and 'attachment' in r.headers['content-disposition']
assert c.get('/documentos/nao-existe/xml').status_code == 404
# texto inserido pelo usuário é escapado
c.post('/empresas', data={'cnpj': '45723174000110', 'nome': '<script>alert(1)</script>', 'csrf': tk}); assert '<script>alert(1)</script>' not in c.get('/empresas').text
# remover certificado
r = c.post('/certificados/remover', data={'empresa': CN, 'csrf': tk}); assert cofre.info(CN) is None and not list(Path(config.DADOS).rglob(CN + '.cof'))
print('Exato Web fase 1: OK')
