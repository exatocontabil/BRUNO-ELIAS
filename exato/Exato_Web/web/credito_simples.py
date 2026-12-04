"""Conferência do crédito do Simples Nacional nas COMPRAS (NF-e de entrada de fornecedores do Simples).

O problema que resolve: o fornecedor escreve o ICMS nas informações complementares ("permite o aproveitamento do crédito de ICMS no valor de R$ ..."), mas a nota
não traz o código que permite o crédito (101 ou 201, com valor e alíquota do crédito). Quem aproveita esse crédito pode cair na malha fiscal.
Aqui o Exato lê o XML de cada compra do período e separa:
  correto     o código permite o crédito (101/201, ou 900 com valor) e a nota traz o valor e a alíquota do crédito;
  divergente  o código NÃO permite o crédito, mas a nota diz (ou lança) crédito: risco, conferir antes de aproveitar;
  incompleto  o código permite, mas faltam o valor ou a alíquota do crédito: conferir;
  sem_credito o código não permite e a nota também não fala em crédito: nada a fazer;
  sem_dado    não dá para saber (nunca é tratado como "sem crédito").
Só lê o banco; nunca altera nota. A decisão fiscal continua sendo da pessoa."""
import json, os, re, secrets, sqlite3, threading, unicodedata
import time as _time
import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal
from html import unescape

from . import config, nucleo

GRUPOS = ('divergente', 'incompleto', 'correto', 'sem_credito', 'sem_dado')
ROTULO = {'divergente': 'Divergente', 'incompleto': 'Conferir', 'correto': 'Crédito correto', 'sem_credito': 'Sem crédito', 'sem_dado': 'Sem dado'}
MOTIVO = {
    'divergente': 'A nota diz que permite o crédito, mas o código do ICMS não permite (falta o 101). Não aproveite sem conferir com o fornecedor.',
    'incompleto': 'O código permite o crédito, mas a nota não traz o valor ou a alíquota do crédito. Confira com o fornecedor.',
    'correto': 'O código permite o crédito e a nota traz o valor e a alíquota. Pode aproveitar.',
    'sem_credito': 'A nota não permite o crédito e não fala em crédito. Nada a fazer.',
    'sem_dado': 'A nota não traz dados para saber se permite o crédito.'}
COM_CREDITO = {'101', '201'}
_ZERO = Decimal('0.00')


def _loc(tag): return tag.rsplit('}', 1)[-1] if isinstance(tag, str) else ''


def _dec(x):
    try: return Decimal(str(x).strip().replace(',', '.'))
    except Exception: return None


def _sem_acento(t): return ''.join(c for c in unicodedata.normalize('NFD', str(t or '')) if unicodedata.category(c) != 'Mn').lower()


def _numero_br(t):
    t = t.strip()
    if re.fullmatch(r'\d{1,3}(?:\.\d{3})*,\d{1,2}', t): t = t.replace('.', '').replace(',', '.')
    else: t = t.replace(',', '.')
    return _dec(t)


def texto_de_credito(texto):
    """(diz_credito, valor, aliquota) a partir das informações complementares. Só vale como "diz crédito" se o texto fala de crédito de ICMS/aproveitamento."""
    t = _sem_acento(unescape(str(texto or '')))
    if 'credito' not in t or not ('icms' in t or 'aproveit' in t or 'lc 123' in t or 'lc123' in t or 'art. 23' in t or 'art 23' in t): return False, None, None
    # "NÃO permite" / "não gera direito a crédito" não é pedido de crédito
    if re.search(r'n[aã]o\s+(?:permite|gera|da|confere|possui)[^.;]{0,60}cr[eé]dito', t): return False, None, None
    valor = None; aliq = None
    m = re.search(r'r\$\s*([\d\.]+,\d{1,2}|\d+\.\d{1,2}|\d+)', t)
    if m: valor = _numero_br(m.group(1))
    m = re.search(r'(\d{1,2}(?:[,.]\d{1,4})?)\s*%', t)
    if m: aliq = _numero_br(m.group(1))
    return True, valor, aliq


def analisar(xml):
    """Lê o XML de UMA NF-e. Devolve {'grupo', 'csosn', 'valor', 'aliquota', 'fornecedor', 'fornecedor_cnpj', 'numero', 'data', 'valor_nota'}.
    Fornecedor que não é do Simples (regime normal ou sem dado do regime) volta com grupo None. Nunca levanta erro."""
    base = {'grupo': None, 'csosn': '', 'valor': None, 'aliquota': None, 'fornecedor': '', 'fornecedor_cnpj': '', 'numero': '', 'data': '', 'valor_nota': None}
    try:
        raiz = ET.fromstring(bytes(xml or b''))
    except Exception: return dict(base, grupo='sem_dado')
    crt = ''; csosn = []; vcred = _ZERO; aliqs = []; infcpl = ''
    for e in raiz.iter():
        n = _loc(e.tag); v = (e.text or '').strip()
        if n == 'CRT' and not crt: crt = v
        elif n == 'CSOSN': csosn.append(v)
        elif n == 'vCredICMSSN': vcred += (_dec(v) or _ZERO)
        elif n == 'pCredSN':
            d = _dec(v)
            if d: aliqs.append(d)
        elif n == 'infCpl': infcpl += ' ' + v
        elif n == 'xNome' and not base['fornecedor']: base['fornecedor'] = v
        elif n == 'nNF' and not base['numero']: base['numero'] = v
        elif n in ('dhEmi', 'dEmi') and not base['data']: base['data'] = v[:10]
        elif n == 'vNF' and base['valor_nota'] is None: base['valor_nota'] = _dec(v)
    em = next((e for e in raiz.iter() if _loc(e.tag) == 'emit'), None)
    if em is not None:
        for e in em:          # só os filhos diretos do emitente (o xNome do endereço não é o nome da empresa)
            if _loc(e.tag) in ('CNPJ', 'CPF'): base['fornecedor_cnpj'] = (e.text or '').strip()
            elif _loc(e.tag) == 'xNome': base['fornecedor'] = (e.text or '').strip()
    if crt == '3': return base          # regime normal: o crédito vem do ICMS destacado, outra regra
    if crt not in ('1', '2', '4'): return dict(base, grupo='sem_dado')
    cs = {c for c in csosn if c}; base['csosn'] = ', '.join(sorted(cs))
    diz, v_txt, a_txt = texto_de_credito(infcpl)
    aliq = max(aliqs) if aliqs else None
    permite = bool(cs & COM_CREDITO) or ('900' in cs and vcred > 0)
    if permite:
        base.update(valor=vcred if vcred > 0 else v_txt, aliquota=aliq or a_txt)
        base['grupo'] = 'correto' if (vcred > 0 and (aliq or 0) > 0) else 'incompleto'
    elif diz or vcred > 0:
        base.update(grupo='divergente', valor=vcred if vcred > 0 else v_txt, aliquota=aliq or a_txt)
    else: base['grupo'] = 'sem_credito' if cs else 'sem_dado'
    return base


def pasta():
    p = config.DADOS / 'credito_simples'; p.mkdir(parents=True, exist_ok=True); return p


def conferir(cnpj, de='', ate='', progresso=None):
    """Lê as NF-e de ENTRADA (não canceladas) da empresa no período, em lotes, e grava o resultado. Devolve o resumo gravado (com `id`)."""
    res = _ler(cnpj, de, ate, progresso)
    (pasta() / (res['id'] + '.json')).write_text(json.dumps(res, ensure_ascii=False), encoding='utf-8'); _limpar_antigas(); return res


def _ler(cnpj, de='', ate='', progresso=None, pausa=0):
    """Faz a leitura e devolve o resultado SEM gravar (o fechamento do mês só guarda os números)."""
    core = nucleo.core(); d = re.sub(r'\D', '', cnpj or ''); avisar = progresso or (lambda t: None)
    nome = ''
    try: nome = next((c.get('name') for c in core.db_list_companies(5000) if re.sub(r'\D', '', str(c['cnpj'])) == d), '') or ''
    except Exception: pass
    con = sqlite3.connect(str(core.DB_PATH), timeout=30)
    sql = "SELECT doc_id, number, issued_at, value, status, access_key, xml FROM documents WHERE cnpj=? AND family='nfe' AND direction='Entrada' AND status NOT IN ('Evento','Cancelado') AND doc_id>?"
    args = [d]
    if de: sql += ' AND substr(issued_at,1,10)>=?'; args.append(de)
    if ate: sql += ' AND substr(issued_at,1,10)<=?'; args.append(ate)
    linhas = []; contagem = {g: 0 for g in GRUPOS}; valores = {g: _ZERO for g in GRUPOS}; lidas = 0; nao_simples = 0; ultimo = ''
    try:
        while True:
            lote = con.execute(sql + ' ORDER BY doc_id LIMIT 300', [args[0], ultimo] + args[1:]).fetchall()
            if not lote: break
            for doc_id, numero, emitida, valor, _st, chave, xml in lote:
                lidas += 1; ultimo = doc_id
                a = analisar(xml)
                if a['grupo'] is None: nao_simples += 1; continue
                g = a['grupo']; contagem[g] += 1
                if a['valor'] and g in ('divergente', 'incompleto', 'correto'): valores[g] += a['valor']
                linhas.append({'doc_id': doc_id, 'numero': a['numero'] or str(numero or ''), 'data': a['data'] or str(emitida or '')[:10], 'fornecedor': a['fornecedor'], 'fornecedor_cnpj': a['fornecedor_cnpj'],
                               'valor_nota': str(a['valor_nota'] if a['valor_nota'] is not None else (valor or '')), 'csosn': a['csosn'], 'grupo': g, 'credito': str(a['valor']) if a['valor'] else '',
                               'aliquota': str(a['aliquota']) if a['aliquota'] else '', 'chave': chave or ''})
            avisar(f'Lendo as compras... {lidas} nota(s) conferidas')
            if pausa: _time.sleep(pausa)          # conferência em segundo plano: dá a vez para quem está usando o site
    finally: con.close()
    linhas.sort(key=lambda r: (GRUPOS.index(r['grupo']), r['data'], r['numero']))
    aid = datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(2)
    res = {'id': aid, 'cnpj': d, 'empresa': nome or d, 'de': de, 'ate': ate, 'em': datetime.now().isoformat(timespec='seconds'), 'lidas': lidas, 'nao_simples': nao_simples,
           'contagem': contagem, 'valores': {g: str(v) for g, v in valores.items()}, 'linhas': linhas}
    return res


def _conferencias():
    """Só os arquivos de conferência (AAAAMMDD-HHMMSS-xxxx.json); `mensal.json` (avisos do fechamento) é outra coisa e nunca é apagado nem listado."""
    return sorted((p for p in pasta().glob('*.json') if re.fullmatch(r'\d{8}-\d{6}-[0-9a-f]{4}', p.stem)), key=lambda p: p.name, reverse=True)


def _limpar_antigas(manter=60):
    arqs = _conferencias()
    for a in arqs[manter:]:
        try: a.unlink()
        except OSError: pass


def ler(aid):
    if not re.fullmatch(r'\d{8}-\d{6}-[0-9a-f]{4}', str(aid or '')): return None
    try: return json.loads((pasta() / (aid + '.json')).read_text(encoding='utf-8'))
    except Exception: return None


def historico(limite=15, cnpj=''):
    out = []
    for a in _conferencias():
        try: r = json.loads(a.read_text(encoding='utf-8'))
        except Exception: continue
        if cnpj and r.get('cnpj') != cnpj: continue
        out.append({k: r.get(k) for k in ('id', 'cnpj', 'empresa', 'de', 'ate', 'em', 'lidas', 'contagem', 'valores')})
        if len(out) >= limite: break
    return out


def a_conferir(res): return [r for r in (res or {}).get('linhas', []) if r['grupo'] in ('divergente', 'incompleto')]


def gravar_xlsx(res, caminho):
    x = nucleo.modulo('exato_xlsx')
    cols = [{'title': 'Situação', 'width': 16}, {'title': 'Nº', 'width': 10}, {'title': 'Data', 'width': 12}, {'title': 'Fornecedor', 'width': 38}, {'title': 'CNPJ do fornecedor', 'width': 20},
            {'title': 'Valor da nota', 'width': 14, 'type': 'money'}, {'title': 'Código do ICMS', 'width': 14}, {'title': 'Crédito (R$)', 'width': 14, 'type': 'money'}, {'title': 'Alíquota (%)', 'width': 12},
            {'title': 'O que fazer', 'width': 70}, {'title': 'Chave de acesso', 'width': 46}]
    def lin(r): return [ROTULO[r['grupo']], r['numero'], r['data'], r['fornecedor'], r['fornecedor_cnpj'], r['valor_nota'], r['csosn'], r['credito'], r['aliquota'], MOTIVO[r['grupo']], r['chave']]
    return x.write_xlsx(caminho, [{'name': 'Divergentes e a conferir', 'columns': cols, 'rows': [lin(r) for r in a_conferir(res)]}, {'name': 'Todas as compras', 'columns': cols, 'rows': [lin(r) for r in res['linhas']]}])


# ---------------------------------------------------------------------------------------------- aviso no Fechamento do mês
_trava_mensal = threading.Lock(); _calculando = {'ativo': False}


def _arquivo_mensal(): return pasta() / 'mensal.json'


def _carregar_mensal():
    try: return json.loads(_arquivo_mensal().read_text(encoding='utf-8'))
    except Exception: return {}


def _assinatura(con, cnpj, mes):
    """Muda quando chega, some ou é cancelada uma NF-e de entrada do mês: a conferência guardada deixa de valer e é refeita. Usa só colunas do índice (não abre o XML de nenhuma nota)."""
    ini = mes + '-01'; fim = mes + '-32'
    r = con.execute("SELECT COUNT(*), COALESCE(SUM(status='Cancelado'),0) FROM documents WHERE cnpj=? AND family='nfe' AND direction='Entrada' AND issued_at>=? AND issued_at<? AND status!='Evento'", (cnpj, ini, fim)).fetchone()
    return f'{r[0]}|{r[1]}'


def _calcular_mensal(pares):
    core = nucleo.core()
    try:
        for cnpj, mes in pares:
            try:
                con = sqlite3.connect(str(core.DB_PATH), timeout=30)
                try: sig = _assinatura(con, cnpj, mes)
                finally: con.close()
                res = _ler(cnpj, mes + '-01', mes + '-31', pausa=0.25)
                with _trava_mensal:
                    m = _carregar_mensal(); m[f'{cnpj}|{mes}'] = {'sig': sig, 'lidas': res['lidas'], 'contagem': res['contagem'], 'valores': res['valores'], 'em': res['em']}
                    tmp = _arquivo_mensal().with_name('mensal.json.tmp'); tmp.write_text(json.dumps(m, ensure_ascii=False), encoding='utf-8'); os.replace(tmp, _arquivo_mensal())          # troca de uma vez: a tela nunca lê pela metade
            except Exception: pass
            _time.sleep(0.05)          # sem pressa: não atrapalha quem está usando o site
    finally: _calculando['ativo'] = False


def mensal_para(pares):
    """{(cnpj, 'AAAA-MM'): resumo ou None}. None = ainda sendo conferido (começa em segundo plano). Só lê o que já foi calculado; a conta vai sendo feita sozinha."""
    core = nucleo.core(); guardado = _carregar_mensal(); out = {}; faltam = []
    con = sqlite3.connect(str(core.DB_PATH), timeout=30)
    try:
        for cnpj, mes in pares:
            e = guardado.get(f'{cnpj}|{mes}')
            if e and e.get('sig') == _assinatura(con, cnpj, mes): out[(cnpj, mes)] = e
            else: out[(cnpj, mes)] = None; faltam.append((cnpj, mes))
    finally: con.close()
    if faltam and not _calculando['ativo']:
        _calculando['ativo'] = True; threading.Thread(target=_calcular_mensal, args=(faltam,), daemon=True, name='credito-mensal').start()
    return out


# ---------------------------------------------------------------------------------------------- aviso logo depois da busca
def novas_divergentes(desde, limite=5000):
    """NF-e de ENTRADA (não canceladas) que o Exato guardou depois de `desde` e que são divergentes (a nota diz que permite o crédito, mas o código não permite).
    Devolve (lista de avisos, momento da última nota vista). Só lê o banco."""
    core = nucleo.core(); nomes = {}
    try: nomes = {re.sub(r'\D', '', str(c['cnpj'])): c.get('name') or '' for c in core.db_list_companies(5000)}
    except Exception: pass
    con = sqlite3.connect(str(core.DB_PATH), timeout=30); itens = []; ultimo = ''
    try:
        rows = con.execute("SELECT doc_id, cnpj, number, issued_at, first_seen_at, xml FROM documents WHERE family='nfe' AND direction='Entrada' AND status NOT IN ('Evento','Cancelado') AND first_seen_at>? ORDER BY first_seen_at LIMIT ?", (desde or '', int(limite))).fetchall()
    finally: con.close()
    for doc_id, cnpj, numero, emitida, visto, xml in rows:
        ultimo = max(ultimo, str(visto or ''))
        a = analisar(xml)
        if a['grupo'] != 'divergente': continue
        itens.append({'id': str(doc_id), 'cnpj': cnpj, 'empresa': nomes.get(cnpj) or cnpj, 'mes': str((a['data'] or emitida or ''))[:7], 'numero': a['numero'] or str(numero or ''), 'fornecedor': a['fornecedor'],
                      'credito': str(a['valor']) if a['valor'] else '', 'em': datetime.now().isoformat(timespec='seconds')})
    return itens, ultimo


# ---------------------------------------------------------------------------------------------- texto pronto para o fornecedor
def _br(data):
    d = str(data or '')[:10]
    return f'{d[8:10]}/{d[5:7]}/{d[:4]}' if re.fullmatch(r'\d{4}-\d{2}-\d{2}', d) else d


def _real(v):
    try: return 'R$ ' + f'{Decimal(str(v)):,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    except Exception: return str(v or '')


def fornecedores_a_corrigir(res):
    """{cnpj do fornecedor: {'nome', 'divergentes': [linhas], 'incompletas': [linhas]}} só dos fornecedores com nota para corrigir."""
    out = {}
    for r in res.get('linhas', []):
        if r['grupo'] not in ('divergente', 'incompleto'): continue
        f = out.setdefault(r['fornecedor_cnpj'], {'nome': r['fornecedor'], 'divergentes': [], 'incompletas': []})
        f['divergentes' if r['grupo'] == 'divergente' else 'incompletas'].append(r)
    return out


def _lista(linhas):
    out = []
    for r in sorted(linhas, key=lambda x: (x['data'], x['numero'])):
        item = f"  - NF-e nº {r['numero']}, de {_br(r['data'])}, valor da nota {_real(r['valor_nota'])}"
        if r.get('credito'): item += f", crédito citado {_real(r['credito'])}"
        if r.get('csosn'): item += f", código do ICMS na nota: {r['csosn']}"
        out.append(item + (f"\n    Chave de acesso: {r['chave']}" if r.get('chave') else ''))
    return '\n'.join(out)


def texto_fornecedor(res, cnpj_fornecedor, assinatura=''):
    """Mensagem pronta (e-mail ou WhatsApp) pedindo ao fornecedor a regularização das notas. Sem dado inventado: tudo vem do XML. Devolve '' se não há nota para corrigir."""
    f = fornecedores_a_corrigir(res).get(cnpj_fornecedor)
    if not f: return ''
    emp = f"{res['empresa']} (CNPJ {_cnpj(res['cnpj'])})"
    t = [f"Assunto: Regularização de notas fiscais emitidas para {res['empresa']}", '', f"Prezados, {f['nome'] or 'fornecedor'}:", '',
         f"Ao conferir as notas fiscais de compra que vocês emitiram para {emp}, encontramos informações que impedem o aproveitamento do crédito de ICMS do Simples Nacional."]
    if f['divergentes']:
        t += ['', 'Nas notas abaixo, as informações complementares dizem que a nota permite o aproveitamento do crédito de ICMS, mas o código do ICMS informado na nota não permite o crédito:', _lista(f['divergentes'])]
    if f['incompletas']:
        t += ['', 'Nas notas abaixo, o código do ICMS permite o crédito, mas a nota não traz o valor ou a alíquota do crédito:', _lista(f['incompletas'])]
    t += ['', 'Pedimos que confiram essas notas e, se o crédito for devido, nos enviem a regularização conforme a regra fiscal aplicável. Se a nota não der direito ao crédito, pedimos que nos confirmem por escrito.',
          'Enquanto isso não for resolvido, não aproveitaremos o crédito dessas notas.', '', 'Ficamos à disposição para qualquer esclarecimento.', '', 'Atenciosamente,', assinatura or '']
    return '\n'.join(t).rstrip() + '\n'


def _cnpj(d):
    d = re.sub(r'\D', '', str(d or ''))
    return f'{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}' if len(d) == 14 else d


def todos_os_textos(res, assinatura=''):
    """Um arquivo só com a mensagem de cada fornecedor, separadas por uma linha."""
    partes = [texto_fornecedor(res, c, assinatura) for c in fornecedores_a_corrigir(res)]
    return ('\n' + '=' * 70 + '\n\n').join(p for p in partes if p)
