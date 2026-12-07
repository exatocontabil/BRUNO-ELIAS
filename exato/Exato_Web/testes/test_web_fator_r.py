"""Exato Web: Fator R nas NFS-e prestadas (código do serviço, lista ajustável, relatório em PDF, tela)."""
import os, sys, tempfile, time
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_fr_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_EXIGIR_2FA'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'x'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes'))
from fastapi.testclient import TestClient
from web import config, cofre as cm, relatorios as rel, fator_r as fr
from web.app import criar_app

# ---- leitura do código e decisão
assert fr.formatar('1.05') == '01.05' and fr.formatar('010501') == '01.05.01' and fr.formatar('17.01.01') == '17.01.01' and fr.formatar('abc') == '' and fr.formatar('') == ''
assert fr._codigos('17.20, 4.07;  17.20 xx') == ['17.20', '04.07']
def xml(cod='010101', desc='Desenvolvimento', abrasf=False, regime='3'):
    if abrasf: return f'<CompNfse><Nfse><InfNfse><Servico><ItemListaServico>{cod}</ItemListaServico><Discriminacao>{desc}</Discriminacao></Servico></InfNfse></Nfse></CompNfse>'.encode()
    return f'<NFSe xmlns="http://www.sped.fazenda.gov.br/nfse"><infNFSe><DPS><infDPS><prest><opSimpNac>{regime}</opSimpNac></prest><serv><cServ><cTribNac>{cod}</cTribNac><xDescServ>{desc}</xDescServ></cServ></serv></infDPS></DPS></infNFSe></NFSe>'.encode()
assert fr.codigo_do_xml(xml('010101')) == ('01.01.01', 'Desenvolvimento') and fr.codigo_do_xml(xml('1.05', abrasf=True))[0] == '01.05' and fr.codigo_do_xml(b'<x/>') == ('', '') and fr.codigo_do_xml(b'nao e xml') == ('', '')
reg = fr.carregar(); assert reg == {'desligados': [], 'incluir': [], 'retirar': []}
assert fr.situacao('01.01.01', reg)[0] == 'Sim' and fr.situacao('01.07.01', reg)[0] == 'Não' and fr.situacao('', reg)[0] == '—'          # 01.07 (suporte) fica fora
assert fr.situacao('17.14.01', reg)[0] == 'Não' and fr.situacao('07.02.01', reg)[0] == 'Não' and fr.situacao('07.01.01', reg)[0] == 'Sim'          # advocacia e obra de construção fora; engenharia dentro
# ajustes do contador
fr.salvar(['ti'], '17.14', '17.01.01'); reg = fr.carregar(); assert reg['desligados'] == ['ti'] and reg['incluir'] == ['17.14'] and reg['retirar'] == ['17.01.01']
assert fr.situacao('01.01.01', reg)[0] == 'Não' and fr.situacao('17.14.01', reg)[0] == 'Sim' and fr.situacao('17.01.01', reg)[0] == 'Não' and fr.situacao('17.01.02', reg)[0] == 'Sim'
fr.salvar([], '', '')          # volta ao padrão

# ---- linha do relatório e somas (canceladas à parte)
l = fr.acrescentar({'tipo': 'Prestado', 'valor': '100.00', 'situacao': 'Autorizada'}, xml('010101')); assert l['fator_r'] == 'Sim' and l['servico_cod'] == '01.01.01' and 'Programas' in l['fator_grupo']
t = fr.acrescentar({'tipo': 'Tomado'}, xml('010101')); assert t['fator_r'] == '' and t['servico_cod'] == ''          # tomadas não têm Fator R
linhas = [fr.acrescentar({'tipo': 'Prestado', 'valor': v, 'situacao': s}, x) for v, s, x in (('100.00', 'Autorizada', xml('010101')), ('50.00', 'Autorizada', xml('010701')), ('30.00', 'Autorizada', b'<x/>'), ('999.00', 'Cancelada', xml('010101')))]
rs = fr.resumo(linhas + [t]); assert rs['sim'] == (1, 100) and rs['nao'] == (1, 50) and rs['sem'] == (1, 30) and rs['canc'] == (1, 999), rs
assert len(rs['codigos']) == 3 and rs['codigos'][0]['valor'] == 100

# ---- relatório de ponta a ponta
app = criar_app(importador=cm.ImportadorFalso()); core = app.state.core
CN = '11222333000181'; core.db_register_company(CN, 'EMPRESA DE SERVICOS LTDA')
sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from test_v190_nfse_core import nfse_xml, evento_xml, chave
pasta = Path(tempfile.mkdtemp()); n = 0
for i, cod in ((1, '010101'), (2, '170101'), (3, '171401'), (4, '010701')):
    b = nfse_xml(i, prest=CN, valor='100.00', dh=f'2026-09-0{i}T10:00:00-03:00').replace(b'<valores><vServPrest>', f'<serv><cServ><cTribNac>{cod}</cTribNac><xDescServ>Servico {cod}</xDescServ></cServ></serv><valores><vServPrest>'.encode(), 1)
    (pasta / f'n{i}.xml').write_bytes(b)
(pasta / 't9.xml').write_bytes(nfse_xml(9, prest='12345678000195', toma=CN, valor='50.00', dh='2026-09-10T10:00:00-03:00'))
dados = core.nfse_mod.read_nfse_files([str(x) for x in sorted(pasta.glob('*.xml'))], CN); core.db_upsert_nfse_items(CN, dados['items'])
j = rel.pedir_nfse(CN, '', '', 'maria', em_segundo_plano=False); j = rel.ler(j['id']); assert j['estado'] == 'pronto' and j['total'] == 5, j
pdf = rel.caminho_pdf(j['id']); assert pdf and pdf.read_bytes()[:5] == b'%PDF-'
try:
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(pdf)); texto = ' '.join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    baixo = texto.lower()
    for esperado in ('fator r', 'entram no fator r', '01.01.01', '17.01.01', '17.14.01', '01.07.01', 'fora da lista do fator r', 'não é um enquadramento'.replace('não é um enquadramento', 'decisão do enquadramento é do contador')): assert esperado in baixo, (esperado, texto[-1500:])
except ImportError: pass


# ---- relatório de DOCUMENTOS FISCAIS (o da tela Documentos): NFS-e prestadas também mostram o Fator R
jd = rel.pedir(CN, 'nfse', '', '', '', 'maria', em_segundo_plano=False); jd = rel.ler(jd['id']); assert jd['estado'] == 'pronto', jd
pdfd = rel.caminho_pdf(jd['id']); assert pdfd and pdfd.read_bytes()[:5] == b'%PDF-'
try:
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(pdfd)); baixo = ' '.join(doc[i].get_textpage().get_text_range() for i in range(len(doc))).lower()
    for esperado in ('fator r', 'serviços prestados por código', '01.01.01', '17.14.01', 'entram na lista'): assert esperado in baixo, (esperado, baixo[:1500])
except ImportError: pass

# ---- tela
core.db_auth_register_user('Maria Teste', 'maria@exemplo.com.br', 'SenhaForte#2026'); config.EXIGIR_2FA = False
cl = TestClient(app, base_url='http://testserver', follow_redirects=False); cl.get('/login'); tk = cl.cookies.get('exato_csrf')
assert cl.get('/fator-r').status_code == 303
cl.post('/login', data={'email': 'maria@exemplo.com.br', 'senha': 'SenhaForte#2026', 'csrf': tk})
pg = cl.get('/fator-r').text; assert 'Programas de computador' in pg and 'Confira antes de usar' in pg and pg.count('checked') == len(fr.GRUPOS)
assert cl.post('/fator-r', data={'csrf': 'falso'}).headers['location'].startswith('/fator-r?erro=')
r = cl.post('/fator-r', data={'csrf': tk, 'grupo': ['engenharia'], 'incluir': '17.14', 'retirar': ''}); assert 'ok=' in r.headers['location']
reg = fr.carregar(); assert 'ti' in reg['desligados'] and 'engenharia' not in reg['desligados'] and reg['incluir'] == ['17.14'], reg
pg = cl.get('/fator-r').text; assert pg.count('checked') == 1 and '17.14' in pg
assert 'ver e ajustar a lista' in cl.get(f'/nfse?empresa={CN}').text
print('Exato Web Fator R: OK')
