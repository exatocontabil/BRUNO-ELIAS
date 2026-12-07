"""Fator R nas notas de serviço PRESTADAS (empresas do Simples Nacional).

Para cada NFS-e o Exato lê o código do serviço que está no XML (código nacional de 6 números, ex.: 17.01.01, ou o item da lista de serviços das notas dos municípios, ex.: 1.05)
e diz se esse serviço está na lista de atividades que entram no Fator R. A lista é uma TABELA DE GRUPOS (abaixo) que o contador pode ligar, desligar e completar na tela "Fator R".

Importante, e dito no relatório: o Fator R vale para a ATIVIDADE (o CNAE) da empresa, e o código do serviço da nota é só um indício. Quem decide é o contador.
Nada aqui altera nota, XML ou banco: só lê o XML e escreve na linha do relatório."""
import json, os, re, threading
import xml.etree.ElementTree as ET

from . import config

# Cada grupo: id, nome claro, lista de itens "NN.NN" da lista de serviços (LC 116/2003). Sugestão inicial: confira e ajuste na tela "Fator R".
GRUPOS = [
    {'id': 'ti', 'nome': 'Programas de computador, páginas na internet e consultoria em informática', 'itens': ['01.01', '01.02', '01.04', '01.05', '01.06', '01.08'],
     'obs': 'Suporte técnico e hospedagem (01.03 e 01.07) ficam fora: em geral já são do Anexo III.'},
    {'id': 'engenharia', 'nome': 'Engenharia, arquitetura, agronomia, geologia, topografia e cartografia', 'itens': ['07.01', '07.03', '07.19', '07.20'],
     'obs': 'Execução de obras (07.02 e outros) fica fora: é do Anexo IV.'},
    {'id': 'medicina', 'nome': 'Medicina, clínicas, hospitais e enfermagem', 'itens': ['04.01', '04.03', '04.06', '04.11'], 'obs': ''},
    {'id': 'diagnostico', 'nome': 'Laboratórios e diagnóstico por imagem', 'itens': ['04.02'], 'obs': 'Análises clínicas, tomografia, ressonância, ultrassonografia, radiologia.'},
    {'id': 'odonto', 'nome': 'Odontologia e próteses', 'itens': ['04.12', '04.14'], 'obs': ''},
    {'id': 'terapias', 'nome': 'Psicologia, fisioterapia, fonoaudiologia, nutrição, acupuntura e terapias', 'itens': ['04.05', '04.08', '04.09', '04.10', '04.15', '04.16'], 'obs': ''},
    {'id': 'veterinaria', 'nome': 'Medicina veterinária', 'itens': ['05.01', '05.02', '05.03'], 'obs': ''},
    {'id': 'academias', 'nome': 'Academias, dança, esportes e artes marciais', 'itens': ['06.04'], 'obs': ''},
    {'id': 'design', 'nome': 'Design, desenho técnico e programação visual', 'itens': ['23.01', '32.01'], 'obs': ''},
    {'id': 'pericia', 'nome': 'Perícia, laudos, avaliação, leilão e análises técnicas', 'itens': ['17.09', '17.13', '28.01', '30.01', '31.01'], 'obs': ''},
    {'id': 'consultoria', 'nome': 'Consultoria, gestão, administração e auditoria', 'itens': ['17.01', '17.03', '17.12', '17.16', '17.17', '17.18'],
     'obs': 'Contabilidade (17.19) e advocacia (17.14) ficam fora: têm tratamento próprio no Simples.'},
    {'id': 'publicidade', 'nome': 'Publicidade e propaganda', 'itens': ['17.06', '10.08'], 'obs': ''},
    {'id': 'jornalismo', 'nome': 'Jornalismo, assessoria de imprensa e relações públicas', 'itens': ['35.01'], 'obs': ''},
    {'id': 'intermediacao', 'nome': 'Representação comercial, agenciamento e intermediação de negócios', 'itens': ['10.01', '10.02', '10.03', '10.04', '10.05', '10.09', '10.10'],
     'obs': 'Agenciamento de mão de obra não entra.'},
    {'id': 'despachante', 'nome': 'Despachante, comissaria e tradução', 'itens': ['33.01'], 'obs': ''},
]
_POR_ITEM = {i: g for g in GRUPOS for i in g['itens']}
_trava = threading.Lock()


def _arquivo(): return config.DADOS / 'fator_r.json'


def carregar():
    """As escolhas do contador: grupos desligados, e códigos acrescentados ou retirados à mão."""
    try: d = json.loads(_arquivo().read_text(encoding='utf-8'))
    except Exception: d = {}
    ok = {g['id'] for g in GRUPOS}
    return {'desligados': [x for x in (d.get('desligados') or []) if x in ok], 'incluir': _codigos(d.get('incluir')), 'retirar': _codigos(d.get('retirar'))}


def salvar(desligados, incluir, retirar):
    ok = {g['id'] for g in GRUPOS}; dados = {'desligados': sorted(x for x in desligados if x in ok), 'incluir': _codigos(incluir), 'retirar': _codigos(retirar)}
    with _trava:
        alvo = _arquivo(); tmp = alvo.with_suffix('.tmp'); tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding='utf-8'); os.replace(tmp, alvo)
    return dados


def _codigos(valor):
    """Aceita lista ou texto ("17.20, 04.99; 1.05") e devolve códigos únicos no formato 17.20 (ou 17.20.01)."""
    if isinstance(valor, str): valor = re.split(r'[,;\s]+', valor)
    out = []
    for v in valor or []:
        c = formatar(v)
        if c and c not in out: out.append(c)
    return out


def formatar(v):
    """'1.05' -> '01.05'; '010501' -> '01.05.01'; '17.01.01' -> '17.01.01'. Vazio se não parecer um código de serviço."""
    s = str(v or '').strip()
    if re.fullmatch(r'\d{1,2}[.,]\d{1,2}([.,]\d{1,2})?', s):
        p = re.split(r'[.,]', s); return '.'.join(x.zfill(2) for x in p)
    d = re.sub(r'\D', '', s)
    if len(d) == 6: return f'{d[:2]}.{d[2:4]}.{d[4:]}'
    if len(d) == 4: return f'{d[:2]}.{d[2:]}'
    return ''


def _local(tag): return tag.rsplit('}', 1)[-1]


def codigo_do_xml(xml):
    """(código no formato 17.01.01 ou 01.05, descrição) lidos do XML da NFS-e. ('', '') se a nota não traz o código."""
    try: root = ET.fromstring(bytes(xml))
    except Exception: return '', ''
    achados = {}
    for el in root.iter():
        t = _local(el.tag)
        if t in ('cTribNac', 'ItemListaServico', 'xTribNac', 'xDescServ', 'Discriminacao') and (el.text or '').strip() and t not in achados: achados[t] = el.text.strip()
    cod = formatar(achados.get('cTribNac')) or formatar(achados.get('ItemListaServico'))
    desc = achados.get('xTribNac') or achados.get('xDescServ') or achados.get('Discriminacao') or ''
    return cod, re.sub(r'\s+', ' ', desc)[:160]


def _prefixo(cod): return '.'.join(cod.split('.')[:2])


def situacao(cod, regras=None):
    """('Sim', nome do grupo) se o código entra no Fator R; ('Não', '') se não entra; ('—', '') se a nota não traz o código."""
    if not cod: return '—', ''
    r = regras or carregar()
    if cod in r['retirar'] or _prefixo(cod) in r['retirar']: return 'Não', ''
    if cod in r['incluir'] or _prefixo(cod) in r['incluir']: return 'Sim', 'Código acrescentado por você'
    g = _POR_ITEM.get(_prefixo(cod))
    if g and g['id'] not in r['desligados']: return 'Sim', g['nome']
    return 'Não', ''


def acrescentar(linha, xml, regras=None):
    """Põe na linha do relatório o código do serviço e o Fator R. Só para notas PRESTADAS; nas tomadas o Fator R não se aplica."""
    if linha.get('tipo') != 'Prestado': linha.update(servico_cod='', servico_desc='', fator_r='', fator_grupo=''); return linha
    cod, desc = codigo_do_xml(xml); fr, grupo = situacao(cod, regras)
    linha.update(servico_cod=cod, servico_desc=desc, fator_r=fr, fator_grupo=grupo); return linha


def resumo(linhas):
    """Soma só as notas AUTORIZADAS prestadas (as canceladas ficam à parte, como no resto do relatório).
    Devolve {'sim': (qtd, valor), 'nao': (qtd, valor), 'sem': (qtd, valor), 'canc': (qtd, valor), 'codigos': [...]}"""
    from decimal import Decimal
    z = Decimal('0.00'); soma = {'sim': [0, z], 'nao': [0, z], 'sem': [0, z], 'canc': [0, z]}; cods = {}
    for r in linhas:
        if r.get('tipo') != 'Prestado': continue
        v = Decimal(str(r.get('valor') or 0))
        if r.get('situacao') == 'Cancelada': soma['canc'][0] += 1; soma['canc'][1] += v; continue
        k = {'Sim': 'sim', 'Não': 'nao'}.get(r.get('fator_r'), 'sem'); soma[k][0] += 1; soma[k][1] += v
        c = cods.setdefault(r.get('servico_cod') or '', {'cod': r.get('servico_cod') or '', 'desc': r.get('servico_desc') or '', 'fator_r': r.get('fator_r') or '—', 'qtd': 0, 'valor': z}); c['qtd'] += 1; c['valor'] += v
    out = {k: tuple(v) for k, v in soma.items()}; out['codigos'] = sorted(cods.values(), key=lambda c: (-c['valor'], c['cod'])); return out


def nao_optantes(linhas_xml):
    """Quantas notas prestadas dizem que o prestador NÃO é optante pelo Simples (1 = não optante; 2 = MEI; 3 = ME/EPP do Simples)."""
    return sum(1 for x in linhas_xml if x == '1')


def regime_do_xml(xml):
    try: root = ET.fromstring(bytes(xml))
    except Exception: return ''
    for el in root.iter():
        if _local(el.tag) == 'opSimpNac': return (el.text or '').strip()
    return ''


def enriquecer_linhas(rows_db, linhas, db_path, regras=None):
    """Relatório de DOCUMENTOS FISCAIS: põe código do serviço e Fator R nas linhas de NFS-e PRESTADAS.
    `linhas` vêm do núcleo na mesma ordem de `rows_db` (sem os eventos); cada par é conferido pela chave de acesso. O XML é lido em lotes de 300 e descartado. Nunca levanta erro."""
    import sqlite3
    try:
        regras = regras or carregar(); pares = []
        validas = [r for r in (rows_db or []) if r.get('status') != 'Evento' and str(r.get('family') or '').lower() in ('nfe', 'nfce', 'cte', 'nfse')]
        if len(validas) != len(linhas): return linhas          # ordem não bate: melhor não marcar nada do que marcar a nota errada
        for r, l in zip(validas, linhas):
            if l.get('familia') == 'nfse' and l.get('movimentacao') == 'Prestado' and str(r.get('access_key') or '') == str(l.get('chave') or ''): pares.append((r, l))
        for i in range(0, len(pares), 300):
            lote = pares[i:i + 300]; ids = [r['doc_id'] for r, _ in lote]; xmls = {}
            try:
                con = sqlite3.connect(db_path, timeout=30)
                try:
                    for did, x in con.execute(f"SELECT doc_id, xml FROM documents WHERE doc_id IN ({','.join('?' * len(ids))})", ids).fetchall(): xmls[did] = bytes(x or b'')
                finally: con.close()
            except sqlite3.Error: xmls = {}
            for r, l in lote:
                cod, desc = codigo_do_xml(xmls.get(r['doc_id'], b'')); fr, grupo = situacao(cod, regras)
                l.update(servico_cod=cod, servico_desc=desc, fator_r=fr, fator_grupo=grupo, tipo='Prestado', regime=regime_do_xml(xmls.get(r['doc_id'], b'')))
    except Exception: pass
    return linhas
