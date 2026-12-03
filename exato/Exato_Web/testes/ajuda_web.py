"""Ajudas dos testes do Exato Web (sem efeitos ao importar)."""
import datetime
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID


def gerar_a1(cnpj, senha, dias=365, nome='EMPRESA TESTE LTDA'):
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nm = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f'{nome}:{cnpj}')]); agora = datetime.datetime.now(datetime.timezone.utc)
    cert = x509.CertificateBuilder().subject_name(nm).issuer_name(nm).public_key(chave.public_key()).serial_number(x509.random_serial_number()).not_valid_before(agora - datetime.timedelta(days=max(10, 2 - dias))).not_valid_after(agora + datetime.timedelta(days=dias)).sign(chave, hashes.SHA256())
    return pkcs12.serialize_key_and_certificates(b'x', chave, cert, None, serialization.BestAvailableEncryption(senha.encode()))


from decimal import Decimal
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas


def pdf_dominio(caminho, tipo, cnpj_fmt, periodo, notas, total_errado=False, titulo='ACOMPANHAMENTO DE SAÍDAS'):
    """notas: [(codigo, data, numero, serie, cliente, valor, extra_linha?)] -> PDF no desenho do relatório da Domínio."""
    c = canvas.Canvas(str(caminho), pagesize=landscape(A4)); W, H = landscape(A4)
    def cab():
        c.setFont('Helvetica-Bold', 9); c.drawString(20, H - 30, 'EMPRESA TESTE LTDA'); c.setFont('Helvetica', 8)
        c.drawString(20, H - 42, f'CNPJ:  {cnpj_fmt}'); c.drawString(20, H - 54, 'Insc Est.:  123'); c.drawString(20, H - 66, f'Período:  {periodo[0]} até {periodo[1]}')
        c.setFont('Helvetica-Bold', 10); c.drawString(300, H - 90, titulo); c.setFont('Helvetica', 7)
        c.drawString(20, H - 110, 'Código  Data  Nota Série  Espécie Código Cliente  CFOP AC. UF Valor Contábil Tipo Base Cálculo Alíq. Valor Isentas Outras')
    cab(); y = H - 125; total = Decimal('0')
    for (cod, data, num, serie, cli, valor, *resto) in notas:
        if y < 40: c.showPage(); cab(); y = H - 125
        c.setFont('Helvetica', 7)
        c.drawString(20, y, f'{cod}'); c.drawString(60, y, data); c.drawString(120, y, str(num)); c.drawString(160, y, str(serie)); c.drawString(190, y, str(resto[0]) if resto else '36'); c.drawString(220, y, '33372'); c.drawString(260, y, cli)
        c.drawString(430, y, '6-108'); c.drawString(470, y, '151'); c.drawString(495, y, 'SP'); v = f'{valor:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
        c.drawRightString(560, y, v); c.drawString(570, y, 'ICMS'); c.drawRightString(640, y, v); c.drawRightString(670, y, '12,00'); c.drawRightString(710, y, '1,00'); c.drawRightString(760, y, '0,00'); c.drawRightString(810, y, '0,00')
        total += Decimal(str(valor)); y -= 10
    y -= 15; c.setFont('Helvetica-Bold', 7); c.drawString(20, y, 'Total Geral'); y -= 12
    t = total + (Decimal('5.00') if total_errado else 0); vt = f'{t:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    c.setFont('Helvetica', 7); c.drawRightString(560, y, vt); c.drawString(570, y, 'ICMS'); c.drawRightString(640, y, vt); c.drawRightString(710, y, '1,00'); c.drawRightString(760, y, '0,00'); c.drawRightString(810, y, '0,00')
    c.showPage(); c.save()


