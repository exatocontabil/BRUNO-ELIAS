"""Exato Web: na auditoria o sentido da nota vem do tipo de operação da nota. Nota emitida pela própria empresa, mas de ENTRADA, aparece em entrada (não em saída)."""
import os, sys, sqlite3, tempfile, datetime
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_dir_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'k'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes')); sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from web import cofre as cm, auditoria_direcao as ad
from web.app import criar_app
app = criar_app(importador=cm.ImportadorFalso()); core = app.state.core; core.init_database()
CN = '11222333000181'; core.db_register_company(CN, 'EMPRESA TESTE LTDA'); agora = datetime.datetime.now().isoformat(timespec='seconds')
def nfe(n, tp, emit=CN, dest='99888777000166'):
    return (f'<?xml version="1.0"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe><ide><mod>55</mod><nNF>{n}</nNF><tpNF>{tp}</tpNF><dhEmi>2026-10-10T10:00:00-03:00</dhEmi></ide>'
            f'<emit><CNPJ>{emit}</CNPJ><xNome>X</xNome></emit><dest><CNPJ>{dest}</CNPJ></dest><total><ICMSTot><vNF>10.00</vNF></ICMSTot></total></infNFe></NFe></nfeProc>').encode()
casos = [('s1', 'Saída', nfe(1, 1)), ('e1', 'Saída', nfe(2, 0)), ('c1', 'Entrada', nfe(3, 1, emit='99888777000166', dest=CN)), ('ev', 'Saída', nfe(4, 0))]          # saída normal; emitida pela empresa mas de ENTRADA; compra normal
con = sqlite3.connect(str(core.DB_PATH))
for i, (did, mov, xml) in enumerate(casos):
    con.execute("INSERT INTO documents(doc_id,cnpj,family,doc_type,direction,number,series,issued_at,value,status,access_key,xml,first_seen_at,last_seen_at) VALUES(?,?,'nfe','NF-e',?,?,'1','2026-10-10T10:00:00','10.00',?,?,?,?,?)",
                (did, CN, mov, str(i + 1), 'Evento' if did == 'ev' else 'Autorizado', f'{i + 1:044d}', xml, agora, agora))
con.commit()
con = sqlite3.connect(str(core.DB_PATH)); assert ad.chaves_entrada_propria(con, CN, '2026-10-01', '2026-10-31') == {f'{2:044d}'}; con.close()          # só a emitida pela empresa com operação de entrada (evento não conta)
assert ad.chaves_entrada_propria(sqlite3.connect(str(core.DB_PATH)), CN, '2026-11-01', '') == set()          # fora do período
ad.instalar(core); ad.instalar(core)
rows = {r['numero']: r['direcao'] for r in core._audit_xml_rows(CN, '2026-10-01', '2026-10-31', 'nfe')}
assert rows == {'1': 'Saída', '2': 'Entrada', '3': 'Entrada'}, rows
# nada guardado foi alterado
con = sqlite3.connect(str(core.DB_PATH)); assert con.execute("SELECT direction FROM documents WHERE doc_id='e1'").fetchone()[0] == 'Saída'; con.close()
print('Exato Web (auditoria: sentido pela nota): OK')
