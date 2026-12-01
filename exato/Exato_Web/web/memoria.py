"""Memória do computador (só leitura). Num computador de 4 GB a busca simultânea de vários tipos de nota (cada um abre um programa auxiliar do Windows) deixava o computador sem memória: o Windows
passava a usar o disco como memória, o disco ia a 100% e o site travava. Aqui o Exato descobre o aperto e se comporta com cuidado."""
import sys

LIMITE_APERTADO_MB = 1200          # menos que isso livre = computador apertado
LIMITE_CRITICO_MB = 450            # menos que isso livre = esperar antes de começar mais trabalho pesado
COMPUTADOR_PEQUENO_MB = 6 * 1024    # até 6 GB de memória: um tipo de nota por vez


def ler():
    """{'total_mb', 'livre_mb'} ou None se não for possível ler (outros sistemas)."""
    if sys.platform != 'win32': return None
    try:
        import ctypes

        class MEM(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong), ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong), ('ullTotalPageFile', ctypes.c_ulonglong),
                        ('ullAvailPageFile', ctypes.c_ulonglong), ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong), ('sullAvailExtendedVirtual', ctypes.c_ulonglong)]
        m = MEM(); m.dwLength = ctypes.sizeof(MEM)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)): return None
        return {'total_mb': int(m.ullTotalPhys // 1048576), 'livre_mb': int(m.ullAvailPhys // 1048576)}
    except Exception: return None


def apertada(leitura=None):
    m = leitura if leitura is not None else ler()
    return bool(m) and (m['livre_mb'] < LIMITE_APERTADO_MB or m['total_mb'] <= COMPUTADOR_PEQUENO_MB)


def critica(leitura=None):
    m = leitura if leitura is not None else ler()
    return bool(m) and m['livre_mb'] < LIMITE_CRITICO_MB


def esperar_folga(esperar, cancelado=lambda: False, maximo_s=90, passo_s=5, leitura=ler):
    """Se a memória está no fim, espera até `maximo_s` antes de seguir (a busca não fica presa para sempre). Devolve quantos segundos esperou."""
    esperou = 0
    while esperou < maximo_s and not cancelado() and critica(leitura()):
        esperar(passo_s); esperou += passo_s
    return esperou


def texto():
    m = ler()
    if not m: return 'Não foi possível ler (ou não é Windows).'
    aviso = ' — PEQUENA: o Windows usa o disco como memória e o site fica lento. Recomendado: 8 GB.' if m['total_mb'] <= COMPUTADOR_PEQUENO_MB else ''
    return f"Memória total: {m['total_mb']} MB\nMemória livre agora: {m['livre_mb']} MB{aviso}"
