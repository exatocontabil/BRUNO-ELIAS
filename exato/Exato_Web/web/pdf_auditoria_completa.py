"""PDF da Auditoria completa (SAT > Domínio > XML): cartões e a lista só do que precisa de atenção, com as três fontes lado a lado. Só apresentação."""
from html import escape

from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, Spacer

from . import pdf_estilo as E
from .auditoria_completa import ATENCAO, EXPLICA

ST = E.ST
COR = {'Valor diferente': E.AMBAR, 'Não lançada na Domínio': E.ALERTA, 'Lançada sem XML': E.ALERTA, 'Só no SAT': E.ALERTA, 'Lançada, mas não está no SAT': E.AMBAR, 'Lançada, mas cancelada': E.ALERTA, 'Só o XML': E.AMBAR}
LIMITE_LINHAS = 3000


def _v(x): return E.dinheiro(x) if str(x or '') != '' else '—'


def _marca(b): return '<font color="#15A34A"><b>✔</b></font>' if b else '<font color="#B91C1C"><b>✘</b></font>'


def gerar(res, caminho, core=None):
    W = E.LARG; c = res['contagem']; story = []; br = lambda d: f'{d[8:]}/{d[5:7]}/{d[:4]}'
    mov = {'saida': '   •   Somente saídas', 'entrada': '   •   Somente entradas'}.get(res.get('movimento') or '', '')
    meta = {'titulo': 'Auditoria completa: SAT > Domínio > XML', 'logo': (core.LOGO_PATH if core is not None and getattr(core, 'LOGO_PATH', None) and core.LOGO_PATH.exists() else None),
            'empresa_linha': f"{res['empresa']}   •   CNPJ {E.cnpj_fmt(res['cnpj'])}", 'sub': f"Período: {br(res['periodo'][0])} a {br(res['periodo'][1])}{mov}   •   cada nota conferida no SAT, na Domínio e no XML"}
    cw = (W - 18) / 4; ruim = sum(c[s] for s in ATENCAO)
    story += [E.lado_a_lado(E.Cartao('Tudo certo', str(c['Tudo certo']), 'SAT, Domínio e XML conferem', E.VERDE, cw),
                            E.lado_a_lado(E.Cartao('Não lançadas', str(c['Não lançada na Domínio']), 'têm XML, faltam lançar', E.ALERTA if c['Não lançada na Domínio'] else E.VERDE, cw),
                                          E.lado_a_lado(E.Cartao('Sem XML', str(c['Lançada sem XML'] + c['Só no SAT']), 'faltam no Exato', E.ALERTA if (c['Lançada sem XML'] + c['Só no SAT']) else E.VERDE, cw),
                                                        E.Cartao('Outras diferenças', str(ruim - c['Não lançada na Domínio'] - c['Lançada sem XML'] - c['Só no SAT']), 'valor, cancelada, fora do SAT', E.AMBAR if ruim else E.VERDE, cw), cw, cw, 6), cw, cw * 2 + 6, 6), cw, cw * 3 + 12, 6),
              Spacer(1, 5 * mm), Paragraph('Como ler', ST['h2'])]
    for s in ATENCAO: story += [Paragraph(f'<b>{escape(s)} ({c[s]}):</b> {escape(EXPLICA[s])}', ST['corpo']), Spacer(1, 1.2 * mm)]
    for a in res.get('avisos') or []: story += [Spacer(1, 2 * mm), Paragraph('<font color="#B91C1C"><b>Atenção:</b></font> ' + escape(a), ST['corpo'])]
    itens = [l for l in res['linhas'] if l['situacao'] != 'Tudo certo']
    story += [PageBreak(), E.Faixa('Notas para conferir', f'{len(itens)} nota(s)', E.ALERTA if ruim else E.VERDE), Spacer(1, 4 * mm)]
    if not itens: story.append(Paragraph('Tudo conferido: as três fontes batem.', ST['corpo']))
    else:
        larg = [42, 16, 22, 22, 11, 11, 11, 22, 22, 22, 68]; tit = ['Situação', 'Mov.', 'Nº/Série', 'Data', 'SAT', 'Dom.', 'XML', 'Valor SAT', 'Valor Domínio', 'Valor XML', 'Observação']
        t = [[Paragraph(x, ST['cabr'] if i in (7, 8, 9) else ST['cab']) for i, x in enumerate(tit)]]
        for l in itens[:LIMITE_LINHAS]:
            vals = [f'<font color="{COR.get(l["situacao"], E.MUDO)}"><b>•</b> <b>{escape(l["situacao"])}</b></font>', escape(l['mov'] or '—'), escape(l['numero'] + (f'/{l["serie"]}' if l['serie'] else '')), E.data_br(l['data']) if l['data'] else '—',
                    _marca(l['sat']), _marca(l['dom']), _marca(l['xml']), _v(l['valor_sat']), _v(l['valor_dom']), _v(l['valor_xml']), escape(E.ajustar(l['observacao'], larg[10], 'Helvetica', 8.2))]
            t.append([Paragraph(x, ST['celr'] if k in (7, 8, 9) else ST['cel']) for k, x in enumerate(vals)])
        story.append(E.tabela(t, larg, direita=(7, 8, 9), extra=[('BACKGROUND', (0, i), (-1, i), E.hx('#FFF1F2')) for i, l in enumerate(itens[:LIMITE_LINHAS], 1) if l['situacao'] in ('Não lançada na Domínio', 'Lançada sem XML', 'Só no SAT', 'Lançada, mas cancelada')], tam=8))
        if len(itens) > LIMITE_LINHAS: story.append(Paragraph(f'Mostrando {LIMITE_LINHAS} de {len(itens)} notas. A tela do Exato tem todas.', ST['peq']))
    return E.montar(caminho, meta, story, 'Auditoria completa')
