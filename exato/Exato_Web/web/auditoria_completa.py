"""Auditoria completa: SAT > Domínio > XML. Cada nota é conferida nas TRÊS fontes de uma vez:
  SAT      o Excel do SAT (o que a Fazenda tem autorizado);
  Domínio  o PDF "Acompanhamento de saídas/entradas" (o que foi lançado);
  XML      o que o Exato guarda.
Usa as duas auditorias que já existem (SAT x XML e Domínio x XML), que continuam aparecendo nas suas listas, e junta o resultado numa tabela só, nota a nota (número + série + sentido).
Só lê; nunca altera nota."""
import json, re, secrets
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from . import auditoria as aud, auditoria_dominio as add, config, dominio_pdf as dpdf, nucleo

SITUACOES = ('Tudo certo', 'Valor diferente', 'Não lançada na Domínio', 'Lançada sem XML', 'Só no SAT', 'Lançada, mas não está no SAT', 'Lançada, mas cancelada', 'Só o XML')
ATENCAO = SITUACOES[1:]
EXPLICA = {
    'Tudo certo': 'A nota está no SAT, lançada na Domínio e com XML no Exato, com o mesmo valor.',
    'Valor diferente': 'A nota está nas três fontes, mas o valor não é o mesmo em todas.',
    'Não lançada na Domínio': 'A nota está no SAT e o Exato tem o XML, mas ela não foi lançada na Domínio: lançar.',
    'Lançada sem XML': 'A nota está lançada na Domínio (e no SAT), mas o Exato não tem o XML: buscar o XML.',
    'Só no SAT': 'A nota está só no SAT: falta o XML no Exato e falta lançar na Domínio.',
    'Lançada, mas não está no SAT': 'A nota está lançada na Domínio, mas o SAT não a traz como autorizada: pode estar cancelada ou ser erro de digitação.',
    'Lançada, mas cancelada': 'A nota foi cancelada e continua lançada na Domínio.',
    'Só o XML': 'O Exato tem o XML, mas a nota não está no SAT nem na Domínio.'}
TOLERANCIA = Decimal('0.01')


class AuditoriaCompletaErro(Exception):
    """Erro com texto pronto para mostrar à pessoa."""


def pasta(): p = config.DADOS / 'auditorias_completas'; p.mkdir(parents=True, exist_ok=True); return p


def _d(x): return re.sub(r'\D', '', str(x or ''))


def _dec(x):
    try: return Decimal(str(x)) if str(x or '').strip() != '' else None
    except Exception: return None


def _k(numero, serie): return (str(numero or '').strip().lstrip('0') or '0', str(serie or '').strip().lstrip('0') or '0')


def _mov(x):
    t = str(x or '').strip().casefold()
    return 'Entrada' if t.startswith('ent') else 'Saída' if t.startswith('sa') else ''


def unir(linhas_sat, linhas_dom):
    """Junta as linhas da auditoria SAT x XML e da auditoria Domínio x XML numa tabela só. Cada item sai com o que cada fonte diz (presença e valor)."""
    notas = {}
    def pegar(mov, k):
        return notas.setdefault((mov, k), {'mov': mov, 'numero': k[0], 'serie': k[1], 'sat': False, 'dom': False, 'xml': False, 'valor_sat': None, 'valor_dom': None, 'valor_xml': None,
                                           'data': '', 'chave': '', 'cancelada': False, 'cliente': '', 'obs': []})
    for l in linhas_sat:
        mov = _mov(l.get('mov')) or '?'; n = pegar(mov, _k(l.get('numero'), l.get('serie')))
        if str(l.get('situacao')) == 'Cancelada': n['cancelada'] = True
        if _dec(l.get('valor_sat')) is not None: n['sat'] = True; n['valor_sat'] = _dec(l.get('valor_sat'))
        if _dec(l.get('valor_xml')) is not None: n['xml'] = True; n['valor_xml'] = _dec(l.get('valor_xml'))
        n['data'] = n['data'] or str(l.get('data') or '')[:10]; n['chave'] = n['chave'] or str(l.get('chave') or '')
    for l in linhas_dom:
        sit = l.get('situacao'); mov = _mov(l.get('mov')) or '?'
        if sit == 'Outro tipo de nota': continue          # nota de outro tipo (ex.: NF-e num relatório de NFC-e): fora desta auditoria
        # nota sem sentido no SAT: encontra a mesma nota em qualquer sentido
        k = _k(l.get('numero'), l.get('serie')); alvo = notas.get((mov, k)) or notas.get(('?', k)) or pegar(mov, k)
        if sit != 'XML não lançado':
            alvo['dom'] = True; alvo['valor_dom'] = _dec(l.get('valor_dominio')); alvo['cliente'] = l.get('cliente') or ''; alvo['data'] = alvo['data'] or str(l.get('data_dominio') or '')[:10]
        if _dec(l.get('valor_xml')) is not None and not alvo['xml']: alvo['xml'] = True; alvo['valor_xml'] = _dec(l.get('valor_xml'))
        alvo['chave'] = alvo['chave'] or str(l.get('chave') or '')
        if sit == 'Lançada, mas cancelada': alvo['cancelada'] = True
        if not alvo['data']: alvo['data'] = str(l.get('data_xml') or '')[:10]
    saida = []
    for n in notas.values():
        vs = [v for v in (n['valor_sat'], n['valor_dom'], n['valor_xml']) if v is not None]
        difere = len(vs) > 1 and (max(vs) - min(vs)) > TOLERANCIA
        if n['dom'] and n['cancelada']: sit = 'Lançada, mas cancelada'
        elif n['cancelada'] and not n['dom']: continue          # cancelada e não lançada: está certo
        elif n['sat'] and n['dom'] and n['xml']: sit = 'Valor diferente' if difere else 'Tudo certo'
        elif n['dom'] and n['xml'] and not n['sat']: sit = 'Lançada, mas não está no SAT'
        elif n['dom'] and not n['xml']: sit = 'Lançada sem XML' if n['sat'] else 'Lançada, mas não está no SAT'
        elif n['sat'] and n['xml'] and not n['dom']: sit = 'Valor diferente' if difere else 'Não lançada na Domínio'
        elif n['sat'] and not n['dom'] and not n['xml']: sit = 'Só no SAT'
        elif n['xml'] and not n['sat'] and not n['dom']: sit = 'Só o XML'
        else: continue
        if sit == 'Valor diferente': n['obs'].append(f"SAT {n['valor_sat'] if n['valor_sat'] is not None else '—'} • Domínio {n['valor_dom'] if n['valor_dom'] is not None else '—'} • XML {n['valor_xml'] if n['valor_xml'] is not None else '—'}")
        saida.append({'situacao': sit, 'mov': '' if n['mov'] == '?' else n['mov'], 'numero': n['numero'], 'serie': n['serie'], 'data': n['data'], 'sat': n['sat'], 'dom': n['dom'], 'xml': n['xml'],
                      'valor_sat': '' if n['valor_sat'] is None else str(n['valor_sat']), 'valor_dom': '' if n['valor_dom'] is None else str(n['valor_dom']), 'valor_xml': '' if n['valor_xml'] is None else str(n['valor_xml']),
                      'chave': n['chave'], 'cliente': n['cliente'], 'observacao': ' • '.join(n['obs']) or EXPLICA[sit]})
    ordem = {s: i for i, s in enumerate(SITUACOES)}
    saida.sort(key=lambda l: (ordem[l['situacao']], l['mov'], int(l['numero']) if l['numero'].isdigit() else 0))
    return saida


def auditar(cnpj, excels, pdfs, familias, data_ini, data_fim, enviado_por='', progresso=None, agora=None):
    """Roda SAT x XML e Domínio x XML e junta. Devolve o resultado gravado (com o `id`)."""
    core = nucleo.core(); cnpj = _d(cnpj); avisar = progresso or (lambda t: None)
    if len(cnpj) != 14 or not core._is_valid_cnpj(cnpj): raise AuditoriaCompletaErro('Escolha a empresa.')
    if not excels: raise AuditoriaCompletaErro('Envie o Excel do SAT.')
    if not pdfs: raise AuditoriaCompletaErro('Anexe o PDF da Domínio.')
    tipos_pdf = set()
    for p in pdfs:
        try: rel = dpdf.ler_texto(dpdf.texto_do_pdf(p))
        except dpdf.PdfErro as e: raise AuditoriaCompletaErro(f'"{Path(p).name}": {e}')
        if rel['cnpj'] and rel['cnpj'] != cnpj: raise AuditoriaCompletaErro(f'O PDF "{Path(p).name}" é de outra empresa (CNPJ {core._format_cnpj(rel["cnpj"])}).')
        if (rel['periodo'][0], rel['periodo'][1]) != (data_ini, data_fim):
            br = lambda d: f'{d[8:]}/{d[5:7]}/{d[:4]}'
            raise AuditoriaCompletaErro(f'O período do PDF "{Path(p).name}" ({br(rel["periodo"][0])} a {br(rel["periodo"][1])}) é diferente do período escolhido ({br(data_ini)} a {br(data_fim)}). Use o mesmo período nas duas fontes.')
        tipos_pdf.add(rel['tipo'])
    movimento = 'saida' if tipos_pdf == {'saida'} else 'entrada' if tipos_pdf == {'entrada'} else ''          # só compara o lado que a Domínio trouxe
    try:
        avisar('1 de 2: conferindo o SAT com os XMLs do Exato...')
        r_sat = aud.auditar(cnpj, excels, familias, data_ini, data_fim, enviado_por, progresso=progresso, movimento=movimento)
    except aud.AuditoriaErro as e: raise AuditoriaCompletaErro(str(e))
    try:
        avisar('2 de 2: conferindo a Domínio com os XMLs do Exato...')
        r_dom = add.auditar(cnpj, pdfs, familias, enviado_por, progresso=progresso)
    except add.AuditoriaDominioErro as e: raise AuditoriaCompletaErro(str(e))
    avisar('Juntando as três fontes...')
    linhas = unir(aud.ler(r_sat['id'])['linhas'], r_dom['linhas'])
    contagem = {s: sum(1 for l in linhas if l['situacao'] == s) for s in SITUACOES}
    agora = agora or datetime.now(); aid = f"{agora.strftime('%Y%m%d_%H%M%S')}_{cnpj}"
    while (pasta() / f'{aid}.json').exists(): aid += 'x'
    res = {'id': aid, 'cnpj': cnpj, 'empresa': core.db_get_company_name(cnpj) or cnpj, 'criada_em': agora.isoformat(timespec='seconds'), 'por': enviado_por, 'familias': list(familias), 'periodo': [data_ini, data_fim],
           'movimento': movimento, 'sat_id': r_sat['id'], 'dominio_id': r_dom['id'], 'avisos': list(r_dom.get('avisos') or []), 'contagem': contagem, 'linhas': linhas,
           'status': 'conforme' if not any(contagem[s] for s in ATENCAO) else 'divergencia'}
    try: from . import pdf_auditoria_completa; pdf_auditoria_completa.gerar(res, pasta() / f'{aid}.pdf', core)
    except Exception:
        try: core.log_exception('Web: PDF da auditoria completa', __import__('sys').exc_info())
        except Exception: pass
    (pasta() / f'{aid}.json').write_text(json.dumps(res, ensure_ascii=False), encoding='utf-8'); return res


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
        out.append({k: r.get(k) for k in ('id', 'cnpj', 'empresa', 'criada_em', 'por', 'contagem', 'status', 'periodo', 'movimento')})
        if len(out) >= limite: break
    return out


def chaves(res, situacao):
    return sorted({l['chave'] for l in res.get('linhas', []) if l['situacao'] == situacao and l.get('chave')})
