"""Exato Web: a SEFAZ bloqueou por excesso de tentativas (cStat 656/657): o Exato para de insistir por 1 hora (a busca normal e a busca só do que falta) e explica."""
import os, sys, tempfile
from pathlib import Path
RAIZ = Path(__file__).resolve().parents[1]
os.environ['EXATO_WEB_DADOS'] = tempfile.mkdtemp(prefix='exato_web_blq_'); os.environ['EXATO_WEB_HTTPS'] = '0'; os.environ['EXATO_WEB_COFRE_CHAVE'] = 'k'
sys.path.insert(0, str(RAIZ)); sys.path.insert(0, str(RAIZ / 'testes')); sys.path.insert(0, str(RAIZ.parent / 'Exato_Central_Fiscal_V190' / 'testes'))
from web import cofre as cm
from web.app import criar_app
app = criar_app(importador=cm.ImportadorFalso()); core = app.state.core; motor = app.state.motor; core.init_database()
CN = '54865676000177'; core.db_register_company(CN, 'EMPRESA TESTE LTDA')
assert motor.bloqueio_sefaz(CN) == 0
for cst in ('117', '118', '137', '', '9999'): motor.marcar_bloqueio(CN, cst); assert motor.bloqueio_sefaz(CN) == 0, cst          # só 656/657 bloqueiam
motor.marcar_bloqueio(CN, '657', 'Bloqueado por excesso de tentativas - Lista de documentos'); falta = motor.bloqueio_sefaz(CN); assert 3500 < falta <= 3600, falta
assert motor.bloqueio_sefaz('11222333000181') == 0 and motor.cfg['nfe_bloqueio'][CN]          # só a empresa que foi bloqueada
# busca só do que falta: com o bloqueio, nem consulta a SEFAZ e explica
chamadas = []; core.sync_documents_automatically = lambda *a, **k: chamadas.append(1) or {}
lista = [{'familia': 'nfe', 'ator': '1', 'data': '2026-11-05', 'chave': '1' * 44, 'numero': '10'}]
r = motor.buscar_faltantes(CN, lista, None)
assert not chamadas and r['esperar'] and 'bloqueou por excesso de tentativas' in r['esperar'][0] and 'Emitente' not in r['esperar'][0] and '(saída)' in r['esperar'][0], r
# passada a hora, volta ao normal
motor.cfg['nfe_bloqueio'][CN] = '2000-01-01T00:00:00'; assert motor.bloqueio_sefaz(CN) == 0
print('Exato Web (bloqueio da SEFAZ): OK')
