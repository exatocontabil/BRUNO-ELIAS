"""Auditoria: o SENTIDO da nota (entrada ou saída) vem do tipo de operação que está NA NOTA, não de quem emitiu.

Uma nota emitida pela própria empresa, mas de ENTRADA (por exemplo, devolução de compra ou nota de entrada própria), o Exato guardou como "Saída" (a empresa é a emitente). Na auditoria isso fazia essa nota
aparecer no filtro de saída. Aqui, só para a auditoria e sem alterar nada guardado, a nota emitida pela própria empresa com tipo de operação "entrada" passa a contar como ENTRADA."""
import re

_MARCA = '_exato_web_direcao'


def chaves_entrada_propria(con, cnpj, de='', ate=''):
    """Chaves das NF-e/NFC-e emitidas pela empresa (guardadas como Saída) cujo tipo de operação é "entrada"."""
    sql = ("SELECT access_key FROM documents WHERE cnpj=? AND family IN ('nfe','nfce') AND direction='Saída' AND status<>'Evento' "
           "AND instr(substr(CAST(xml AS TEXT),1,6000),'<tpNF>0</tpNF>')>0")
    args = [cnpj]
    if de: sql += ' AND substr(issued_at,1,10)>=?'; args.append(de)
    if ate: sql += ' AND substr(issued_at,1,10)<=?'; args.append(ate)
    return {re.sub(r'\D', '', str(r[0] or '')) for r in con.execute(sql, args)}


def instalar(core):
    """Troca (uma vez) a leitura dos XMLs da auditoria por uma que corrige o sentido dessas notas."""
    if getattr(core, _MARCA, False): return
    original = core._audit_xml_rows

    def lidas(cnpj, date_from='', date_to='', family=''):
        rows = original(cnpj, date_from, date_to, family)
        if not any(str(r.get('direcao') or '').casefold().startswith('sa') for r in rows): return rows
        try:
            import sqlite3
            con = sqlite3.connect(str(core.DB_PATH), timeout=30)
            try: entrada = chaves_entrada_propria(con, re.sub(r'\D', '', str(cnpj or '')), date_from, date_to)
            finally: con.close()
        except Exception: return rows          # sem poder conferir: fica como estava
        if not entrada: return rows
        return [dict(r, direcao='Entrada') if str(r.get('direcao') or '').casefold().startswith('sa') and re.sub(r'\D', '', str(r.get('chave') or '')) in entrada else r for r in rows]
    core._audit_xml_rows = lidas; setattr(core, _MARCA, True)
