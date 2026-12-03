"""Exato Web: auditoria completa SAT > Domínio > XML (as três fontes juntas, nota a nota)."""
import os, sys, sqlite3, tempfile, datetime, time
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_acp_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_EXIGIR_2FA'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'k'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes')); sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from fastapi.testclient import TestClient
from ajuda_web import pdf_dominio
from web import config, cofre as cm, auditoria_completa as acp
from web.app import criar_app
app = criar_app(importador=cm.ImportadorFalso()); core = app.state.core; core.init_database()
sys.path.insert(0, str(config.pasta_nucleo())); import exato_xlsx
CN = '54865676000177'; core.db_register_company(CN, 'EMPRESA TESTE LTDA'); agora = datetime.datetime.now().isoformat(timespec='seconds')
def chave(n): return f'42261154865676000177550010{n:09d}1000000{n % 10}'[:44]
def xml(n, valor): return (f'<?xml version="1.0"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe{chave(n)}"><ide><mod>55</mod><serie>1</serie><nNF>{n}</nNF><tpNF>1</tpNF><dhEmi>2026-11-05T10:00:00-03:00</dhEmi></ide><emit><CNPJ>{CN}</CNPJ><xNome>X</xNome></emit>'
                          f'<total><ICMSTot><vNF>{valor}</vNF></ICMSTot></total></infNFe></NFe></nfeProc>').encode()
con = sqlite3.connect(str(core.DB_PATH))
for n, v, st in [(301, 100.00, 'Autorizado'), (302, 50.00, 'Autorizado'), (303, 75.50, 'Autorizado'), (306, 20.00, 'Autorizado'), (307, 33.30, 'Cancelado'), (308, 44.00, 'Autorizado')]:
    con.execute("INSERT INTO documents(doc_id,cnpj,family,doc_type,direction,number,series,issued_at,value,status,access_key,xml,first_seen_at,last_seen_at) VALUES(?,?,'nfe','NF-e','Saída',?,'1','2026-11-05T10:00:00',?,?,?,?,?,?)", (f'd{n}', CN, str(n), f'{v:.2f}', st, chave(n), xml(n, f'{v:.2f}'), agora, agora))
con.commit(); con.close()
serial = (datetime.date(2026, 11, 5) - datetime.date(1899, 12, 30)).days
tmp = Path(tempfile.mkdtemp()); xl = tmp / 'sat.xlsx'
cols = [{'title': t, 'width': 16, 'type': 'text'} for t in ('NumeroDocumento', 'DataEmissao', 'ValorTotalNota', 'ChaveAcesso', 'SerieDocumento', 'Situacao', 'TipoDocumento', 'TipoDeOperacaoEntradaOuSaida')]
exato_xlsx.write_xlsx(str(xl), [{'name': 'SAT', 'columns': cols, 'rows': [[str(n), str(serial), v, chave(n), '1', 'Autorizada', 'NF-e', 'Saída'] for n, v in [(301, '100.00'), (302, '50.00'), (303, '75.50'), (304, '12.00'), (305, '9.00')]]}])
pdf = tmp / 'dominio.pdf'; PER = ('01/11/2026', '30/11/2026')
pdf_dominio(pdf, 'saida', '54.865.676/0001-77', PER, [(1, '05/11/2026', 301, 1, 'A', 100.00), (2, '05/11/2026', 302, 1, 'B', 55.00), (3, '05/11/2026', 304, 1, 'C', 12.00), (4, '05/11/2026', 306, 1, 'D', 20.00), (5, '05/11/2026', 307, 1, 'E', 33.30)])
res = acp.auditar(CN, [xl], [pdf], ['nfe'], '2026-11-01', '2026-11-30', 'maria@x.com')
sit = {l['numero']: l['situacao'] for l in res['linhas']}
assert sit == {'301': 'Tudo certo', '302': 'Valor diferente', '303': 'Não lançada na Domínio', '304': 'Lançada sem XML', '305': 'Só no SAT', '306': 'Lançada, mas não está no SAT', '307': 'Lançada, mas cancelada', '308': 'Só o XML'}, sit
l = {x['numero']: x for x in res['linhas']}
assert (l['301']['sat'], l['301']['dom'], l['301']['xml']) == (True, True, True) and (l['304']['sat'], l['304']['dom'], l['304']['xml']) == (True, True, False) and (l['305']['sat'], l['305']['dom'], l['305']['xml']) == (True, False, False)
assert (l['306']['sat'], l['306']['dom'], l['306']['xml']) == (False, True, True) and (l['308']['sat'], l['308']['dom'], l['308']['xml']) == (False, False, True) and 'SAT 50.00' in l['302']['observacao'] and 'Domínio 55.00' in l['302']['observacao']
assert res['movimento'] == 'saida' and res['status'] == 'divergencia' and res['contagem']['Tudo certo'] == 1 and acp.chaves(res, 'Não lançada na Domínio') == [chave(303)] and acp.caminho_pdf(res['id'])
assert res['sat_id'] and res['dominio_id']          # as duas auditorias de base também ficam guardadas
# nota de OUTRO tipo no PDF da Domínio (ex.: NF-e num relatório de NFC-e) não entra na auditoria completa
assert acp.unir([], [{'situacao': 'Outro tipo de nota', 'mov': 'Saída', 'numero': '900', 'serie': '1', 'data_dominio': '2026-11-05', 'valor_dominio': '10.00', 'cliente': 'X', 'chave': '', 'valor_xml': '', 'data_xml': ''}]) == []
# período diferente / empresa diferente
try: acp.auditar(CN, [xl], [pdf], ['nfe'], '2026-10-01', '2026-10-31'); assert False
except acp.AuditoriaCompletaErro as e: assert 'período' in str(e) and 'diferente' in str(e), e
pdf_o = tmp / 'outra.pdf'; pdf_dominio(pdf_o, 'saida', '11.222.333/0001-81', PER, [(1, '05/11/2026', 301, 1, 'A', 100.0)])
try: acp.auditar(CN, [xl], [pdf_o], ['nfe'], '2026-11-01', '2026-11-30'); assert False
except acp.AuditoriaCompletaErro as e: assert 'outra empresa' in str(e), e
# ---- pela tela
core.db_auth_register_user('Maria Teste', 'maria@exemplo.com.br', 'SenhaForte#2026'); config.EXIGIR_2FA = False
c = TestClient(app, base_url='http://testserver', follow_redirects=False); c.get('/login'); tk = c.cookies.get('exato_csrf')
assert c.get('/auditoria-completa/' + res['id']).status_code == 303
c.post('/login', data={'email': 'maria@exemplo.com.br', 'senha': 'SenhaForte#2026', 'csrf': tk}); tk = c.cookies.get('exato_csrf') or tk
pg = c.get('/auditoria').text; assert 'Auditoria completa: SAT' in pg and 'name="excels"' in pg and 'name="pdfs"' in pg and 'Auditorias completas feitas' in pg
r = c.post('/auditoria-completa', data={'empresa': CN, 'de': '2026-11-01', 'ate': '2026-11-30', 'tipo_nfe': '1', 'csrf': 'falso'}, files=[('excels', ('s.xlsx', xl.read_bytes())), ('pdfs', ('d.pdf', pdf.read_bytes()))]); assert 'erro=' in r.headers['location']
r = c.post('/auditoria-completa', data={'empresa': CN, 'de': '2026-11-01', 'ate': '2026-11-30', 'tipo_nfe': '1', 'csrf': tk}, files=[('excels', ('s.xlsx', xl.read_bytes())), ('pdfs', ('d.txt', b'x'))]); assert 'erro=' in r.headers['location']
r = c.post('/auditoria-completa', data={'empresa': CN, 'de': '2026-11-01', 'ate': '2026-11-30', 'tipo_nfe': '1', 'csrf': tk}, files=[('excels', ('s.xlsx', xl.read_bytes())), ('pdfs', ('d.pdf', pdf.read_bytes()))])
assert r.status_code == 303 and r.headers['location'].startswith('/tarefa/'), r.headers['location']
tid = r.headers['location'].rsplit('/', 1)[1]
for _ in range(600):
    est = c.get(f'/tarefa/{tid}/estado').json()
    if est['pronto'] or est['erro']: break
    time.sleep(0.1)
assert est['pronto'] and est['destino'].startswith('/auditoria-completa/2'), est
pg = c.get(est['destino']).text; assert 'Auditoria completa' in pg and 'Lançada sem XML' in pg and 'Não lançada na Domínio' in pg and 'Gerar ZIP só das 1 notas que faltam lançar' in pg and 'Buscar só os XML que faltam' in pg and '/documentos/d303/pdf' in pg
assert 'pill g">Tudo certo</span>' not in pg and 'pill g">Tudo certo</span>' in c.get(est['destino'] + '?situacao=Tudo+certo').text
assert c.get(est['destino'] + '/pdf').content[:4] == b'%PDF' and c.get('/auditoria-completa/20260101_000000_11222333000181').status_code == 404
r_ = c.post(est['destino'] + '/zip-nao-lancadas', data={'csrf': tk}); assert r_.headers['location'].startswith('/exportar?ok=')
print('Exato Web (auditoria completa): OK')
