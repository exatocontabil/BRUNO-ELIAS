"""Leitura do relatório "Acompanhamento de saídas / entradas" da Domínio, em PDF (só o texto do PDF; nada de imagem, nada é gravado).

O relatório traz uma linha por nota lançada: código do lançamento, data, número, série, espécie, cliente/fornecedor, CFOP, UF, valor contábil e os impostos. Nota com mais de uma
alíquota ganha linhas de continuação (só os impostos). A leitura é feita por texto (PDF gerado pelo sistema); PDF escaneado (foto) não tem texto e é recusado com aviso."""
import re
from decimal import Decimal

_DATA = r'\d{2}/\d{2}/\d{4}'
_VAL = r'-?[\d.]+,\d{2}'
# [marca] código data [data de emissão] nota série espécie [código] nome ... CFOP AC UF valor-contábil tipo base alíquota valor isentas outras
_LINHA = re.compile(rf'^(?:\d\s+)?(\d+)\s+({_DATA})(?:\s+({_DATA}))?\s+(\d+)\s+(\S+)\s+(\S+)\s+(?:(\d+)\s+)?(.*?)\s*(\d?-?\d{{2,3}})\s+(\d+)\s+([A-Z]{{2}})\s+({_VAL})\s+(\S+)\s+({_VAL})\s+({_VAL})\s+({_VAL})\s+({_VAL})\s+({_VAL})$')
_CONTINUACAO = re.compile(rf'^(?:\d\s+)?(\S+)\s+({_VAL})\s+({_VAL})\s+({_VAL})\s+({_VAL})\s+({_VAL})$')
_TOTAL = re.compile(rf'^({_VAL})\s+(\S+)\s+({_VAL})\s+({_VAL})\s+({_VAL})\s+({_VAL})$')


class PdfErro(Exception):
    """Erro com texto pronto para mostrar à pessoa."""


def _dec(x):
    try: return Decimal(str(x).replace('.', '').replace(',', '.'))
    except Exception: return Decimal('0')


def _data_iso(d):
    return f'{d[6:10]}-{d[3:5]}-{d[0:2]}' if d and re.fullmatch(_DATA, d) else ''


def texto_do_pdf(caminho):
    """Texto de cada página do PDF (uma linha por linha do relatório)."""
    try: import pypdfium2 as pdfium
    except ImportError: raise PdfErro('O Exato não consegue ler PDF neste computador. Peça ajuda a quem cuida do site.')
    try: pdf = pdfium.PdfDocument(str(caminho))
    except Exception: raise PdfErro('Não consegui abrir o PDF. Ele pode estar danificado ou protegido por senha.')
    paginas = []
    try:
        for i in range(len(pdf)):
            tp = pdf[i].get_textpage()
            try: paginas.append(tp.get_text_range())
            finally: tp.close()
    finally: pdf.close()
    return paginas


def ler_texto(paginas):
    """Interpreta o texto das páginas. Devolve {'tipo': 'saida'|'entrada', 'cnpj', 'periodo': (ini, fim) em AAAA-MM-DD, 'notas': [...], 'total_contabil', 'paginas'}.
    Cada nota: codigo, data, emissao, numero, serie, especie, cliente, cfop, uf, valor (contábil), icms_base, icms_valor, linhas (quantas linhas do PDF), pagina."""
    todo = '\n'.join(paginas)
    if len(todo.strip()) < 50: raise PdfErro('Este PDF não tem texto (parece escaneado ou foto). Gere o relatório direto no sistema da Domínio e salve em PDF.')
    cab = '\n'.join(paginas[:1])
    up = cab.upper()
    tipo = 'saida' if re.search(r'ACOMPANHAMENTO DE SA[IÍ]DAS', up) else 'entrada' if re.search(r'ACOMPANHAMENTO DE ENTRADAS', up) else ''
    if not tipo: raise PdfErro('Não reconheci o relatório. Use o "Acompanhamento de saídas" ou o "Acompanhamento de entradas" da Domínio.')
    m = re.search(r'(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})', cab); cnpj = re.sub(r'\D', '', m.group(1)) if m else ''
    p = re.search(rf'({_DATA})\s+até\s+({_DATA})', cab); periodo = (_data_iso(p.group(1)), _data_iso(p.group(2))) if p else ('', '')
    notas = {}; ordem = []; ultimo = None; total = Decimal('0'); n_pag = len(paginas)
    for pg, texto in enumerate(paginas, 1):
        for bruta in re.split(r'[\r\n]+', texto):
            linha = re.sub(r'\s+', ' ', bruta).strip()
            if not linha: continue
            m = _LINHA.match(linha)
            if m:
                cod, d1, d2, nota, serie, especie, cod_cli, nome, cfop, ac, uf, valor, tipo_imp, base, aliq, v_imp, isentas, outras = m.groups()
                chave = (str(int(nota)), serie.lstrip('0') or '0')
                n = notas.get(chave)
                if n is None:
                    n = notas[chave] = {'codigo': cod, 'data': _data_iso(d1), 'emissao': _data_iso(d2) or _data_iso(d1), 'numero': chave[0], 'serie': chave[1], 'especie': especie, 'cliente': nome.strip(), 'cfop': cfop, 'uf': uf,
                                        'valor': Decimal('0'), 'icms_base': Decimal('0'), 'icms_valor': Decimal('0'), 'linhas': 0, 'pagina': pg}; ordem.append(chave)
                n['valor'] += _dec(valor); n['icms_base'] += _dec(base); n['icms_valor'] += _dec(v_imp); n['linhas'] += 1; ultimo = n; total += _dec(valor)
                continue
            c = _CONTINUACAO.match(linha)
            if c and ultimo is not None and c.group(1).upper() in ('ICMS', 'IPI', 'ISS'):
                ultimo['icms_base'] += _dec(c.group(2)); ultimo['icms_valor'] += _dec(c.group(4)); ultimo['linhas'] += 1
    if not notas: raise PdfErro('Não encontrei nenhuma nota neste PDF. Confira se é o relatório "Acompanhamento" da Domínio, com as colunas padrão.')
    return {'tipo': tipo, 'cnpj': cnpj, 'periodo': periodo, 'notas': [notas[k] for k in ordem], 'total_contabil': total, 'paginas': n_pag}


def ler_pdf(caminho):
    return ler_texto(texto_do_pdf(caminho))


def total_do_relatorio(paginas):
    """Valor contábil do "Total Geral" que a própria Domínio imprime no fim (para conferir se nenhuma nota ficou sem ler). None se não achar."""
    texto = '\n'.join(paginas); i = texto.rfind('Total Geral')
    if i < 0: return None
    m = re.search(rf'({_VAL})\s+ICMS\s+{_VAL}', re.sub(r'\s+', ' ', texto[i:]))
    return _dec(m.group(1)) if m else None
