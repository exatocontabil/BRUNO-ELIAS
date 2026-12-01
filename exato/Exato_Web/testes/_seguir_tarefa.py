"""Ajuda dos testes: o pedido devolve '/tarefa/<id>'; segue até terminar e devolve o endereço final (ou o erro)."""
import time


def seguir(cliente, resposta):
    loc = resposta.headers['location']
    if not loc.startswith('/tarefa/'): return loc
    tid = loc.rsplit('/', 1)[1]
    for _ in range(600):
        est = cliente.get(f'/tarefa/{tid}/estado').json()
        if est['pronto'] or est['erro']: break
        time.sleep(0.1)
    assert est['pronto'] and not est['erro'], est
    return est['destino']
