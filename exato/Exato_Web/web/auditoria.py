"""Auditoria Fiscal no Exato Web: confere o Excel do SAT com os XMLs guardados e gera o PDF do comparativo (o que o setor fiscal anexa na Acessórias).

Espelha o que o programa instalado faz em `_import_sat_audit` e `_finish_sat_audit` (V190) usando as mesmas rotinas de leitura, conferência, análise e PDF.
Cada auditoria fica numa pasta própria (`<dados>/auditorias/<AAAAMMDD_HHMMSS_CNPJ>/`) com o resumo, o PDF e uma cópia dos Excels do SAT."""
import json, os, threading, re, shutil, sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from . import auditoria_direcao, config, nucleo, pdf_auditoria

ID_RE = re.compile(r'^\d{8}_\d{6}_\d{14}$')
FAMILIAS = ('nfe', 'nfce')
MAX_ARQUIVO = 25 * 1024 * 1024
MAX_ARQUIVOS = 6


class AuditoriaErro(Exception):
    """Texto pronto para mostrar ao usuário."""


def pasta_auditorias(): p = config.DADOS / 'auditorias'; p.mkdir(parents=True, exist_ok=True); return p


def _d(x): return re.sub(r'\D', '', str(x or ''))


def _dec(x):
    try: return str(Decimal(str(x or 0)).quantize(Decimal('0.01')))
    except Exception: return '0.00'


def auditar(cnpj, arquivos, familias, data_ini, data_fim, enviado_por='', agora=None, progresso=None, movimento=''):
    """Roda a auditoria. `arquivos`: caminhos dos .xlsx do SAT; `familias`: ['nfe'] / ['nfce'] / ambos; datas 'AAAA-MM-DD'. Devolve o resumo gravado (com o `id`).
    `progresso(texto)` (opcional) conta em português em que etapa está (empresa com muitas notas leva minutos)."""
    core = nucleo.core(); auditoria_direcao.instalar(core); cnpj = _d(cnpj); avisar = progresso or (lambda t: None); movimento = movimento if movimento in ('entrada', 'saida') else ''          # '' = entrada e saída
    rotulo_mov = {'entrada': 'Entrada', 'saida': 'Saída'}.get(movimento, '')
    if len(cnpj) != 14 or not core._is_valid_cnpj(cnpj): raise AuditoriaErro('Escolha a empresa da auditoria.')
    selected = [f for f in FAMILIAS if f in set(familias or [])]
    if not selected: raise AuditoriaErro('Escolha NF-e, NFC-e ou os dois.')
    if not data_ini or not data_fim or data_ini > data_fim: raise AuditoriaErro('Informe o período da auditoria (a data inicial não pode ser maior que a final).')
    arquivos = [Path(a) for a in arquivos]
    if not arquivos: raise AuditoriaErro('Envie o Excel do SAT.')
    grouped = {f: [] for f in selected}; headers = {f: set() for f in selected}; file_family = {}
    avisar('Lendo o Excel do SAT...')
    for path in arquivos:
        try: parsed = core._xlsx_read_values(path)
        except Exception as exc: raise AuditoriaErro(f'Não consegui ler "{path.name}": {exc}')
        rows = parsed['rows']
        if not rows: raise AuditoriaErro(f'O arquivo "{path.name}" não tem documentos utilizáveis do SAT.')
        detectadas = {core._audit_row_detected_family(r) for r in rows if core._audit_row_detected_family(r)}
        if not detectadas: raise AuditoriaErro(f'Não consegui identificar com segurança o tipo de documento do arquivo "{path.name}".')
        if len(detectadas) > 1: raise AuditoriaErro(f'O arquivo "{path.name}" mistura tipos de documento. Separe os arquivos do SAT por tipo.')
        fam = next(iter(detectadas))
        if fam not in selected: raise AuditoriaErro(f'O arquivo "{path.name}" parece conter {core.SUPPORTED_FAMILIES.get(fam, fam)}, que não está escolhido nesta auditoria.')
        file_family[str(path)] = fam; grouped[fam].extend(rows); headers[fam].update(parsed['headers'])
    faltam = [core.SUPPORTED_FAMILIES[f] for f in selected if not grouped[f]]
    if faltam: raise AuditoriaErro('Nenhum documento foi encontrado no Excel para: ' + ', '.join(faltam) + '.')
    results = {}
    for fam in selected:
        avisar(f'Comparando {core.SUPPORTED_FAMILIES[fam]} do SAT com os XMLs do Exato... (com muitas notas isso leva alguns minutos)')
        vistos = set(); sat_rows = []
        for r in grouped[fam]:
            k = core._audit_key(r)
            if k in vistos: continue
            vistos.add(k); sat_rows.append(r)
        if movimento:          # só um lado: as notas do SAT do outro lado saem; as sem sentido no arquivo valem para o lado escolhido (assim os XMLs também são filtrados pelo mesmo lado)
            sat_rows = [dict(r, operacao=rotulo_mov) for r in sat_rows if core._normalize_audit_direction(r.get('operacao')) in (movimento, '')]
            if not sat_rows: raise AuditoriaErro(f'O Excel do SAT não tem notas de {rotulo_mov.lower()} ({core.SUPPORTED_FAMILIES[fam]}). Escolha o outro movimento ou envie o arquivo certo.')
        res = core.audit_sat_excel_against_xml(cnpj, sat_rows, data_ini, data_fim, family=fam)
        res['family'] = fam; res['family_label'] = core.SUPPORTED_FAMILIES[fam]; res['source_file'] = 'Excel SAT (enviado pelo site)'
        res['source_files'] = [p for p, f in file_family.items() if f == fam]; res['headers'] = sorted(headers[fam]); results[fam] = res
    avisar('Montando o resultado...')
    combined = core._combine_audit_results(results, selected, [str(a) for a in arquivos], data_ini, data_fim)
    nome = core.db_get_company_name(cnpj) or 'Empresa não identificada'
    try: core._audit_separar_cancelados(combined, cnpj)          # nota cancelada não é "sem correspondência"
    except Exception: pass
    combined['ai_analysis'] = core.analyze_audit_result(combined, nome, data_ini, data_fim); combined['movimento'] = movimento
    agora = agora or datetime.now(); aid = f"{agora.strftime('%Y%m%d_%H%M%S')}_{cnpj}"
    while (pasta_auditorias() / aid).exists():          # duas auditorias da mesma empresa no mesmo segundo nunca dividem a pasta (a segunda ganha o segundo seguinte)
        agora += timedelta(seconds=1); aid = f"{agora.strftime('%Y%m%d_%H%M%S')}_{cnpj}"
    pasta = pasta_auditorias() / aid; pasta.mkdir(parents=True, exist_ok=True)
    copias = []
    for i, a in enumerate(arquivos, 1):
        dest = pasta / f'SAT_{i}.xlsx'; shutil.copyfile(a, dest); copias.append(str(dest))
    combined['source_files'] = copias
    try: core._audit_history_save(combined, nome, cnpj, copias)
    except Exception: pass
    avisar('Gerando o PDF da auditoria...')
    pdf = pasta / f'Auditoria_Fiscal_{cnpj}_{agora.strftime("%Y%m%d")}.pdf'
    try: pdf_auditoria.gerar(core, combined, str(pdf), nome, cnpj, data_ini, data_fim, [Path(c).name for c in copias])          # visual novo
    except Exception:
        try: core.log_exception('Web: PDF novo da auditoria (usando o antigo)', sys.exc_info())
        except Exception: pass
        core.generate_audit_pdf(combined, str(pdf), nome, cnpj, data_ini, data_fim, [Path(c).name for c in copias])
    ai = combined.get('ai_analysis') or {}
    linhas = []
    for r in combined.get('display_rows') or []:
        linhas.append({'situacao': core._audit_status_label_for_row(r), 'numero': str(r.get('numero') or ''), 'data': str(r.get('data') or '')[:10], 'modelo': str(r.get('modelo') or ''),
                       'documento': str(r.get('situacao_doc') or ''), 'valor_sat': '' if r.get('valor_sat') is None else _dec(r.get('valor_sat')), 'valor_xml': '' if r.get('valor_xml') is None else _dec(r.get('valor_xml')),
                       'observacao': str(r.get('observacao') or ''), 'serie': str(r.get('serie') or ''), 'chave': str(r.get('chave') or ''), 'mov': {'entrada': 'Entrada', 'saida': 'Saída'}.get(core._normalize_audit_direction(r.get('direction') or r.get('operacao') or r.get('direcao') or ''), '')})
    ab = nucleo.modulo('exato_auditoria_busca'); faltantes = ab.faltantes(combined.get('display_rows') or [], selected[0] if len(selected) == 1 else '')
    resumo = {'id': aid, 'cnpj': cnpj, 'empresa': nome, 'periodo': [data_ini, data_fim], 'tipos': selected, 'criada_em': agora.isoformat(timespec='seconds'), 'por': enviado_por,
              'status': ai.get('status', ''), 'titulo': ai.get('title', ''), 'mensagem': ai.get('message', ''), 'conciliados': len(combined.get('matched') or []),
              'sem_xml': len(combined.get('sat_only') or []), 'so_xml': len(combined.get('xml_only') or []), 'canceladas': len(combined.get('cancelled_xml') or []),
              'divergencias': sum(1 for r in combined.get('audit_rows') or [] if r.get('status') == 'Divergência'), 'sat_total': _dec(combined.get('sat_total')),
              'valor_conciliado': _dec(combined.get('matched_xml_total')), 'pdf': pdf.name, 'faltantes': faltantes, 'busca': None, 'movimento': movimento, 'linhas': linhas}
    avisar('Guardando o resultado...')
    _gravar(pasta, resumo)
    return resumo


def _escrever_atomico(caminho, texto):
    """Grava num arquivo temporário e troca de uma vez: quem está lendo nunca pega o arquivo vazio ou pela metade."""
    caminho = Path(caminho); tmp = caminho.with_name(caminho.name + '.tmp'); tmp.write_text(texto, encoding='utf-8'); os.replace(tmp, caminho)


def _gravar(pasta, resumo):
    """Grava o resumo completo (com as linhas) e uma versão LEVE (sem as linhas) para a lista de auditorias abrir rápido mesmo com empresas de milhares de notas. Gravação atômica."""
    pasta = Path(pasta)
    _escrever_atomico(pasta / 'resumo.json', json.dumps(resumo, ensure_ascii=False, indent=1))
    leve = {k: v for k, v in resumo.items() if k != 'linhas'}; leve['linhas_total'] = len(resumo.get('linhas') or [])
    _escrever_atomico(pasta / 'resumo_leve.json', json.dumps(leve, ensure_ascii=False))


def ler_leve(aid):
    """Resumo SEM as linhas (rápido). Auditorias antigas ganham o arquivo leve na primeira vez que aparecem na lista."""
    if not ID_RE.match(str(aid or '')): return None
    pasta = pasta_auditorias() / aid
    try: return json.loads((pasta / 'resumo_leve.json').read_text(encoding='utf-8'))
    except Exception: pass
    r = ler(aid)
    if not r: return None
    try: _gravar(pasta, r)
    except OSError: pass
    return {k: v for k, v in r.items() if k != 'linhas'}


def ler(aid):
    """Resumo de uma auditoria já feita (None se o id não existe ou não é válido)."""
    if not ID_RE.match(str(aid or '')): return None
    arq = pasta_auditorias() / aid / 'resumo.json'
    try: return json.loads(arq.read_text(encoding='utf-8'))
    except Exception: return None


_trava_leves = threading.Lock(); _construindo = {'ativo': False}


def _construir_leves(ids):
    """Em segundo plano: cria o resumo leve das auditorias antigas (ler o arquivo inteiro de cada uma, com milhares de linhas, é lento e NÃO pode segurar a tela)."""
    try:
        for aid in ids:
            try: ler_leve(aid)
            except Exception: pass
    finally: _construindo['ativo'] = False


def historico(limite=100, cnpj='', esperar_leves=False):
    """As auditorias mais recentes primeiro (sem as linhas, para a lista ficar leve). Auditoria antiga ainda sem resumo leve aparece como "carregando" e é preparada em segundo plano
    (a tela abre na hora; na próxima abertura já está tudo certo). `esperar_leves=True` (testes) prepara antes de devolver."""
    out = []; faltam = []
    for p in sorted(pasta_auditorias().iterdir(), reverse=True):
        if not p.is_dir() or not ID_RE.match(p.name): continue
        if (p / 'resumo_leve.json').exists(): r = ler_leve(p.name)
        elif esperar_leves: r = ler_leve(p.name)
        else:
            faltam.append(p.name); partes = p.name.split('_'); c = partes[-1] if partes else ''
            if cnpj and c != _d(cnpj): continue
            d, h = (partes[0], partes[1]) if len(partes) >= 3 else ('', '')
            r = {'id': p.name, 'cnpj': c, 'empresa': 'Carregando os detalhes...', 'por': '', 'periodo': ['', ''], 'status': '', 'sem_xml': '', 'carregando': True,
                 'criada_em': f'{d[:4]}-{d[4:6]}-{d[6:8]}T{h[:2]}:{h[2:4]}:{h[4:6]}' if len(d) == 8 and len(h) == 6 else ''}
        if not r or (cnpj and r.get('cnpj') != _d(cnpj)): continue
        out.append({k: v for k, v in r.items() if k != 'linhas'})
        if len(out) >= limite: break
    if faltam:
        with _trava_leves:
            if not _construindo['ativo']:
                _construindo['ativo'] = True; threading.Thread(target=_construir_leves, args=(faltam,), daemon=True, name='auditorias-leves').start()
    return out


def caminho_pdf(aid):
    r = ler(aid)
    if not r: return None
    p = pasta_auditorias() / aid / r['pdf']
    return p if p.exists() else None


def atualizar(aid, **campos):
    """Acrescenta campos ao resumo de uma auditoria (ex.: o resultado da busca dos XMLs que faltam)."""
    r = ler(aid)
    if not r: return None
    r.update(campos); _gravar(pasta_auditorias() / aid, r); return r


def excels_guardados(aid):
    return sorted((pasta_auditorias() / aid).glob('SAT_*.xlsx')) if ler(aid) else []
