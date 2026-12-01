"""Índices extras do banco para as telas do site (o banco é do núcleo, que não é alterado: os índices são só leitura rápida e podem ser apagados sem perda).

Por que existe: na tabela de notas, as colunas "primeira vez vista" e "última vez vista" ficam DEPOIS do XML. Qualquer consulta que precise delas obriga o banco a atravessar o XML de
TODAS as notas (num banco de 3 GB, num computador de 4 GB de memória, isso levava mais de 100 segundos e travava o site). Com um índice que já tem as colunas, a consulta lê só o índice."""
import sqlite3, threading, time

INDICES = (
    ('idx_documents_web_primeira', 'documents(first_seen_at, status)'),                       # "notas novas hoje" (Exatinho)
    ('idx_documents_web_repo', 'documents(cnpj, issued_at, first_seen_at, doc_id)'),          # Repositório: números por empresa e mês
    ('idx_documents_web_mes', 'documents(cnpj, family, direction, issued_at, status)'),       # Fechamento / crédito do Simples: nota por empresa e mês
)
_estado = {'rodando': False, 'feito': False}


def faltam(db_path):
    con = sqlite3.connect(str(db_path), timeout=10)
    try:
        tem = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        tabela = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'").fetchone()
    finally: con.close()
    return [i for i in INDICES if i[0] not in tem] if tabela else []


def criar(db_path, motor=None, esperar=time.sleep, tentativas=240):
    """Cria o que falta, um índice por vez. Só quando não há rodada de busca (e impede uma de começar enquanto cria): criar índice segura a gravação do banco por alguns minutos
    num banco grande. Devolve quantos criou."""
    feitos = 0
    for nome, definicao in faltam(db_path):
        trava = getattr(motor, '_trava', None); segurou = False
        for _ in range(tentativas):
            if trava is None or trava.acquire(blocking=False): segurou = trava is not None; break
            esperar(5)
        else: return feitos          # sempre ocupado: tenta de novo na próxima abertura
        try:
            con = sqlite3.connect(str(db_path), timeout=120)
            try: con.execute('PRAGMA busy_timeout=120000'); con.execute(f'CREATE INDEX IF NOT EXISTS {nome} ON {definicao}'); con.commit(); feitos += 1
            finally: con.close()
        except Exception: pass
        finally:
            if segurou:
                try: trava.release()
                except RuntimeError: pass
    return feitos


def iniciar(db_path, motor=None):
    """Em segundo plano, na abertura do site."""
    if _estado['rodando']: return
    def tarefa():
        _estado['rodando'] = True
        try: criar(db_path, motor)
        finally: _estado['rodando'] = False; _estado['feito'] = True
    threading.Thread(target=tarefa, daemon=True, name='indices-do-banco').start()
