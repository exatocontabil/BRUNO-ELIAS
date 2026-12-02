"""Exato Web: auditoria com a Domínio. O PDF "Acompanhamento de saídas/entradas" (notas lançadas) é lido e comparado com os XMLs do Exato.
O PDF de teste é FICTÍCIO (gerado aqui, no mesmo desenho do relatório real; nomes inventados)."""
import os, sys, sqlite3, tempfile, datetime, time, zipfile
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_dom_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_EXIGIR_2FA'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'k'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes')); sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from decimal import Decimal
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas
from fastapi.testclient import TestClient
from web import config, cofre as cm, dominio_pdf as dp, auditoria_dominio as add
from web.app import criar_app


def pdf_dominio(caminho, tipo, cnpj_fmt, periodo, notas, total_errado=False, titulo='ACOMPANHAMENTO DE SAÍDAS'):
    """notas: [(codigo, data, numero, serie, cliente, valor, extra_linha?)] -> PDF no desenho do relatório da Domínio."""
    c = canvas.Canvas(str(caminho), pagesize=landscape(A4)); W, H = landscape(A4)
    def cab():
        c.setFont('Helvetica-Bold', 9); c.drawString(20, H - 30, 'EMPRESA TESTE LTDA'); c.setFont('Helvetica', 8)
        c.drawString(20, H - 42, f'CNPJ:  {cnpj_fmt}'); c.drawString(20, H - 54, 'Insc Est.:  123'); c.drawString(20, H - 66, f'Período:  {periodo[0]} até {periodo[1]}')
        c.setFont('Helvetica-Bold', 10); c.drawString(300, H - 90, titulo); c.setFont('Helvetica', 7)
        c.drawString(20, H - 110, 'Código  Data  Nota Série  Espécie Código Cliente  CFOP AC. UF Valor Contábil Tipo Base Cálculo Alíq. Valor Isentas Outras')
    cab(); y = H - 125; total = Decimal('0')
    for (cod, data, num, serie, cli, valor, *resto) in notas:
        if y < 40: c.showPage(); cab(); y = H - 125
        c.setFont('Helvetica', 7)
        c.drawString(20, y, f'{cod}'); c.drawString(60, y, data); c.drawString(120, y, str(num)); c.drawString(160, y, str(serie)); c.drawString(190, y, '36'); c.drawString(220, y, '33372'); c.drawString(260, y, cli)
        c.drawString(430, y, '6-108'); c.drawString(470, y, '151'); c.drawString(495, y, 'SP'); v = f'{valor:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
        c.drawRightString(560, y, v); c.drawString(570, y, 'ICMS'); c.drawRightString(640, y, v); c.drawRightString(670, y, '12,00'); c.drawRightString(710, y, '1,00'); c.drawRightString(760, y, '0,00'); c.drawRightString(810, y, '0,00')
        total += Decimal(str(valor)); y -= 10
    y -= 15; c.setFont('Helvetica-Bold', 7); c.drawString(20, y, 'Total Geral'); y -= 12
    t = total + (Decimal('5.00') if total_errado else 0); vt = f'{t:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    c.setFont('Helvetica', 7); c.drawRightString(560, y, vt); c.drawString(570, y, 'ICMS'); c.drawRightString(640, y, vt); c.drawRightString(710, y, '1,00'); c.drawRightString(760, y, '0,00'); c.drawRightString(810, y, '0,00')
    c.showPage(); c.save()


# ---- leitura do texto do relatório (linhas reais, nomes inventados)
amostra = ['Período: CNPJ: 54.865.676/0001-77 01/11/2026 até 30/11/2026 ACOMPANHAMENTO DE SAÍDAS',
           '37175 01/11/2026 62782 1 36 33372 Maria Exemplo (mariaexemplo) 6-108 151 SP 37,71 ICMS 37,71 12,00 4,53 0,00 0,00',
           '1 37134 01/11/2026 62783 1 36 33338 Joao Teste Silva 6-108 151 BA 10,90 ICMS 10,90 7,00 0,76 0,00 0,00',
           '37149 01/11/2026 62833 1 36 21310 ALINE EXEMPLO 6-108 151 SP 44,36 ICMS 20,33 4,00 0,81 0,00 0,00', 'ICMS 24,03 12,00 2,88 0,00 0,00',
           '39918 24/11/2026 66113 1 36 35603 Ivo Teste (ivoteste20221222174950) 5-12 151 SC 38,90 ICMS 38,90 17,00 6,61 0,00 0,00',
           '38181 09/11/2026 63803 1 36 34182 Breno Teste (brte20240404194619)-108 151 RS 359,00 ICMS 359,00 4,00 14,36 0,00 0,00',
           'Total Geral 440,87 ICMS 431,00 0,00 0,00']
rel = dp.ler_texto(['\r\n'.join(amostra)])
assert rel['tipo'] == 'saida' and rel['cnpj'] == '54865676000177' and rel['periodo'] == ('2026-11-01', '2026-11-30') and len(rel['notas']) == 5, rel['notas']
n = {x['numero']: x for x in rel['notas']}
assert n['62783']['valor'] == Decimal('10.90') and n['62833']['icms_base'] == Decimal('44.36') and n['62833']['linhas'] == 2 and n['62833']['valor'] == Decimal('44.36')          # continuação não soma o valor contábil
assert n['66113']['cfop'] and n['63803']['cliente'] == 'Breno Teste (brte20240404194619)' and n['62782']['cliente'] == 'Maria Exemplo (mariaexemplo)'          # nome comprido cobrindo o CFOP
assert dp.total_do_relatorio(['\r\n'.join(amostra)]) == Decimal('440.87')
for ruim, msg in ((['só uma página sem nada'], 'escaneado'), (['ACOMPANHAMENTO DE OUTRA COISA ' + 'x' * 80], 'Não reconheci')):
    try: dp.ler_texto(ruim); assert False
    except dp.PdfErro as e: assert msg in str(e), e

# ---- comparação com os XMLs do Exato
app = criar_app(importador=cm.ImportadorFalso()); core = app.state.core; core.init_database()
CN = '54865676000177'; core.db_register_company(CN, 'EMPRESA TESTE LTDA'); agora = datetime.datetime.now().isoformat(timespec='seconds')
def nfe(n, valor, tp=1, emit=CN, dia='2026-11-05', serie=1):
    k = f'42261154865676000177550{serie:02d}{n:09d}1000000{n % 10}'[:44].ljust(44, '0')
    return (f'<?xml version="1.0"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe{k}"><ide><mod>55</mod><serie>{serie}</serie><nNF>{n}</nNF><tpNF>{tp}</tpNF><dhEmi>{dia}T10:00:00-03:00</dhEmi></ide><emit><CNPJ>{emit}</CNPJ><xNome>X</xNome></emit>'
            f'<total><ICMSTot><vNF>{valor}</vNF></ICMSTot></total></infNFe></NFe></nfeProc>').encode(), k
con = sqlite3.connect(str(core.DB_PATH))
def doc(did, n, valor, mov='Saída', status='Autorizado', dia='2026-11-05', tp=1, serie=1):
    xml, k = nfe(n, valor, tp, dia=dia, serie=serie)
    con.execute("INSERT INTO documents(doc_id,cnpj,family,doc_type,direction,number,series,issued_at,value,status,access_key,xml,first_seen_at,last_seen_at) VALUES(?,?,'nfe','NF-e',?,?,?,?,?,?,?,?,?,?)", (did, CN, mov, str(n), str(serie), dia + 'T10:00:00', f'{valor:.2f}', status, k, xml, agora, agora)); return k
chaves = {n: doc(f'd{n}', n, v, **kw) for n, v, kw in [(101, 100.00, {}), (102, 50.00, {}), (103, 75.50, {}), (104, 20.00, {'dia': '2026-11-09'}), (105, 33.30, {'status': 'Cancelado'}), (107, 88.00, {}),
                                                         (108, 12.00, {'dia': '2026-10-30'}), (109, 61.00, {'mov': 'Saída', 'tp': 0}), (201, 40.00, {'mov': 'Entrada'})]}
con.commit(); con.close()
tmp = Path(tempfile.mkdtemp()); f1 = tmp / 'saidas.pdf'
PER = ('01/11/2026', '30/11/2026')
pdf_dominio(f1, 'saida', '54.865.676/0001-77', PER, [(1, '05/11/2026', 101, 1, 'Cliente A', 100.00), (2, '05/11/2026', 102, 1, 'Cliente B', 55.00), (3, '05/11/2026', 103, 1, 'Cliente C', 75.50),
                                                      (4, '10/11/2026', 104, 1, 'Cliente D', 20.00), (5, '05/11/2026', 105, 1, 'Cliente E', 33.30), (6, '06/11/2026', 106, 1, 'Cliente F', 70.00), (7, '30/10/2026', 108, 1, 'Cliente G', 12.00)])
res = add.auditar(CN, [f1], ['nfe'], 'maria@x.com')
sit = {(l['numero'], l['mov']): l['situacao'] for l in res['linhas']}
assert sit[('101', 'Saída')] == 'Conferida' and sit[('102', 'Saída')] == 'Valor diferente' and sit[('103', 'Saída')] == 'Conferida' and sit[('104', 'Saída')] == 'Data diferente'
assert sit[('105', 'Saída')] == 'Lançada, mas cancelada' and sit[('106', 'Saída')] == 'Lançada sem XML' and sit[('107', 'Saída')] == 'XML não lançado'
assert sit[('108', 'Saída')] == 'Data diferente' and any('fora do período' in l['observacao'] for l in res['linhas'] if l['numero'] == '108')          # lançada em novembro, XML de 30/10
assert ('109', 'Saída') not in sit and ('201', 'Entrada') not in sit and ('109', 'Entrada') not in sit          # nota própria de ENTRADA (tpNF=0) e nota de entrada não entram na auditoria de saídas... (109 é entrada: não lançada aqui)
assert res['contagem']['Conferida'] == 2 and res['contagem']['XML não lançado'] == 1 and res['contagem']['Lançada sem XML'] == 1 and res['status'] == 'divergencia' and not res['avisos']
assert add.chaves_nao_lancadas(res) == [chaves[107]] and add.caminho_pdf(res['id']) and add.caminho_pdf(res['id']).read_bytes()[:4] == b'%PDF'
# empresa errada / total que não bate / tipo repetido
f_err = tmp / 'outra.pdf'; pdf_dominio(f_err, 'saida', '11.222.333/0001-81', PER, [(1, '05/11/2026', 101, 1, 'X', 10.0)])
try: add.auditar(CN, [f_err], ['nfe']); assert False
except add.AuditoriaDominioErro as e: assert 'é da empresa de CNPJ' in str(e), e
f_tot = tmp / 'total.pdf'; pdf_dominio(f_tot, 'saida', '54.865.676/0001-77', PER, [(1, '05/11/2026', 101, 1, 'X', 100.0)], total_errado=True)
assert any('diferente do total impresso' in a for a in add.auditar(CN, [f_tot], ['nfe'])['avisos'])
try: add.auditar(CN, [f1, f1], ['nfe']); assert False
except add.AuditoriaDominioErro as e: assert 'mesmo tipo' in str(e), e
try: add.auditar(CN, [], ['nfe']); assert False
except add.AuditoriaDominioErro: pass
# entradas: o mesmo leitor, comparando com as notas de ENTRADA (e a nota própria com tpNF=0 conta como entrada)
f2 = tmp / 'entradas.pdf'; pdf_dominio(f2, 'entrada', '54.865.676/0001-77', PER, [(1, '05/11/2026', 201, 1, 'Fornecedor A', 40.00)], titulo='ACOMPANHAMENTO DE ENTRADAS')
re2 = add.auditar(CN, [f2], ['nfe']); s2 = {(l['numero'], l['mov']): l['situacao'] for l in re2['linhas']}
assert s2[('201', 'Entrada')] == 'Conferida' and s2[('109', 'Entrada')] == 'XML não lançado', s2          # 109: emitida pela empresa, mas de entrada: aparece nas ENTRADAS, não lançada
re3 = add.auditar(CN, [f1, f2], ['nfe']); assert {r['tipo'] for r in re3['relatorios']} == {'saida', 'entrada'} and len(re3['relatorios']) == 2
# ---- pela tela
core.db_auth_register_user('Maria Teste', 'maria@exemplo.com.br', 'SenhaForte#2026'); config.EXIGIR_2FA = False
c = TestClient(app, base_url='http://testserver', follow_redirects=False); c.get('/login'); tk = c.cookies.get('exato_csrf')
assert c.get('/auditoria-dominio/' + res['id']).status_code == 303          # só logado
c.post('/login', data={'email': 'maria@exemplo.com.br', 'senha': 'SenhaForte#2026', 'csrf': tk}); tk = c.cookies.get('exato_csrf') or tk
pg = c.get('/auditoria').text; assert 'Auditoria com a Domínio' in pg and 'name="arquivos"' in pg and 'accept=".pdf"' in pg and 'Comparações com a Domínio' in pg
r = c.post('/auditoria-dominio', data={'empresa': CN, 'tipo_nfe': '1', 'csrf': 'falso'}, files={'arquivos': ('s.pdf', f1.read_bytes())}); assert 'erro=' in r.headers['location']
r = c.post('/auditoria-dominio', data={'empresa': CN, 'tipo_nfe': '1', 'csrf': tk}, files={'arquivos': ('s.txt', b'x')}); assert 'erro=' in r.headers['location']
r = c.post('/auditoria-dominio', data={'empresa': CN, 'tipo_nfe': '1', 'csrf': tk}, files={'arquivos': ('s.pdf', f1.read_bytes())})
assert r.status_code == 303 and r.headers['location'].startswith('/tarefa/'), r.headers['location']
tid = r.headers['location'].rsplit('/', 1)[1]
for _ in range(300):
    est = c.get(f'/tarefa/{tid}/estado').json()
    if est['pronto'] or est['erro']: break
    time.sleep(0.1)
assert est['pronto'] and est['destino'].startswith('/auditoria-dominio/2'), est
aid = est['destino'].rsplit('/', 1)[1]
pg = c.get(est['destino']).text; assert 'Comparação com a Domínio' in pg and 'XML não lançado' in pg and 'Lançada sem XML' in pg and 'Gerar ZIP só dos 1 XML não lançados' in pg and f'/documentos/d107/pdf' in pg
assert 'Conferida</span>' not in pg and 'Conferida</span>' in c.get(est['destino'] + '?situacao=Conferida').text
assert c.get(est['destino'] + '/pdf').content[:4] == b'%PDF' and c.get('/auditoria-dominio/20260101_000000_11222333000181').status_code == 404
assert 'Abrir' in c.get('/auditoria').text and aid in c.get('/auditoria').text
r_ = c.post(est['destino'] + '/zip-nao-lancados', data={'csrf': tk, 'formato': 'dominio'}); assert r_.headers['location'].startswith('/exportar?ok=')
from web import exportar as exp
fim = time.time() + 20
while time.time() < fim:
    jz = [j for j in exp.recentes(5) if j['filtros'].get('chaves')]
    if jz and jz[0]['estado'] != 'gerando': break
    time.sleep(0.1)
assert jz[0]['estado'] == 'pronto' and jz[0]['notas'] == 1 and jz[0]['filtros']['chaves'] == [chaves[107]]          # o ZIP leva só o XML que não foi lançado
print('Exato Web (auditoria com a Domínio): OK')
