"""Prepara o endereço seguro do escritório (roda com permissão de administrador, chamado pelo instalador): endereco.pyw <pasta do Exato Web> <pasta dos dados> <endereço>"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import endereco

if __name__ == '__main__' and len(sys.argv) > 1 and sys.argv[1] == '--reparar-hosts':          # só conserta o arquivo de nomes do Windows (chamado pelo instalador com permissão de administrador)
    ok, msg = endereco.reparar_hosts()
    try:
        from datetime import datetime
        log = Path(sys.argv[2]) / 'logs' if len(sys.argv) > 2 else Path.home() / 'ExatoWebDados' / 'logs'; log.mkdir(parents=True, exist_ok=True)
        with open(log / 'endereco.log', 'a', encoding='utf-8') as f: f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {'OK  ' if ok else 'INFO'} hosts: {msg}\n")
    except OSError: pass
    sys.exit(0)

if __name__ == '__main__':
    app, dados, nome = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    try: ok, msg = endereco.configurar(app / 'app', dados, nome)
    except Exception as e: ok, msg = False, f'Não consegui preparar o endereço seguro: {type(e).__name__}'
    try:
        (dados / 'logs').mkdir(parents=True, exist_ok=True)
        with open(dados / 'logs' / 'endereco.log', 'a', encoding='utf-8') as f: f.write(('OK  ' if ok else 'ERRO') + f' {nome}: {msg}\n')
    except OSError: pass
    sys.exit(0 if ok else 1)
