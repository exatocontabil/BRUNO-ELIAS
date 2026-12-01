"""Exato Web: Conferência do crédito do Simples nas compras (divergente, para conferir, correto, sem crédito, sem dado, regime normal)."""
import os, sys, sqlite3, tempfile, datetime, time
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_cs_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_EXIGIR_2FA'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'chave-de-teste'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes')); sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from fastapi.testclient import TestClient
from web import config, cofre as cm, credito_simples as cs
from web.app import criar_app
sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'programa'))


def nfe(crt='1', csosn='', cred='', aliq='', cpl='', numero='1', nome='FORNECEDOR SIMPLES LTDA', cnpj='99888777000166', data='2026-10-10'):
    icms = f'<ICMSSN{csosn}><orig>0</orig><CSOSN>{csosn}</CSOSN>' + (f'<pCredSN>{aliq}</pCredSN><vCredICMSSN>{cred}</vCredICMSSN>' if cred else '') + f'</ICMSSN{csosn}>' if csosn else ''
    return (f'<?xml version="1.0"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe><ide><nNF>{numero}</nNF><dhEmi>{data}T10:00:00-03:00</dhEmi></ide>'
            f'<emit><CNPJ>{cnpj}</CNPJ><xNome>{nome}</xNome><enderEmit><xNome>RUA X</xNome></enderEmit><CRT>{crt}</CRT></emit><det nItem="1"><imposto><ICMS>{icms}</ICMS></imposto></det>'
            f'<total><ICMSTot><vNF>100.00</vNF></ICMSTot></total><infAdic><infCpl>{cpl}</infCpl></infAdic></infNFe></NFe></nfeProc>').encode()

FRASE = 'PERMITE O APROVEITAMENTO DO CREDITO DE ICMS NO VALOR DE R$ 7,00; CORRESPONDENTE A ALIQUOTA DE 7,00%, NOS TERMOS DO ART. 23 DA LC 123/2006'
# --- classificação
a = cs.analisar(nfe(csosn='102', cpl=FRASE)); assert a['grupo'] == 'divergente' and str(a['valor']) == '7.00' and str(a['aliquota']) == '7.00' and a['csosn'] == '102', a        # o caso da malha fiscal
assert cs.analisar(nfe(csosn='101', cred='7.00', aliq='7.00', cpl=FRASE))['grupo'] == 'correto'
assert cs.analisar(nfe(csosn='101', cpl=FRASE))['grupo'] == 'incompleto'                        # permite, mas sem valor e alíquota
assert cs.analisar(nfe(csosn='201', cred='5.00'))['grupo'] == 'incompleto'                      # sem alíquota
assert cs.analisar(nfe(csosn='102', cpl='Documento emitido por ME ou EPP optante pelo Simples Nacional'))['grupo'] == 'sem_credito'
assert cs.analisar(nfe(csosn='102', cpl='NAO PERMITE O APROVEITAMENTO DE CREDITO DE ICMS'))['grupo'] == 'sem_credito'          # "não permite" não é pedido de crédito
assert cs.analisar(nfe(csosn='102', cred='3.00', aliq='3.00'))['grupo'] == 'divergente'         # crédito lançado com código que não permite
assert cs.analisar(nfe(csosn='900', cred='4.00', aliq='4.00'))['grupo'] == 'correto'
assert cs.analisar(nfe(csosn='', cpl=FRASE))['grupo'] == 'divergente'                           # sem código nenhum, mas com a frase
assert cs.analisar(nfe(csosn='', cpl=''))['grupo'] == 'sem_dado'                                # sem dado nunca vira "sem crédito"
assert cs.analisar(nfe(crt='3', csosn='', cpl=FRASE))['grupo'] is None                          # regime normal: fora desta regra
assert cs.analisar(nfe(crt='4', csosn='102', cpl=FRASE))['grupo'] == 'divergente'               # MEI
assert cs.analisar(b'isto nao e xml')['grupo'] == 'sem_dado' and cs.analisar(None)['grupo'] == 'sem_dado'
assert cs.analisar(nfe(csosn='102', cpl=FRASE, nome='A &amp; B'))['fornecedor'] == 'A & B'
# --- tela de ponta a ponta
app = criar_app(importador=cm.ImportadorFalso()); core = app.state.core; config.EXIGIR_2FA = False
core.db_auth_register_user('Admin', 'admin@exemplo.com.br', 'SenhaForte#2026')
c = TestClient(app, base_url='http://testserver', follow_redirects=False)
assert c.get('/credito-simples').status_code == 303 and c.get('/credito-simples').headers['location'] == '/login'          # só logado
c.get('/login'); tk = c.cookies.get('exato_csrf'); c.post('/login', data={'email': 'admin@exemplo.com.br', 'senha': 'SenhaForte#2026', 'csrf': tk}); tk = c.cookies.get('exato_csrf') or tk
CN = '11222333000181'; agora = datetime.datetime.now().isoformat(timespec='seconds'); core.init_database()
con = sqlite3.connect(str(core.DB_PATH)); con.execute("INSERT OR IGNORE INTO companies(cnpj,name) VALUES(?,?)", (CN, 'EMPRESA LUCRO REAL LTDA')) if False else None
casos = [('d1', nfe(csosn='102', cpl=FRASE, numero='10'), 'Entrada', 'Autorizado', '2026-10-10'), ('d2', nfe(csosn='101', cred='7.00', aliq='7.00', numero='11'), 'Entrada', 'Autorizado', '2026-10-11'),
         ('d3', nfe(csosn='101', numero='12'), 'Entrada', 'Autorizado', '2026-10-12'), ('d4', nfe(csosn='102', numero='13'), 'Entrada', 'Autorizado', '2026-10-13'),
         ('d5', nfe(csosn='102', cpl=FRASE, numero='14'), 'Entrada', 'Cancelado', '2026-10-14'), ('d6', nfe(csosn='102', cpl=FRASE, numero='15'), 'Saída', 'Autorizado', '2026-10-15'),
         ('d7', nfe(crt='3', numero='16'), 'Entrada', 'Autorizado', '2026-10-16'), ('d8', nfe(csosn='102', cpl=FRASE, numero='17'), 'Entrada', 'Autorizado', '2026-09-30')]
for did, xml, mov, st, dia in casos:
    con.execute("INSERT INTO documents(doc_id,cnpj,family,doc_type,direction,number,series,issued_at,value,status,access_key,xml,first_seen_at,last_seen_at) VALUES(?,?,'nfe','NF-e',?,?,'1',?,'100.00',?,?,?,?,?)", (did, CN, mov, did[1:], dia + 'T10:00:00', st, did * 22, xml, agora, agora))
con.commit(); con.close()
pg = c.get('/credito-simples').text; assert 'Nova conferência' in pg and 'Crédito do Simples' in pg
r = c.post('/credito-simples', data={'empresa': CN, 'de': '2026-10-01', 'ate': '2026-10-31', 'csrf': 'falso'}); assert 'erro=' in r.headers['location']
r = c.post('/credito-simples', data={'empresa': '123', 'de': '2026-10-01', 'ate': '2026-10-31', 'csrf': tk}); assert 'erro=' in r.headers['location']
r = c.post('/credito-simples', data={'empresa': CN, 'de': '2026-10-31', 'ate': '2026-10-01', 'csrf': tk}); assert 'erro=' in r.headers['location']
r = c.post('/credito-simples', data={'empresa': CN, 'de': '2026-10-01', 'ate': '2026-10-31', 'csrf': tk}); assert r.status_code == 303 and r.headers['location'].startswith('/tarefa/')          # responde na hora
tid = r.headers['location'].rsplit('/', 1)[1]
for _ in range(300):
    est = c.get(f'/tarefa/{tid}/estado').json()
    if est['pronto'] or est['erro']: break
    time.sleep(0.1)
assert est['pronto'] and est['destino'].startswith('/credito-simples/2'), est
aid = est['destino'].rsplit('/', 1)[1]; res = cs.ler(aid)
assert res['lidas'] == 5 and res['nao_simples'] == 1 and res['contagem'] == {'divergente': 1, 'incompleto': 1, 'correto': 1, 'sem_credito': 1, 'sem_dado': 0}, res          # saída, cancelada e fora do período ficam de fora
assert res['valores']['divergente'] == '7.00' and res['valores']['correto'] == '7.00'
pg = c.get('/credito-simples/' + aid).text; assert 'Divergente' in pg and 'Conferir' in pg and 'Crédito correto</span>' not in pg and 'FORNECEDOR SIMPLES LTDA' in pg
pg = c.get('/credito-simples/' + aid + '?grupo=correto').text; assert 'Crédito correto' in pg and '/documentos/d2/pdf' in pg and '>7.00%<' in pg
pg = c.get('/credito-simples/' + aid).text; assert '/documentos/d1/pdf' in pg and 'Abrir PDF' in pg
r = c.get('/credito-simples/' + aid + '/pdf'); assert r.status_code == 200 and r.content[:4] == b'%PDF'
r = c.get('/credito-simples/' + aid + '/xlsx'); assert r.status_code == 200 and r.content[:2] == b'PK'
assert c.get('/credito-simples/20260101-000000-abcd').status_code == 303 and c.get('/credito-simples/..%2Fx/pdf').status_code in (404, 303)
assert 'Crédito do Simples' in c.get('/situacao').text                                                                          # no menu
# --- texto pronto para o fornecedor
pg = c.get('/credito-simples/' + aid).text; assert f'/credito-simples/{aid}/fornecedor?cnpj=99888777000166' in pg and 'Baixar os textos para os fornecedores' in pg
r = c.get(f'/credito-simples/{aid}/fornecedor?cnpj=99888777000166'); assert r.status_code == 200 and 'Copiar o texto' in r.text and '/static/copiar.js' in r.text
for trecho in ('Regularização de notas fiscais emitidas para ' + res['empresa'], 'FORNECEDOR SIMPLES LTDA', 'NF-e nº 10', 'não permite o crédito', 'NF-e nº 12', 'não traz o valor ou a alíquota', 'não aproveitaremos o crédito', 'Atenciosamente,\nAdmin'):
    assert trecho in cs.texto_fornecedor(res, '99888777000166', 'Admin').replace('&#39;', "'"), trecho
assert 'NF-e nº 11' not in cs.texto_fornecedor(res, '99888777000166')          # nota correta não entra no pedido
assert cs.texto_fornecedor(res, '00000000000000') == '' and c.get(f'/credito-simples/{aid}/fornecedor?cnpj=1').status_code == 303
r = c.get(f'/credito-simples/{aid}/textos.txt'); assert r.status_code == 200 and 'text/plain' in r.headers['content-type'] and 'attachment' in r.headers['content-disposition'] and b'NF-e n\xc2\xba 10' in r.content
# --- aviso no Fechamento do mês
pg = c.get('/fechamento'); assert pg.status_code == 200 and 'Crédito do Simples' in pg.text
for _ in range(100):
    pg = c.get('/fechamento').text
    if 'Conferindo...' not in pg: break
    time.sleep(0.1)
assert '1 divergente(s)' in pg and 'R$ 7.00 em risco' in pg and f'/credito-simples?empresa={CN}&de=2026-10-01&ate=2026-10-31' in pg, pg[-1500:]
pg2 = c.get(f'/credito-simples?empresa={CN}&de=2026-10-01&ate=2026-10-31').text; assert 'value="2026-10-01"' in pg2 and 'value="2026-10-31"' in pg2          # o link do aviso já abre com o mês
# nota nova no mês: o aviso é refeito sozinho
con = sqlite3.connect(str(core.DB_PATH)); con.execute("INSERT INTO documents(doc_id,cnpj,family,doc_type,direction,number,series,issued_at,value,status,access_key,xml,first_seen_at,last_seen_at) VALUES('d9',?,'nfe','NF-e','Entrada','99','1','2026-10-20T10:00:00','100.00','Autorizado',?,?,?,?)", (CN, '9' * 44, nfe(csosn='102', cpl=FRASE, numero='99'), agora + 'Z', agora + 'Z')); con.commit(); con.close()
for _ in range(100):
    pg = c.get('/fechamento').text
    if 'Conferindo...' not in pg: break
    time.sleep(0.1)
assert '2 divergente(s)' in pg, pg[-1200:]
# --- aviso logo depois da busca
motor = app.state.motor; assert motor.cfg.get('credito_aviso') is None or not motor.cfg['credito_aviso'].get('itens')
assert motor.conferir_credito_novas() >= 3          # d1, d8 e d9 (entrada, não cancelada, divergente); d5 cancelada e d6 saída ficam de fora
av = motor.cfg['credito_aviso']['itens']; assert {i['numero'] for i in av} == {'10', '17', '99'} and all(i['empresa'] for i in av), av
assert motor.conferir_credito_novas() == 0 and len(motor.cfg['credito_aviso']['itens']) == 3          # só as novas: não repete
pg = c.get('/situacao').text; assert '3 nota(s) nova(s) com crédito do Simples divergente' in pg          # banner no topo de todas as telas
pg = c.get('/credito-simples').text; assert 'Avisos de notas novas' in pg and '/documentos/d1/pdf' in pg and 'FORNECEDOR SIMPLES LTDA' in pg and 'nota(s) nova(s) com crédito' not in pg.split('<main')[1].split('Avisos de notas novas')[0]
r = c.post('/credito-simples/avisos/dispensar', data={'csrf': 'falso'}); assert len(motor.cfg['credito_aviso']['itens']) == 3          # sem CSRF não dispensa
tk2 = c.cookies.get('exato_csrf'); r = c.post('/credito-simples/avisos/dispensar', data={'csrf': tk2}); assert r.status_code == 303 and not motor.cfg['credito_aviso']['itens']
assert 'nota(s) nova(s) com crédito' not in c.get('/situacao').text
cs._limpar_antigas(0); assert (cs.pasta() / 'mensal.json').exists() and not list(cs.pasta().glob('2026*.json')) is False          # a limpeza das conferências antigas nunca apaga os avisos do fechamento
print('Exato Web (crédito do Simples): OK')
