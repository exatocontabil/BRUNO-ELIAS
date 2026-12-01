"""PDF da Conferência do crédito do Simples: cartões com o resumo, o que fazer, e a lista só do que merece conferência (divergentes e incompletas). Só apresentação."""
from decimal import Decimal
from html import escape

from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, Spacer

from . import credito_simples as C, pdf_estilo as E

ST = E.ST
COR = {'divergente': E.ALERTA, 'incompleto': E.AMBAR, 'correto': E.VERDE, 'sem_credito': E.MUDO, 'sem_dado': E.MUDO}


def _d(x):
    try: return Decimal(str(x or 0))
    except Exception: return Decimal(0)


def gerar(res, caminho, core=None):
    W = E.LARG; cont = res['contagem']; val = res['valores']; story = []
    periodo = f"{E.data_br(res['de']) if res.get('de') else 'início'} a {E.data_br(res['ate']) if res.get('ate') else 'hoje'}"
    meta = {'titulo': 'Crédito do Simples nas compras', 'logo': (core.LOGO_PATH if core is not None and getattr(core, 'LOGO_PATH', None) and core.LOGO_PATH.exists() else None),
            'empresa_linha': f"{res['empresa']}   •   CNPJ {E.cnpj_fmt(res['cnpj'])}", 'sub': f"Compras (NF-e de entrada) de fornecedores do Simples Nacional   •   Período: {periodo}"}
    cw = (W - 18) / 4
    story += [E.lado_a_lado(E.Cartao('Divergentes', str(cont['divergente']), E.dinheiro(val['divergente']) + ' em risco', E.ALERTA if cont['divergente'] else E.VERDE, cw),
                            E.lado_a_lado(E.Cartao('Para conferir', str(cont['incompleto']), E.dinheiro(val['incompleto']) + ' sem dados completos', E.AMBAR if cont['incompleto'] else E.VERDE, cw),
                                          E.lado_a_lado(E.Cartao('Crédito correto', str(cont['correto']), E.dinheiro(val['correto']) + ' a aproveitar', E.VERDE, cw),
                                                        E.Cartao('Sem crédito', str(cont['sem_credito']), 'nada a fazer', E.MUDO, cw), cw, cw, 6), cw, cw * 2 + 6, 6), cw, cw * 3 + 12, 6),
              Spacer(1, 5 * mm)]
    story += [Paragraph('Como ler', ST['h2']),
              Paragraph('<b>Divergente:</b> a nota diz que permite o crédito de ICMS, mas o código do ICMS não permite (falta o 101). É o caso que costuma cair na malha fiscal: não aproveite o crédito sem conferir com o fornecedor.', ST['corpo']), Spacer(1, 1.5 * mm),
              Paragraph('<b>Para conferir:</b> o código permite o crédito, mas a nota não traz o valor ou a alíquota do crédito.', ST['corpo']), Spacer(1, 1.5 * mm),
              Paragraph(f"<b>Crédito correto:</b> o código permite e a nota traz o valor e a alíquota. <b>Sem crédito:</b> a nota não permite e não fala em crédito. Foram lidas {res['lidas']} NF-e de entrada; {res['nao_simples']} eram de fornecedores fora do Simples e não entram nesta conferência.", ST['corpo']),
              Spacer(1, 2 * mm), Paragraph('Esta conferência aponta; a decisão de aproveitar o crédito é sua. Notas canceladas não entram.', ST['peq'])]
    itens = C.a_conferir(res)
    story += [PageBreak(), E.Faixa('Notas para conferir', f'{len(itens)} nota(s)', E.ALERTA if cont['divergente'] else E.AMBAR), Spacer(1, 4 * mm)]
    if not itens: story.append(Paragraph('Nenhuma nota com crédito divergente ou incompleto neste período.', ST['corpo']))
    else:
        larg = [27, 17, 21, 80, 20, 25, 18, 61]; tit = ['Situação', 'Nº', 'Data', 'Fornecedor', 'Código', 'Crédito', 'Alíq.', 'Valor da nota']
        t = [[Paragraph(x, ST['cabr'] if i in (5, 6, 7) else ST['cab']) for i, x in enumerate(tit)]]
        for r in itens:
            cor = COR[r['grupo']]
            v = [f'<font color="{cor}"><b>•</b> <b>{C.ROTULO[r["grupo"]]}</b></font>', escape(r['numero'] or '—'), E.data_br(r['data']), escape(E.ajustar(r['fornecedor'] or '—', larg[3], 'Helvetica', 8.2)),
                 escape(r['csosn'] or '—'), E.dinheiro(r['credito']) if r['credito'] else '—', (r['aliquota'] + '%') if r['aliquota'] else '—', E.dinheiro(r['valor_nota']) if r['valor_nota'] else '—']
            t.append([Paragraph(x, ST['celr'] if k in (5, 6, 7) else ST['cel']) for k, x in enumerate(v)])
        story.append(E.tabela(t, larg, direita=(5, 6, 7), extra=[('BACKGROUND', (0, i), (-1, i), E.hx('#FFF1F2')) for i, r in enumerate(itens, 1) if r['grupo'] == 'divergente']))
    return E.montar(caminho, meta, story, 'Crédito do Simples nas compras')
