"""Exato Web: índices de leitura rápida (consultas que antes atravessavam o XML de todas as notas) e cuidado com a rodada de busca."""
import os, sys, sqlite3, tempfile, threading, datetime
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_idx_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'k'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes')); sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from web import cofre as cm, indices
from web.app import criar_app
app = criar_app(importador=cm.ImportadorFalso()); core = app.state.core; motor = app.state.motor; core.init_database()
agora = datetime.datetime.now().isoformat(timespec='seconds')
con = sqlite3.connect(str(core.DB_PATH))
con.executemany("INSERT INTO documents(doc_id,cnpj,family,doc_type,direction,number,series,issued_at,value,status,access_key,xml,first_seen_at,last_seen_at) VALUES(?,?,'nfe','NF-e','Entrada',?,'1',?,'1.00','Autorizado',?,?,?,?)",
                [(f'd{i}', '11222333000181', str(i), f'2026-10-{1 + i % 28:02d}T10:00:00', f'{i:044d}', b'<x>' + b'a' * 3000 + b'</x>', agora, agora) for i in range(300)])
con.commit(); con.close()
assert len(indices.faltam(core.DB_PATH)) == len(indices.INDICES)
# com uma rodada em andamento, não cria (e espera); sem rodada, cria tudo
motor._trava.acquire(); assert indices.criar(core.DB_PATH, motor, esperar=lambda s: None, tentativas=2) == 0 and len(indices.faltam(core.DB_PATH)) == len(indices.INDICES)
motor._trava.release(); assert indices.criar(core.DB_PATH, motor) == len(indices.INDICES) and not indices.faltam(core.DB_PATH)
assert motor._trava.acquire(blocking=False); motor._trava.release()          # a trava da busca ficou livre
assert indices.criar(core.DB_PATH, motor) == 0          # segunda vez: nada a fazer
# as consultas usam só o índice (não abrem o XML)
con = sqlite3.connect(str(core.DB_PATH))
def plano(sql, args=()): return ' | '.join(r[3] for r in con.execute('EXPLAIN QUERY PLAN ' + sql, args).fetchall())
p = plano("SELECT COUNT(*) FROM documents WHERE first_seen_at>=? AND COALESCE(status,'')<>'Evento'", ('2026-12-01',)); assert 'COVERING INDEX' in p, p
from web import credito_simples as cs
p = plano("SELECT COUNT(*), COALESCE(SUM(status='Cancelado'),0) FROM documents WHERE cnpj=? AND family='nfe' AND direction='Entrada' AND issued_at>=? AND issued_at<? AND status!='Evento'", ('11222333000181', '2026-10-01', '2026-10-32')); assert 'COVERING INDEX' in p, p
from web import nucleo
repo = nucleo.modulo('exato_repositorio'); repo.preparar_banco(con)
sql = f"""SELECT d.cnpj, COALESCE(c.name,''), {repo._SQL_MES} AS mes, COUNT(*), SUM(CASE WHEN r.copiado_em IS NOT NULL THEN 1 ELSE 0 END) FROM documents d LEFT JOIN companies c ON c.cnpj=d.cnpj LEFT JOIN repositorio_copias r ON r.doc_id=d.doc_id WHERE COALESCE(r.removido,0)=0 GROUP BY d.cnpj, mes ORDER BY mes DESC, 2"""
p = plano(sql); assert 'SCAN d USING COVERING INDEX' in p, p          # Repositório: números por empresa e mês sem abrir o XML
con.close()
con = sqlite3.connect(str(core.DB_PATH)); assert cs._assinatura(con, '11222333000181', '2026-10').startswith('300|0'); con.close()
# memória do computador: computador pequeno ou sem folga = um tipo de nota por vez; memória no fim = espera (e nunca para sempre)
from web import memoria
assert memoria.apertada({'total_mb': 4096, 'livre_mb': 3000}) and memoria.apertada({'total_mb': 16000, 'livre_mb': 800}) and not memoria.apertada({'total_mb': 16000, 'livre_mb': 8000}) and not memoria.apertada(None)
assert memoria.critica({'total_mb': 4096, 'livre_mb': 300}) and not memoria.critica({'total_mb': 4096, 'livre_mb': 2000})
esperas = []; assert memoria.esperar_folga(esperas.append, leitura=lambda: {'total_mb': 4096, 'livre_mb': 100}, maximo_s=20, passo_s=5) == 20 and len(esperas) == 4          # espera no máximo
assert memoria.esperar_folga(esperas.append, leitura=lambda: {'total_mb': 4096, 'livre_mb': 3000}) == 0
assert memoria.esperar_folga(esperas.append, cancelado=lambda: True, leitura=lambda: {'total_mb': 4096, 'livre_mb': 100}) == 0          # cancelou: não espera
assert 'Memória' in __import__('web.diagnostico', fromlist=['x']).montar_zip.__code__.co_consts.__str__() or 'Memória' in open(RAIZ / 'web' / 'diagnostico.py', encoding='utf-8').read()          # entra no Diagnóstico
print('Exato Web (índices do banco): OK')
