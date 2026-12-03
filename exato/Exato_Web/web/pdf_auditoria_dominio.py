"""PDF da Auditoria com a Domínio: cartões com o resumo e a lista só do que merece atenção (as notas conferidas não entram na lista). Só apresentação."""
from decimal import Decimal
from html import escape

from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, Spacer

from . import pdf_estilo as E

ST = E.ST
COR = {'Conferida': E.VERDE, 'Valor diferente': E.AMBAR, 'Data diferente': E.AMBAR, 'Lançada sem XML': E.ALERTA, 'XML não lançado': E.ALERTA, 'Lançada, mas cancelada': E.ALERTA}
LIMITE_LINHAS = 3000


def _dinheiro(v): return E.dinheiro(v) if str(v or '') != '' else '—'


def gerar(res, caminho, core=None):
    W = E.LARG; c = res['contagem']; v = res['valores']; story = []
    periodos = ' • '.join(f"{'Saídas' if r['tipo'] == 'saida' else 'Entradas'}: {E.data_br(r['periodo'][0])} a {E.data_br(r['periodo'][1])} ({r['notas']} notas lançadas)" for r in res['relatorios'])
    meta = {'titulo': 'Auditoria com a Domínio', 'logo': (core.LOGO_PATH if core is not None and getattr(core, 'LOGO_PATH', None) and core.LOGO_PATH.exists() else None),
            'empresa_linha': f"{res['empresa']}   •   CNPJ {E.cnpj_fmt(res['cnpj'])}", 'sub': 'Notas lançadas na Domínio × XMLs do Exato   •   ' + periodos}
    cw = (W - 18) / 4
    ruim = c['Lançada sem XML'] + c['XML não lançado']
    story += [E.lado_a_lado(E.Cartao('Conferidas', str(c['Conferida']), E.dinheiro(v['Conferida']), E.VERDE, cw),
                            E.lado_a_lado(E.Cartao('XML não lançados', str(c['XML não lançado']), E.dinheiro(v['XML não lançado']) + ' sem lançar', E.ALERTA if c['XML não lançado'] else E.VERDE, cw),
                                          E.lado_a_lado(E.Cartao('Lançadas sem XML', str(c['Lançada sem XML']), E.dinheiro(v['Lançada sem XML']), E.ALERTA if c['Lançada sem XML'] else E.VERDE, cw),
                                                        E.Cartao('Valor/data diferente', str(c['Valor diferente'] + c['Data diferente'] + c['Lançada, mas cancelada']), 'incluindo canceladas lançadas', E.AMBAR if (c['Valor diferente'] + c['Data diferente'] + c['Lançada, mas cancelada']) else E.VERDE, cw), cw, cw, 6), cw, cw * 2 + 6, 6), cw, cw * 3 + 12, 6),
              Spacer(1, 5 * mm), Paragraph('Como ler', ST['h2']),
              Paragraph('<b>XML não lançado:</b> o Exato tem o XML (autorizado, do período e do mesmo sentido), mas a nota não está no relatório da Domínio. Pode ser nota esquecida.', ST['corpo']), Spacer(1, 1.5 * mm),
              Paragraph('<b>Lançada sem XML:</b> a nota está lançada na Domínio e o Exato não tem o XML dela. <b>Valor/data diferente:</b> a nota existe nos dois lados, mas o valor ou a data não bate. <b>Lançada, mas cancelada:</b> a nota foi cancelada e continua lançada.', ST['corpo']), Spacer(1, 1.5 * mm),
              Paragraph('As notas conferidas (iguais nos dois lados) não aparecem na lista. A comparação é feita por número e série da nota.', ST['peq'])]
    if c.get('Outro tipo de nota'): story += [Spacer(1, 2 * mm), Paragraph(f"{c['Outro tipo de nota']} nota(s) do relatório da Domínio são de outro tipo (por exemplo, NF-e num relatório de NFC-e) e ficaram de fora desta auditoria. Isso não é divergência.", ST['peq'])]
    for a in res.get('avisos') or []: story += [Spacer(1, 2 * mm), Paragraph('<font color="#B91C1C"><b>Atenção:</b></font> ' + escape(a), ST['corpo'])]
    itens = [l for l in res['linhas'] if l['situacao'] not in ('Conferida', 'Outro tipo de nota')]
    story += [PageBreak(), E.Faixa('Notas para conferir', f'{len(itens)} nota(s)', E.ALERTA if ruim else E.AMBAR), Spacer(1, 4 * mm)]
    if not itens: story.append(Paragraph('Tudo conferido: as notas lançadas na Domínio batem com os XMLs do Exato.', ST['corpo']))
    else:
        larg = [34, 17, 17, 22, 22, 26, 26, 105]; tit = ['Situação', 'Mov.', 'Nº', 'Data Domínio', 'Data XML', 'Valor Domínio', 'Valor XML', 'Cliente / Observação']
        t = [[Paragraph(x, ST['cabr'] if i in (5, 6) else ST['cab']) for i, x in enumerate(tit)]]
        for l in itens[:LIMITE_LINHAS]:
            texto = escape(E.ajustar((l['cliente'] + ' — ' if l['cliente'] else '') + l['observacao'], larg[7], 'Helvetica', 8.2))
            vals = [f'<font color="{COR.get(l["situacao"], E.MUDO)}"><b>•</b> <b>{escape(l["situacao"])}</b></font>', escape(l['mov']), escape(l['numero'] + (f'/{l["serie"]}' if l['serie'] else '')), E.data_br(l['data_dominio']) if l['data_dominio'] else '—',
                    E.data_br(l['data_xml']) if l['data_xml'] else '—', _dinheiro(l['valor_dominio']), _dinheiro(l['valor_xml']), texto]
            t.append([Paragraph(x, ST['celr'] if k in (5, 6) else ST['cel']) for k, x in enumerate(vals)])
        story.append(E.tabela(t, larg, direita=(5, 6), extra=[('BACKGROUND', (0, i), (-1, i), E.hx('#FFF1F2')) for i, l in enumerate(itens[:LIMITE_LINHAS], 1) if l['situacao'] in ('XML não lançado', 'Lançada sem XML', 'Lançada, mas cancelada')], tam=8))
        if len(itens) > LIMITE_LINHAS: story.append(Paragraph(f'Mostrando {LIMITE_LINHAS} de {len(itens)} notas. A tela do Exato tem todas.', ST['peq']))
    return E.montar(caminho, meta, story, 'Auditoria com a Domínio')
