"""Auditoria com a Domínio: compara as notas LANÇADAS (relatório "Acompanhamento de saídas/entradas" em PDF) com os XMLs que o Exato guarda.

Para cada relatório (entrada ou saída) o resultado separa:
  Conferida            a nota está nos dois lados, com o mesmo valor e a mesma data;
  Valor diferente      lançada com valor diferente do XML;
  Data diferente       lançada com data diferente do XML (ou o XML é de fora do período do relatório);
  Lançada sem XML      a Domínio tem a nota e o Exato não tem o XML;
  XML não lançado      o Exato tem o XML (autorizado, do período e do sentido) e a Domínio não tem a nota: nota esquecida;
  Lançada, mas cancelada   a nota está lançada, mas o Exato sabe que foi cancelada;
  Outro tipo de nota   o relatório da Domínio traz juntas notas de vários tipos (NF-e, NFC-e...); a nota de outro tipo não faz parte desta auditoria e NÃO é divergência.
Só lê o banco e o PDF; nunca altera nota. O PDF enviado não é guardado (só os números lidos)."""
import json, re, secrets, sqlite3, shutil, tempfile
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from . import auditoria_direcao, config, dominio_pdf as dpdf, nucleo

FAMILIAS = ('nfe', 'nfce')
SITUACOES = ('Conferida', 'Valor diferente', 'Data diferente', 'Lançada sem XML', 'XML não lançado', 'Lançada, mas cancelada', 'Outro tipo de nota')          # 'Outro tipo de nota' NÃO é divergência
ATENCAO = ('Valor diferente', 'Data diferente', 'Lançada sem XML', 'XML não lançado', 'Lançada, mas cancelada')
ROTULO_MOV = {'saida': 'Saída', 'entrada': 'Entrada'}
TOLERANCIA = Decimal('0.01')


class AuditoriaDominioErro(Exception):
    """Erro com texto pronto para mostrar à pessoa."""


def pasta(): p = config.DADOS / 'auditorias_dominio'; p.mkdir(parents=True, exist_ok=True); return p


def _d(x): return re.sub(r'\D', '', str(x or ''))


def _dec(x):
    try: return Decimal(str(x if x not in (None, '') else 0))
    except Exception: return Decimal('0')


def _chave(numero, serie): return (str(numero or '').strip().lstrip('0') or '0', str(serie or '').strip().lstrip('0') or '0')


def comparar(rel, xml_rows, fora_do_periodo=None, outro_tipo=None):
    """`rel`: relatório lido (dominio_pdf.ler_texto). `xml_rows`: linhas do Exato do mesmo sentido e período ([{numero, serie, data, valor, chave, status}]).
    `fora_do_periodo(numero, serie)` -> linha do Exato fora do período (ou None). `outro_tipo(numero, serie)` -> nome do outro tipo de nota que o Exato tem com este número e série (ou None).
    A Domínio mistura os tipos no mesmo relatório (NF-e e NFC-e são todas "saídas"): nota cujo código de ESPÉCIE nunca aparece nas notas que bateram com o tipo auditado é de OUTRO tipo, não divergência.
    Devolve a lista de linhas do resultado."""
    mov = ROTULO_MOV[rel['tipo']]; linhas = []; por_chave = {}
    for r in xml_rows: por_chave.setdefault(_chave(r.get('numero'), r.get('serie')), []).append(r)
    usados = set(); casadas = set(); pendentes = []          # casadas: códigos de espécie das notas que bateram com o tipo auditado
    for n in rel['notas']:
        k = (n['numero'], n['serie']); base = {'mov': mov, 'numero': n['numero'], 'serie': n['serie'], 'data_dominio': n['emissao'] or n['data'], 'valor_dominio': str(n['valor']), 'cliente': n['cliente'], 'especie': n['especie'], 'chave': '', 'data_xml': '', 'valor_xml': '', 'observacao': ''}
        cands = por_chave.get(k) or []
        x = None
        if cands:
            x = min(cands, key=lambda r: (abs(_dec(r.get('valor')) - n['valor']), 0 if str(r.get('data'))[:10] == (n['emissao'] or n['data']) else 1)); usados.add(id(x))
        else:
            x = fora_do_periodo(n['numero'], n['serie']) if fora_do_periodo else None
        if x is None: pendentes.append((n, base)); continue
        casadas.add(n['especie'])
        base.update(chave=str(x.get('chave') or ''), data_xml=str(x.get('data') or '')[:10], valor_xml=str(_dec(x.get('valor'))))
        fora = id(x) not in usados
        if str(x.get('status') or '').lower().startswith('cancel'): linhas.append(dict(base, situacao='Lançada, mas cancelada', observacao='Esta nota está cancelada, mas continua lançada na Domínio.')); continue
        if abs(_dec(x.get('valor')) - n['valor']) > TOLERANCIA: linhas.append(dict(base, situacao='Valor diferente', observacao=f"Lançada com R$ {n['valor']:.2f}; o XML diz R$ {_dec(x.get('valor')):.2f}.")); continue
        if fora or str(x.get('data') or '')[:10] != (n['emissao'] or n['data']):
            linhas.append(dict(base, situacao='Data diferente', observacao=('O XML é de fora do período do relatório (' + str(x.get('data') or '')[:10] + ').') if fora else 'A data lançada é diferente da data do XML.')); continue
        linhas.append(dict(base, situacao='Conferida', observacao=''))
    for n, base in pendentes:
        if casadas and n['especie'] not in casadas:
            linhas.append(dict(base, situacao='Outro tipo de nota', observacao=f"Nota de outro tipo (espécie {n['especie']} na Domínio), que não faz parte desta auditoria. Não é divergência.")); continue
        nome = outro_tipo(n['numero'], n['serie']) if (outro_tipo and not casadas) else None
        if nome: linhas.append(dict(base, situacao='Outro tipo de nota', observacao=f'Esta nota é {nome} (o Exato a tem nesse tipo), que não faz parte desta auditoria. Não é divergência.')); continue
        linhas.append(dict(base, situacao='Lançada sem XML', observacao='A Domínio tem esta nota lançada, mas o Exato não tem o XML dela.'))
    for r in xml_rows:
        if id(r) in usados: continue
        if str(r.get('status') or '').lower().startswith('cancel'): continue          # cancelada e não lançada: está certo
        linhas.append({'mov': mov, 'numero': str(r.get('numero') or ''), 'serie': str(r.get('serie') or ''), 'data_dominio': '', 'valor_dominio': '', 'cliente': '', 'chave': str(r.get('chave') or ''),
                       'data_xml': str(r.get('data') or '')[:10], 'valor_xml': str(_dec(r.get('valor'))), 'situacao': 'XML não lançado', 'observacao': 'O Exato tem o XML desta nota, mas ela não está no relatório da Domínio: pode estar esquecida.'})
    ordem = {s: i for i, s in enumerate(SITUACOES)}
    linhas.sort(key=lambda l: (ordem.get(l['situacao'], 9), l['mov'], int(l['numero'] or 0) if str(l['numero']).isdigit() else 0))
    return linhas


def auditar(cnpj, pdfs, familias, enviado_por='', progresso=None, agora=None):
    """`pdfs`: caminhos de 1 ou 2 PDFs (um de entradas e/ou um de saídas). Devolve o resultado gravado (com o `id`)."""
    core = nucleo.core(); auditoria_direcao.instalar(core); cnpj = _d(cnpj); avisar = progresso or (lambda t: None)
    if len(cnpj) != 14 or not core._is_valid_cnpj(cnpj): raise AuditoriaDominioErro('Escolha a empresa.')
    familias = [f for f in FAMILIAS if f in set(familias or [])]
    if not familias: raise AuditoriaDominioErro('Escolha NF-e, NFC-e ou os dois.')
    pdfs = [Path(p) for p in pdfs]
    if not pdfs: raise AuditoriaDominioErro('Anexe o PDF do relatório da Domínio.')
    if len(pdfs) > 2: raise AuditoriaDominioErro('Anexe no máximo 2 PDFs: um de entradas e um de saídas.')
    rels = []; avisos = []
    for p in pdfs:
        avisar(f'Lendo o PDF "{p.name}"...')
        try: paginas = dpdf.texto_do_pdf(p); rel = dpdf.ler_texto(paginas)
        except dpdf.PdfErro as e: raise AuditoriaDominioErro(f'"{p.name}": {e}')
        if rel['cnpj'] and rel['cnpj'] != cnpj:
            raise AuditoriaDominioErro(f'O PDF "{p.name}" é da empresa de CNPJ {core._format_cnpj(rel["cnpj"])}, mas você escolheu {core._format_cnpj(cnpj)}.')
        if not rel['periodo'][0] or not rel['periodo'][1]: raise AuditoriaDominioErro(f'Não consegui ler o período do PDF "{p.name}".')
        total_pdf = dpdf.total_do_relatorio(paginas); rel['total_pdf'] = total_pdf; rel['arquivo'] = p.name
        if total_pdf is not None and abs(total_pdf - rel['total_contabil']) > TOLERANCIA: avisos.append(f'No PDF "{p.name}", a soma das notas lidas (R$ {rel["total_contabil"]:.2f}) é diferente do total impresso pela Domínio (R$ {total_pdf:.2f}). Alguma linha pode não ter sido lida.')
        rels.append(rel)
    if len({r['tipo'] for r in rels}) < len(rels): raise AuditoriaDominioErro('Os dois PDFs são do mesmo tipo. Anexe um de entradas e um de saídas.')
    linhas = []; resumo_rel = []
    con = sqlite3.connect(str(core.DB_PATH), timeout=30)
    try:
        for rel in rels:
            de, ate = rel['periodo']; sentido = rel['tipo']; xml_rows = []
            for fam in familias:
                avisar(f'Lendo os XMLs de {core.SUPPORTED_FAMILIES.get(fam, fam)} do Exato ({ROTULO_MOV[sentido].lower()})...')
                xml_rows += [r for r in core._audit_xml_rows(cnpj, de, ate, fam) if core._normalize_audit_direction(r.get('direcao')) == sentido]
            def fora(numero, serie, fams=tuple(familias), sentido=sentido):
                for f in fams:
                    for chave, st, ds, vl, ymd in con.execute("SELECT access_key, status, direction, value, substr(issued_at,1,10) FROM documents WHERE cnpj=? AND family=? AND number=? AND series=? AND COALESCE(status,'')<>'Evento' LIMIT 3",
                                                              (cnpj, f, numero, serie)):
                        return {'chave': chave, 'status': st, 'valor': vl, 'data': ymd, 'numero': numero, 'serie': serie}
                return None
            def outro(numero, serie, fams=tuple(familias)):
                marcas = ','.join('?' * len(fams))
                for (f,) in con.execute(f"SELECT DISTINCT family FROM documents WHERE cnpj=? AND number=? AND series=? AND COALESCE(status,'')<>'Evento' AND family NOT IN ({marcas}) LIMIT 1", (cnpj, numero, serie) + tuple(fams)):
                    return {'nfe': 'NF-e', 'nfce': 'NFC-e', 'cte': 'CT-e', 'nfse': 'NFS-e'}.get(f, f.upper())
                return None
            avisar('Comparando...'); parte = comparar(rel, xml_rows, fora, outro); linhas += parte
            resumo_rel.append({'tipo': sentido, 'arquivo': rel['arquivo'], 'periodo': list(rel['periodo']), 'paginas': rel['paginas'], 'notas': len(rel['notas']), 'total_pdf': str(rel['total_contabil']),
                               'xml_no_periodo': len(xml_rows), 'familias': familias})
    finally: con.close()
    contagem = {s: sum(1 for l in linhas if l['situacao'] == s) for s in SITUACOES}
    valores = {s: str(sum((_dec(l['valor_dominio'] if l['valor_dominio'] != '' else l['valor_xml']) for l in linhas if l['situacao'] == s), Decimal('0'))) for s in SITUACOES}
    agora = agora or datetime.now(); aid = f"{agora.strftime('%Y%m%d_%H%M%S')}_{cnpj}"
    while (pasta() / f'{aid}.json').exists(): aid += 'x'
    nome = core.db_get_company_name(cnpj) or cnpj
    res = {'id': aid, 'cnpj': cnpj, 'empresa': nome, 'criada_em': agora.isoformat(timespec='seconds'), 'por': enviado_por, 'familias': familias, 'relatorios': resumo_rel, 'contagem': contagem, 'valores': valores,
           'avisos': avisos, 'linhas': linhas, 'status': 'conforme' if not any(contagem[s] for s in ATENCAO) else 'divergencia'}
    avisar('Montando o PDF do comparativo...')
    try: from . import pdf_auditoria_dominio; pdf_auditoria_dominio.gerar(res, pasta() / f'{aid}.pdf', core)
    except Exception:
        try: core.log_exception('Web: PDF da auditoria com a Domínio', __import__('sys').exc_info())
        except Exception: pass
    (pasta() / f'{aid}.json').write_text(json.dumps(res, ensure_ascii=False), encoding='utf-8')
    return res


def ler(aid):
    if not re.fullmatch(r'\d{8}_\d{6}_\d{14}x*', str(aid or '')): return None
    try: return json.loads((pasta() / f'{aid}.json').read_text(encoding='utf-8'))
    except Exception: return None


def caminho_pdf(aid):
    if not ler(aid): return None
    p = pasta() / f'{aid}.pdf'; return p if p.exists() else None


def historico(limite=15, cnpj=''):
    out = []
    for a in sorted(pasta().glob('*.json'), key=lambda p: p.name, reverse=True):
        if not re.fullmatch(r'\d{8}_\d{6}_\d{14}x*', a.stem): continue
        try: r = json.loads(a.read_text(encoding='utf-8'))
        except Exception: continue
        if cnpj and r.get('cnpj') != cnpj: continue
        out.append({k: r.get(k) for k in ('id', 'cnpj', 'empresa', 'criada_em', 'por', 'contagem', 'valores', 'status', 'relatorios')})
        if len(out) >= limite: break
    return out


def chaves_nao_lancadas(res):
    return sorted({l['chave'] for l in res.get('linhas', []) if l['situacao'] == 'XML não lançado' and l.get('chave')})
