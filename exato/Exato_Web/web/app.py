"""Exato Web — site do escritório. Rotas, sessão e telas. A lógica fiscal vem do código do Exato (web.nucleo); aqui só há acesso, cofre e apresentação."""
import json, re, secrets, sqlite3, time
from pathlib import Path

from fastapi import Body, FastAPI, Form, Request, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, PlainTextResponse, FileResponse
from starlette.concurrency import run_in_threadpool
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import fator_r, atualizacao, espaco, tarefas as tf, primeiros_passos as pp, auditoria as aud, backup, contas, diagnostico, importar, restauracao, credito_simples as cs, auditoria_dominio as add, auditoria_completa as acp, indices as indices_banco, pdf_credito, exatinho as exa, exatinho_log as exalog, exportar as exp, nfse_conferencia as nfc, config, manifestacao as manif, nucleo, relatorios as rel, seguranca
from .agendador import Agendador
from .busca import Motor
from .cofre import Cofre, CofreErro, carregar_chave_mestra, ler_pfx

AQUI = Path(__file__).resolve().parent
ROTULOS_TIPO = {'nfe': 'NF-e', 'nfce': 'NFC-e', 'cte': 'CT-e', 'nfse': 'NFS-e'}


def criar_app(importador=None, iniciar_agendador=False, nfse_transport=None, manif_transporte=None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)          # sem página de documentação técnica exposta na internet
    app.mount('/static', StaticFiles(directory=str(AQUI / 'static')), name='static')

    @app.exception_handler(Exception)
    async def erro_inesperado(request: Request, exc: Exception):
        """Nenhuma tela mostra "Internal Server Error": mensagem em português, com a causa mais provável, e o detalhe vai para o registro de erros."""
        try: nucleo.core().log_exception(f'Web: erro em {request.url.path}', (type(exc), exc, exc.__traceback__))
        except Exception: pass
        disco = isinstance(exc, (sqlite3.OperationalError, OSError)) and any(k in str(exc).lower() for k in ('full', 'space', 'espaco', 'no space', 'disk'))
        causa = 'O disco do servidor parece estar cheio. Libere espaço no C: e tente de novo.' if disco else 'Algo deu errado do nosso lado. Tente de novo; se continuar, avise quem cuida do site e diga o que você estava fazendo.'
        corpo = ('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Algo deu errado — Exato</title>'
                 '<body style="font-family:system-ui,Segoe UI,Arial;background:#f3f5fa;color:#0f172a;display:grid;place-items:center;min-height:100vh;margin:0"><div style="max-width:460px;background:#fff;border:1px solid #e2e8f2;border-radius:16px;padding:28px;box-shadow:0 8px 24px rgba(15,23,42,.08)">'
                 '<h1 style="margin:0 0 8px;font-size:22px">Algo deu errado</h1><p style="margin:0 0 16px;color:#334155;line-height:1.5">' + causa + '</p><a href="/situacao" style="display:inline-block;background:#e11d2e;color:#fff;padding:10px 18px;border-radius:10px;text-decoration:none;font-weight:600">Voltar ao início</a></div></body></html>')
        return HTMLResponse(corpo, status_code=500)
    tpl = Jinja2Templates(directory=str(AQUI / 'templates'))
    core = nucleo.core()
    pasta_cofre = config.DADOS / 'cofre'
    chave = carregar_chave_mestra(pasta_cofre)
    cofre = Cofre(pasta_cofre, chave, importador=importador)
    totp = seguranca.Totp(config.DADOS / 'web.db', chave)
    limite = seguranca.LimiteLogin(); sessoes = seguranca.Sessoes(config.DADOS / 'web.db'); dispositivos = seguranca.Dispositivos(config.DADOS / 'web.db')
    app.state.reiniciar = None
    app.state.cofre, app.state.totp, app.state.limite, app.state.core, app.state.sessoes, app.state.dispositivos = cofre, totp, limite, core, sessoes, dispositivos
    motor = Motor(core, cofre, nfse_transport=nfse_transport); motor.manifestador = manif.Manifestador(core, cofre, motor.certificado_para, transporte=manif_transporte); agendador = Agendador(motor); app.state.motor, app.state.agendador = motor, agendador
    app.state.motor = motor; app.state.registrar_lenta = lambda req, dur: _registrar_lenta(req, dur)
    tarefas = tf.Tarefas(registrar_erro=lambda e: core.log_exception('Web: tarefa em segundo plano', (type(e), e, e.__traceback__))); app.state.tarefas = tarefas
    if iniciar_agendador: agendador.iniciar(); indices_banco.iniciar(core.DB_PATH, motor)          # índices de leitura rápida (uma vez, em segundo plano)
    motivos = nucleo.modulo('exato_busca_motivos'); situacao = nucleo.modulo('exato_situacao_busca')

    # ------------------------------------------------------------ ajudantes
    def ip(request): return (request.client.host if request.client else '') or ''

    def cookie(resp, nome, valor, segundos, http_only=True):
        resp.set_cookie(nome, valor, max_age=segundos, httponly=http_only, samesite='strict', secure=config.HTTPS, path='/')

    def usuario(request):
        d = seguranca.verificar(request.cookies.get('exato_sessao', ''))
        if not d or sessoes.usuario(d.get('sid')) != d.get('uid'): return None          # sessão encerrada no servidor (sair, troca de senha) não vale mais
        u = core.db_auth_get_user_by_id(d.get('uid'))
        return core._auth_user_from_row(u) if u and str(u.get('status')) == 'active' else None

    def csrf_do_pedido(request): return request.cookies.get('exato_csrf') or secrets.token_urlsafe(24)

    def _disco_ctx(user):
        """Aviso de pouco espaço (só administrador): leitura rápida do disco da pasta de dados."""
        if (user or {}).get('role') != 'admin': return {}
        livre = espaco.disco_de(config.DADOS).get('livre', 0); av = espaco.situacao_disco(livre)
        return {'disco_aviso': av, 'disco_livre': espaco.legivel(livre)} if av else {}

    def _pp_pendente(user):
        """Mostra "Primeiros passos" no menu do administrador enquanto o assistente não terminou. Instalação que já tem empresa ou certificado não precisa dele."""
        if (user or {}).get('role') != 'admin': return False
        m = pp.memoria(motor.cfg)
        if 'concluido' not in m:
            try: m['concluido'] = bool(core.db_list_companies(1) or cofre.listar()); motor.salvar_cfg()
            except Exception: return False
        return not m['concluido']

    _av = {'t': 0.0, 'v': 0}

    def _asset_v():
        """Versão dos arquivos fixos (data do mais novo). Calculada no máximo a cada 30 s, e não a cada clique."""
        if time.time() - _av['t'] > 30:
            _av['v'] = int(max((f.stat().st_mtime for f in (AQUI / 'static').iterdir() if f.is_file()), default=0)); _av['t'] = time.time()
        return _av['v']

    def pagina(request, nome, ctx=None, status=200, user=None):
        c = dict(ctx or {}); tk = csrf_do_pedido(request)
        c.update({'request': request, 'csrf': tk, 'usuario': user, 'atu_nova': ((motor.cfg.get('atualizacao') or {}).get('nova', '') if (user or {}).get('role') == 'admin' else ''), 'pp_pendente': _pp_pendente(user), **_disco_ctx(user), 'credito_aviso_n': len((motor.cfg.get('credito_aviso') or {}).get('itens') or []), 'rotulos': ROTULOS_TIPO, 'asset_v': _asset_v()})
        resp = tpl.TemplateResponse(request, nome, c, status_code=status)
        if 'exato_csrf' not in request.cookies: cookie(resp, 'exato_csrf', tk, 86400 * 30, http_only=False)
        resp.headers['Cache-Control'] = 'no-cache, private' if nome == 'login.html' else 'no-store'          # tela de entrada: sem "no-store", para o navegador oferecer guardar a senha
        return resp

    def csrf_ok(request, csrf):
        ck = request.cookies.get('exato_csrf', '')
        return bool(ck) and bool(csrf) and secrets.compare_digest(ck, str(csrf))

    def log(user, acao, detalhe=''):
        try: core.db_auth_log({'id': user.get('id'), 'email': user.get('email')}, acao, detalhe)
        except Exception: pass

    def exigir(request):
        """(usuario, None) se logado; senão (None, redirecionamento para o login)."""
        u = usuario(request)
        if u and u.get('must_set_password') and request.url.path != '/conta/senha': return None, RedirectResponse('/conta/senha', status_code=303)          # senha provisória: precisa escolher a sua
        return (u, None) if u else (None, RedirectResponse('/login', status_code=303))

    def _registrar_lenta(request, dur):
        """Anota (sem dados de ninguém) qual tela demorou e quanto: logs/lentidao.log. Passou de 1 MB, recomeça."""
        try:
            arq = config.DADOS / 'logs' / 'lentidao.log'; arq.parent.mkdir(parents=True, exist_ok=True)
            if arq.exists() and arq.stat().st_size > 1024 * 1024: arq.replace(arq.with_name('lentidao.log.1'))
            with open(arq, 'a', encoding='utf-8') as f: f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {dur:5.1f} s  {request.method} {request.url.path}\n")
        except Exception: pass

    @app.middleware('http')
    async def cabecalhos(request: Request, call_next):
        t0 = time.perf_counter(); resp = await call_next(request); dur = time.perf_counter() - t0
        if dur > 1.5 and not request.url.path.startswith('/static/'): _registrar_lenta(request, dur)          # tela que demora mais de 3 s: fica anotado para o suporte achar o motivo
        resp.headers.update({'X-Frame-Options': 'DENY', 'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'same-origin',
                             'Content-Security-Policy': "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; form-action 'self'"})
        if config.HTTPS: resp.headers['Strict-Transport-Security'] = 'max-age=31536000'
        if request.url.path.startswith('/static/'):          # arquivos fixos: com ?v=<versão> o navegador guarda por um ano (a versão muda a cada atualização do site) e NÃO pergunta de novo a cada clique; sem versão (imagens), 6 horas
            resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable' if request.query_params.get('v') else 'public, max-age=21600'
        return resp

    def sessao_completa(resp, u, horas=None):
        horas = horas or config.SESSAO_HORAS; sid = sessoes.criar(u['id'], horas * 3600)
        cookie(resp, 'exato_sessao', seguranca.assinar({'uid': u['id'], 'sid': sid}, horas * 3600), horas * 3600)
        resp.delete_cookie('exato_pre', path='/')

    def dispositivo_confiavel(request, uid):
        """True se este navegador foi marcado como "confiar por N dias" por esta pessoa (e ainda vale no servidor)."""
        d = seguranca.verificar(request.cookies.get('exato_confiavel', ''))
        return bool(d and d.get('uid') == uid and dispositivos.valido(d.get('t'), uid))

    # ------------------------------------------------------------ acesso
    @app.get('/saude')
    def saude(): return PlainTextResponse('ok')

    @app.get('/login', response_class=HTMLResponse)
    def login_tela(request: Request):
        if contas.sem_usuarios(core): return RedirectResponse('/configurar', status_code=303)          # instalação nova: primeiro administrador
        return pagina(request, 'login.html', {'erro': ''})

    _trava_config = __import__('threading').Lock()

    @app.get('/configurar', response_class=HTMLResponse)
    def configurar_tela(request: Request):
        if not contas.sem_usuarios(core): return RedirectResponse('/login', status_code=303)
        if not contas.eh_local(ip(request)): return pagina(request, 'configurar.html', {'erro': '', 'local': False, 'v': {}}, 403)
        return pagina(request, 'configurar.html', {'erro': '', 'local': True, 'v': {}})

    @app.post('/configurar')
    def configurar_envio(request: Request, nome: str = Form(''), email: str = Form(''), senha: str = Form(''), repita: str = Form(''), csrf: str = Form('')):
        if not contas.sem_usuarios(core): return RedirectResponse('/login', status_code=303)
        if not contas.eh_local(ip(request)): return pagina(request, 'configurar.html', {'erro': '', 'local': False, 'v': {}}, 403)
        if not csrf_ok(request, csrf): return pagina(request, 'configurar.html', {'erro': 'A página expirou. Tente de novo.', 'local': True, 'v': {}}, 400)
        with _trava_config:          # duas pessoas ao mesmo tempo: só a primeira vale
            if not contas.sem_usuarios(core): return RedirectResponse('/login', status_code=303)
            try: u = contas.criar_primeiro_admin(core, nome, email, senha, repita)
            except ValueError as e: return pagina(request, 'configurar.html', {'erro': str(e), 'local': True, 'v': {'nome': nome, 'email': email}}, 400)
        log(u, 'PRIMEIRO_ADMINISTRADOR', 'Instalação configurada')
        etapa = 'config' if config.EXIGIR_2FA else ''
        resp = RedirectResponse('/conta/2fa' if etapa else '/situacao', status_code=303)
        if etapa: cookie(resp, 'exato_pre', seguranca.assinar({'uid': u['id'], 'etapa': etapa}, 300), 300)
        else: sessao_completa(resp, u)
        return resp

    @app.post('/login')
    def login_envio(request: Request, email: str = Form(''), senha: str = Form(''), csrf: str = Form('')):
        if contas.sem_usuarios(core): return RedirectResponse('/configurar', status_code=303)
        if not csrf_ok(request, csrf): return pagina(request, 'login.html', {'erro': 'A página expirou. Tente de novo.'}, 400)
        falta = limite.bloqueado(ip(request), email)
        if falta: return pagina(request, 'login.html', {'erro': f'Muitas tentativas. Tente de novo em {max(1, falta // 60)} minuto(s).'}, 429)
        try: u = core.db_auth_login(email, senha)
        except ValueError:
            limite.falhou(ip(request), email); time.sleep(0.4)
            return pagina(request, 'login.html', {'erro': 'E-mail ou senha inválidos.'}, 401)
        limite.acertou(ip(request), email)
        etapa = 'codigo' if totp.ativo(u['id']) else ('config' if config.EXIGIR_2FA else '')
        if etapa == 'codigo' and dispositivo_confiavel(request, u['id']):          # computador marcado como confiável: só a senha
            resp = RedirectResponse('/situacao', status_code=303); log(u, 'LOGIN_DISPOSITIVO_CONFIAVEL', 'Entrou sem pedir o código (computador confiável)'); sessao_completa(resp, u, config.SESSAO_HORAS_CONFIAVEL); return resp
        resp = RedirectResponse('/situacao' if not etapa else ('/login/codigo' if etapa == 'codigo' else '/conta/2fa'), status_code=303)
        if etapa: cookie(resp, 'exato_pre', seguranca.assinar({'uid': u['id'], 'etapa': etapa}, 300), 300)
        else: sessao_completa(resp, u)
        return resp

    def qr_svg(uri):
        """QR code (SVG) para o aplicativo autenticador ler com a câmera; sem o pacote, a tela só mostra a chave."""
        try:
            import segno
            return segno.make(uri, error='m').svg_inline(scale=5, border=2, dark='#0F172A', light='#FFFFFF')
        except Exception: return ''

    def pre(request):
        d = seguranca.verificar(request.cookies.get('exato_pre', ''))
        return d if d else None

    @app.get('/login/codigo', response_class=HTMLResponse)
    def codigo_tela(request: Request):
        if not pre(request): return RedirectResponse('/login', status_code=303)
        return pagina(request, 'codigo.html', {'erro': '', 'dias': config.DISPOSITIVO_DIAS})

    @app.post('/login/codigo')
    def codigo_envio(request: Request, codigo: str = Form(''), confiar: str = Form(''), csrf: str = Form('')):
        p = pre(request)
        if not p or p.get('etapa') != 'codigo' or not csrf_ok(request, csrf): return RedirectResponse('/login', status_code=303)
        u = core._auth_user_from_row(core.db_auth_get_user_by_id(p['uid']))
        chave_lim = f"uid{p['uid']}"
        falta = limite.bloqueado(ip(request), chave_lim)
        if falta: return pagina(request, 'codigo.html', {'erro': f'Muitas tentativas. Tente de novo em {max(1, falta // 60)} minuto(s).', 'dias': config.DISPOSITIVO_DIAS}, 429)
        if not totp.conferir(p['uid'], codigo):
            limite.falhou(ip(request), chave_lim); log(u, 'LOGIN_FALHA', 'Código de verificação inválido')
            return pagina(request, 'codigo.html', {'erro': 'Código inválido ou já usado. Aguarde o próximo código do aplicativo.', 'dias': config.DISPOSITIVO_DIAS}, 401)
        limite.acertou(ip(request), chave_lim); resp = RedirectResponse('/situacao', status_code=303)
        if confiar == '1':          # "confiar neste computador": guarda um identificador (só o hash fica no servidor) e a sessão dura mais
            token = dispositivos.criar(u['id'], config.DISPOSITIVO_DIAS)
            cookie(resp, 'exato_confiavel', seguranca.assinar({'uid': u['id'], 't': token}, config.DISPOSITIVO_DIAS * 86400), config.DISPOSITIVO_DIAS * 86400); log(u, 'DISPOSITIVO_CONFIAVEL', f'Computador marcado como confiável por {config.DISPOSITIVO_DIAS} dias')
            sessao_completa(resp, u, config.SESSAO_HORAS_CONFIAVEL)
        else: sessao_completa(resp, u)
        return resp

    @app.get('/conta/2fa', response_class=HTMLResponse)
    def config_2fa_tela(request: Request):
        p = pre(request); u = usuario(request)
        uid = u['id'] if u else (p['uid'] if p and p.get('etapa') == 'config' else None)
        if uid is None: return RedirectResponse('/login', status_code=303)
        info = core.db_auth_get_user_by_id(uid); email = info['email']
        seg = totp.preparar(uid)
        if seg is None: return RedirectResponse('/situacao', status_code=303)
        return pagina(request, 'config2fa.html', {'segredo': seg, 'uri': seguranca.uri_totp(seg, email), 'qr': qr_svg(seguranca.uri_totp(seg, email)), 'erro': ''}, user=u)

    @app.post('/conta/2fa')
    def config_2fa_envio(request: Request, codigo: str = Form(''), csrf: str = Form('')):
        p = pre(request); u = usuario(request)
        uid = u['id'] if u else (p['uid'] if p and p.get('etapa') == 'config' else None)
        if uid is None or not csrf_ok(request, csrf): return RedirectResponse('/login', status_code=303)
        if not totp.confirmar(uid, codigo):
            seg = totp.preparar(uid) or ''
            return pagina(request, 'config2fa.html', {'segredo': seg, 'uri': seguranca.uri_totp(seg, core.db_auth_get_user_by_id(uid)['email']) if seg else '', 'qr': qr_svg(seguranca.uri_totp(seg, core.db_auth_get_user_by_id(uid)['email'])) if seg else '', 'erro': 'Código inválido. Confira o código mostrado no aplicativo e tente de novo.'}, 400, user=u)
        usr = core._auth_user_from_row(core.db_auth_get_user_by_id(uid)); log(usr, '2FA_ATIVADO', 'Verificação em duas etapas ativada')
        resp = RedirectResponse('/situacao', status_code=303); sessao_completa(resp, usr); return resp

    @app.post('/sair')
    def sair(request: Request, csrf: str = Form(''), esquecer: str = Form('')):
        d = seguranca.verificar(request.cookies.get('exato_sessao', ''))
        if d: sessoes.revogar(d.get('sid'))
        resp = RedirectResponse('/login', status_code=303); resp.delete_cookie('exato_sessao', path='/')
        if esquecer == '1':          # "sair e esquecer este computador": o código do celular volta a ser pedido aqui
            t = seguranca.verificar(request.cookies.get('exato_confiavel', ''))
            if t: dispositivos.revogar(t.get('t'))
            resp.delete_cookie('exato_confiavel', path='/')
        return resp

    @app.get('/')
    def raiz(): return RedirectResponse('/situacao', status_code=303)

    # ------------------------------------------------------------ empresas e certificados
    def empresas_lista():
        motor.reaplicar_nomes(); out = []
        for c in core.db_list_companies(5000):
            cid = re.sub(r'\D', '', str(c['cnpj'])); info = cofre.info(cid); man = motor.nome_manual(cid)
            out.append({'cnpj': cid, 'cnpj_fmt': core._format_cnpj(cid), 'nome': man or c.get('name') or cid, 'documentos': c.get('documents') or 0, 'certificado': info, 'manual': bool(man)})
        return out

    @app.get('/empresas', response_class=HTMLResponse)
    def empresas(request: Request, ok: str = '', erro: str = ''):
        u, r = exigir(request)
        if r: return r
        return pagina(request, 'empresas.html', {'empresas': empresas_lista(), 'ok': ok, 'erro': erro, 'tela': 'empresas'}, user=u)

    @app.post('/empresas')
    def empresas_nova(request: Request, cnpj: str = Form(''), nome: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/empresas?erro=A+página+expirou.', status_code=303)
        d = re.sub(r'\D', '', cnpj)
        if len(d) != 14 or not core._is_valid_cnpj(d): return RedirectResponse('/empresas?erro=CNPJ+inválido.+Confira+os+14+dígitos.', status_code=303)
        core.db_register_company(d, nome.strip()); log(u, 'EMPRESA_CADASTRADA', d)
        return RedirectResponse('/empresas?ok=Empresa+cadastrada.', status_code=303)

    @app.get('/empresas/editar', response_class=HTMLResponse)
    def empresas_editar_tela(request: Request, cnpj: str = '', erro: str = ''):
        u, r = exigir(request)
        if r: return r
        d = re.sub(r'\D', '', cnpj); e = next((x for x in empresas_lista() if x['cnpj'] == d), None)
        if not e: return RedirectResponse(_msg('/empresas', 'erro', 'Empresa não encontrada.'), status_code=303)
        try: nome_notas, verificado = core.db_company_verified_name(d)
        except Exception: nome_notas, verificado = '', False
        motor.reaplicar_nomes()
        return pagina(request, 'empresa_editar.html', {'e': e, 'nome_notas': nome_notas if verificado else '', 'erro': erro, 'tela': 'empresas'}, user=u)

    @app.post('/empresas/editar')
    def empresas_editar(request: Request, cnpj: str = Form(''), nome: str = Form(''), confirmo: str = Form(''), csrf: str = Form('')):
        """Muda o nome da empresa (o CNPJ nunca muda). O nome que as notas trazem só é trocado com confirmação; a pasta do Repositório acompanha o nome novo."""
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/empresas?erro=A+página+expirou.', status_code=303)
        d = re.sub(r'\D', '', cnpj); novo = re.sub(r'\s+', ' ', re.sub(r'[\x00-\x1f]', ' ', nome)).strip()
        if len(d) != 14 or d not in {re.sub(r'\D', '', str(c['cnpj'])) for c in core.db_list_companies(5000)}: return RedirectResponse(_msg('/empresas', 'erro', 'Empresa não encontrada.'), status_code=303)
        if len(novo) < 3 or len(novo) > 120: return RedirectResponse(_msg('/empresas', 'erro', 'O nome precisa ter de 3 a 120 letras.'), status_code=303)
        antigo = motor.nome_manual(d) or core.db_get_company_name(d) or ''
        try: do_xml, verificado = core.db_company_verified_name(d)
        except Exception: do_xml, verificado = '', False
        if verificado and do_xml and do_xml.casefold() != novo.casefold() and not motor.nome_manual(d) and not confirmo:
            return RedirectResponse(_msg('/empresas', 'erro', f'As notas desta empresa trazem o nome "{do_xml}". Para usar "{novo}" mesmo assim (a empresa mudou de nome), marque a confirmação e salve de novo.'), status_code=303)
        if not core.db_set_company_name(d, novo): return RedirectResponse(_msg('/empresas', 'erro', 'Esse nome não pode ser usado.'), status_code=303)
        motor.cfg.setdefault('nomes_manuais', {})[d] = {'nome': novo, 'em': time.strftime('%Y-%m-%dT%H:%M:%S'), 'por': u.get('email', '')}; motor.salvar_cfg()
        log(u, 'EMPRESA_EDITADA', f'{d}: {antigo} -> {novo}'[:200])
        if motor.repo_cfg()['auto'] and not motor.estado_repo['copiando']:          # a pasta do servidor é renomeada (ou unida à antiga) na próxima cópia; nada é apagado
            import threading; threading.Thread(target=motor.copiar_repositorio, kwargs={'ignorar_pausa': True}, daemon=True, name='repositorio').start()
        return RedirectResponse(_msg('/empresas', 'ok', 'Nome atualizado. A pasta da empresa no servidor acompanha o nome novo na próxima cópia para a pasta de arquivos.'), status_code=303)

    @app.post('/empresas/restaurar-nome')
    def empresas_restaurar(request: Request, cnpj: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        d = re.sub(r'\D', '', cnpj)
        if csrf_ok(request, csrf) and len(d) == 14 and (motor.cfg.get('nomes_manuais') or {}).pop(d, None) is not None:
            motor.salvar_cfg()
            try: core.db_company_verified_name(d)          # volta ao nome que as notas trazem
            except Exception: pass
            log(u, 'EMPRESA_NOME_RESTAURADO', d)
        return RedirectResponse(_msg('/empresas', 'ok', 'Voltou ao nome que as notas trazem.'), status_code=303)

    @app.get('/certificados', response_class=HTMLResponse)
    def certificados(request: Request, ok: str = '', erro: str = ''):
        u, r = exigir(request)
        if r: return r
        emp = empresas_lista(); nomes = {e['cnpj']: f"{e['nome']} — {e['cnpj_fmt']}" for e in emp}
        certs = [dict(c, nome=nomes.get(c.get('id'), ('Contador — ' + str(c.get('titular') or '').split(':')[0].title()) if str(c.get('id')).startswith('escritorio') else c.get('id'))) for c in cofre.listar()]
        return pagina(request, 'certificados.html', {'empresas': emp, 'certs': certs, 'ok': ok, 'erro': erro, 'tela': 'certificados'}, user=u)

    @app.post('/certificados')
    def certificado_enviar(request: Request, empresa: str = Form(''), senha: str = Form(''), csrf: str = Form(''), arquivo: UploadFile = File(None)):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/certificados?erro=A+página+expirou.', status_code=303)
        dados = arquivo.file.read(5 * 1024 * 1024 + 1) if arquivo else b''
        if not dados or len(dados) > 5 * 1024 * 1024: return RedirectResponse('/certificados?erro=Escolha+o+arquivo+do+certificado+A1+(.pfx+ou+.p12).', status_code=303)
        from urllib.parse import quote
        automatico = not (empresa or '').strip()
        if automatico:          # sem escolher: o certificado de empresa (e-CNPJ) vai para a empresa dele; o de pessoa (e-CPF, do contador) vai para o escritório
            try: lido = ler_pfx(dados, senha)
            except CofreErro as e: return RedirectResponse('/certificados?erro=' + quote(str(e)), status_code=303)
            tc = lido.get('titular_cnpj') or ''; empresa = tc if len(tc) == 14 and core._is_valid_cnpj(tc) else 'escritorio'
        if empresa == 'escritorio':          # certificado de contador: cada pessoa tem a sua vaga (renovar troca o dela; outra pessoa entra numa vaga nova)
            try: lido = lido if automatico else ler_pfx(dados, senha)
            except CofreErro as e: return RedirectResponse('/certificados?erro=' + quote(str(e)), status_code=303)
            empresa = cofre.vaga_escritorio(lido.get('titular'))
        anterior = cofre.info(empresa) if empresa.startswith('escritorio') else None
        try: info = cofre.guardar(empresa, dados, senha, enviado_por=u.get('email', ''))
        except CofreErro as e: return RedirectResponse('/certificados?erro=' + quote(str(e)), status_code=303)
        if automatico and not info['id'].startswith('escritorio'): core.db_register_company(info['id'], pp.nome_do_certificado(info.get('titular')))
        log(u, 'CERTIFICADO_ENVIADO', f"{info['id']} titular {info['titular'][:60]} validade {info['validade']}")
        nome_c = str(info.get('titular') or '').split(':')[0].title()
        quem = f'do contador {nome_c}' if info['id'].startswith('escritorio') else f"da empresa {core._format_cnpj(info['id'])}"
        troca = f" Ele renovou o certificado anterior dessa mesma pessoa." if anterior else (f" O escritório agora tem {len(cofre.ids_escritorio())} certificado(s) de contador." if info['id'].startswith('escritorio') else '')
        return RedirectResponse(_msg('/certificados', 'ok', f"Certificado {quem} guardado com segurança.{troca}"), status_code=303)

    # ------------------------------------------------------------ qual contador cuida de cada empresa
    def _contadores_info():
        out = []
        for cid in cofre.ids_escritorio():
            i = cofre.info(cid) or {}
            out.append({'id': cid, 'nome': str(i.get('titular') or cid).split(':')[0].title(), 'validade': i.get('validade', ''), 'vencido': bool(i.get('vencido')) or str(i.get('validade', '9999')) < time.strftime('%Y-%m-%d')})
        return out

    @app.get('/contadores', response_class=HTMLResponse)
    def contadores_tela(request: Request, ok: str = '', erro: str = ''):
        u, r = exigir(request)
        if r: return r
        cont = _contadores_info(); nomes = {c['id']: c['nome'] for c in cont}; definidos = dict(motor.cfg.get('contador_por_empresa') or {}); lembrados = dict(motor.cfg.get('cert_escritorio_por_empresa') or {})
        linhas = []
        for e in empresas_lista():
            d = e['cnpj']; linhas.append({'cnpj': d, 'cnpj_fmt': e['cnpj_fmt'], 'nome': e['nome'], 'proprio': bool(e.get('certificado')), 'definido': definidos.get(d, '') if definidos.get(d) in nomes else '',
                                          'lembrado': nomes.get(lembrados.get(d, ''), '')})
        for c in cont: c['total'] = sum(1 for l in linhas if l['definido'] == c['id'])
        return pagina(request, 'contadores.html', {'contadores': cont, 'linhas': linhas, 'sem_definir': sum(1 for l in linhas if not l['definido'] and not l['proprio']), 'ok': ok, 'erro': erro, 'tela': 'contadores'}, user=u)

    @app.post('/contadores')
    async def contadores_salvar(request: Request):
        return await run_in_threadpool(_contadores_salvar, request, await request.form())

    def _contadores_salvar(request, f):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, str(f.get('csrf') or '')): return RedirectResponse(_msg('/contadores', 'erro', 'A página expirou. Tente de novo.'), status_code=303)
        validos = set(cofre.ids_escritorio()); novo = {}
        for k, v in f.items():
            if not str(k).startswith('c_'): continue
            d = re.sub(r'\D', '', str(k)[2:])
            if len(d) == 14 and core._is_valid_cnpj(d) and str(v) in validos: novo[d] = str(v)
        antes = dict(motor.cfg.get('contador_por_empresa') or {}); motor.cfg['contador_por_empresa'] = novo; motor.salvar_cfg()
        mudou = sum(1 for d in set(antes) | set(novo) if antes.get(d) != novo.get(d)); log(u, 'CONTADORES_POR_EMPRESA', f'{len(novo)} definidos, {mudou} alterados')
        return RedirectResponse(_msg('/contadores', 'ok', f'Salvo: {len(novo)} empresa(s) com contador definido' + (f' ({mudou} alterada(s)).' if mudou else '.')), status_code=303)

    # ------------------------------------------------------------ Fator R (serviços prestados, Simples Nacional)
    @app.get('/fator-r', response_class=HTMLResponse)
    def fator_r_tela(request: Request, ok: str = '', erro: str = ''):
        u, r = exigir(request)
        if r: return r
        rg = fator_r.carregar()
        return pagina(request, 'fator_r.html', {'grupos': [dict(g, ligado=g['id'] not in rg['desligados']) for g in fator_r.GRUPOS], 'incluir': ', '.join(rg['incluir']), 'retirar': ', '.join(rg['retirar']), 'ok': ok, 'erro': erro, 'tela': 'nfse'}, user=u)

    @app.post('/fator-r')
    async def fator_r_salvar(request: Request):
        return await run_in_threadpool(_fator_r_salvar, request, await request.form())

    def _fator_r_salvar(request, f):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, str(f.get('csrf') or '')): return RedirectResponse(_msg('/fator-r', 'erro', 'A página expirou. Tente de novo.'), status_code=303)
        ligados = {str(v) for k, v in f.multi_items() if k == 'grupo'}; desligados = [g['id'] for g in fator_r.GRUPOS if g['id'] not in ligados]
        dados = fator_r.salvar(desligados, str(f.get('incluir') or ''), str(f.get('retirar') or ''))
        log(u, 'FATOR_R_LISTA', f"{len(fator_r.GRUPOS) - len(dados['desligados'])} grupos ligados, {len(dados['incluir'])} códigos acrescentados, {len(dados['retirar'])} retirados")
        return RedirectResponse(_msg('/fator-r', 'ok', 'Lista do Fator R salva. Vale já no próximo relatório de NFS-e.'), status_code=303)

    @app.post('/certificados/remover')
    def certificado_remover(request: Request, empresa: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/certificados?erro=A+página+expirou.', status_code=303)
        try: cofre.remover(empresa); log(u, 'CERTIFICADO_REMOVIDO', str(empresa)[:20])
        except CofreErro: pass
        return RedirectResponse('/certificados?ok=Certificado+removido.', status_code=303)

    # ------------------------------------------------------------ situação da busca e documentos
    @app.get('/situacao', response_class=HTMLResponse)
    def situacao_tela(request: Request):
        u, r = exigir(request)
        if r: return r
        m = pp.memoria(motor.cfg)
        if _pp_pendente(u) and not m.get('abriu') and not m.get('pulou') and not cofre.listar() and not core.db_list_companies(1):
            m['abriu'] = True; motor.salvar_cfg(); return RedirectResponse('/comecar', status_code=303)          # instalação nova: abre o assistente uma vez
        cfg = motor.cfg; oc = motivos.ultimas(str(core.DB_PATH)); linhas = situacao.linhas(str(core.DB_PATH), cfg, None, ocorrencias=oc, diagnostico={}, acessos=dict(cfg.get('nfse_acesso') or {}))
        for l in linhas: l['cnpj_fmt'] = core._format_cnpj(l['cnpj']); l['certificado'] = cofre.info(l['cnpj'])
        return pagina(request, 'situacao.html', {'backup_aviso': (backup.aviso(motor.cfg) if u.get('role') == 'admin' else ''), 'linhas': linhas, 'totais': situacao.totais(linhas), 'tipos': situacao.TIPOS, 'tela': 'situacao', 'rodando': bool(motor.estado['rodando']), 'auto': agendador.ligado(), 'proxima': agendador.proxima()}, user=u)

    @app.get('/documentos', response_class=HTMLResponse)
    def documentos(request: Request, empresa: str = '', tipo: str = '', mov: str = '', q: str = '', desde: str = '', de: str = '', ate: str = ''):
        u, r = exigir(request)
        if r: return r
        de = de if re.fullmatch(r'\d{4}-\d{2}-\d{2}', de or '') else ''; ate = ate if re.fullmatch(r'\d{4}-\d{2}-\d{2}', ate or '') else ''          # período (data da nota): só datas válidas
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}', desde or ''):          # "as notas novas desta busca": guardadas a partir de um instante
            d14 = re.sub(r'\D', '', empresa); con = sqlite3.connect(str(core.DB_PATH), timeout=30); con.row_factory = sqlite3.Row
            try:
                sql = "SELECT d.doc_id, d.family, d.doc_type, d.number, d.cnpj, COALESCE(c.name,d.cnpj) AS company_name, d.direction, d.issued_at, d.value, d.status FROM documents d LEFT JOIN companies c ON c.cnpj=d.cnpj WHERE d.first_seen_at>=? AND COALESCE(d.status,'')<>'Evento'"; args = [desde]
                if len(d14) == 14: sql += ' AND d.cnpj=?'; args.append(d14)
                if tipo in ROTULOS_TIPO: sql += ' AND d.family=?'; args.append(tipo)
                if mov in ('Entrada', 'Saída'): sql += ' AND d.direction=?'; args.append(mov)
                rows = [dict(x) for x in con.execute(sql + ' ORDER BY d.issued_at DESC LIMIT 300', args)]
            finally: con.close()
        else:
            desde = ''; rows = core.db_list_documents(cnpj=empresa, family=tipo, direction=mov, query=q, limit=300, date_from=de, date_to=ate, with_xml=False)
            rows = [x for x in rows if x.get('status') != 'Evento']
        docs = [{'id': x['doc_id'], 'tipo': ROTULOS_TIPO.get(str(x.get('family') or '').lower(), x.get('doc_type') or ''), 'numero': x.get('number') or '', 'empresa': x.get('company_name') or x.get('cnpj'),
                 'mov': x.get('direction') or '', 'data': str(x.get('issued_at') or '')[:10], 'valor': x.get('value') or '', 'situacao': x.get('status') or '', 'pdf': str(x.get('family') or '').lower() in ROTULOS_TIPO} for x in rows]
        return pagina(request, 'documentos.html', {'docs': docs, 'empresas': empresas_lista(), 'f': {'empresa': empresa, 'tipo': tipo, 'mov': mov, 'q': q, 'desde': desde, 'de': de, 'ate': ate}, 'tela': 'documentos'}, user=u)

    @app.get('/documentos/{doc_id}/xml')
    def documento_xml(request: Request, doc_id: str):
        u, r = exigir(request)
        if r: return r
        con = sqlite3.connect(str(core.DB_PATH), timeout=15)
        try: row = con.execute('SELECT xml, number, family FROM documents WHERE doc_id=?', (doc_id,)).fetchone()
        finally: con.close()
        if not row or not row[0]: return PlainTextResponse('Documento não encontrado.', status_code=404)
        xml = row[0] if isinstance(row[0], bytes) else str(row[0]).encode('utf-8'); log(u, 'XML_BAIXADO', str(doc_id)[:60])
        return Response(xml, media_type='application/xml', headers={'Content-Disposition': f'attachment; filename="{re.sub(r"[^0-9A-Za-z_.-]", "_", str(doc_id))[:80]}.xml"'})

    @app.get('/documentos/{doc_id}/pdf')
    def documento_pdf(request: Request, doc_id: str):
        """Abre a nota em PDF (DANFE/DACTE/NFS-e) gerado na hora a partir do XML guardado. Nada é gravado: o arquivo temporário some depois de enviado."""
        u, r = exigir(request)
        if r: return r
        con = sqlite3.connect(str(core.DB_PATH), timeout=15)
        try: row = con.execute('SELECT xml, family, status, cnpj FROM documents WHERE doc_id=?', (doc_id,)).fetchone()
        finally: con.close()
        if not row or not row[0]: return PlainTextResponse('Documento não encontrado.', status_code=404)
        xml = row[0] if isinstance(row[0], bytes) else str(row[0]).encode('utf-8'); fam = str(row[1] or '').lower(); status = str(row[2] or ''); cnpj = str(row[3] or '')
        if status == 'Evento': return PlainTextResponse('Evento não tem PDF: baixe o XML.', status_code=400)
        if fam not in ROTULOS_TIPO: return PlainTextResponse('Este tipo de documento não tem PDF.', status_code=400)
        if len(xml) > 8 * 1024 * 1024: return PlainTextResponse('O XML é grande demais para gerar o PDF aqui.', status_code=413)
        import tempfile
        from starlette.background import BackgroundTask
        tmp = tempfile.NamedTemporaryFile(prefix='exato_pdf_', suffix='.pdf', dir=str(config.DADOS), delete=False); tmp.close()
        try:
            logo = core.LOGO_PATH if getattr(core, 'LOGO_PATH', None) and Path(core.LOGO_PATH).exists() else None
            if fam == 'nfse':
                nucleo.modulo('exato_nfse_pdf').generate_nfse_pdf([{'xml': xml, 'cnpj': cnpj, 'situacao': 'Cancelada' if status == 'Cancelado' else 'Autorizada'}], tmp.name, core.db_get_company_name(cnpj) or '', logo)
            else:
                core.generate_fiscal_representation_pdf([{'xml': xml, 'family': fam}], tmp.name, fam)
        except Exception:
            Path(tmp.name).unlink(missing_ok=True)
            try: core.log_exception('Web: PDF da nota', __import__('sys').exc_info())
            except Exception: pass
            return PlainTextResponse('Não foi possível gerar o PDF desta nota. O XML continua disponível para baixar.', status_code=500)
        log(u, 'PDF_ABERTO', str(doc_id)[:60])
        return FileResponse(tmp.name, media_type='application/pdf', headers={'Content-Disposition': 'inline; filename="nota.pdf"'}, background=BackgroundTask(lambda: Path(tmp.name).unlink(missing_ok=True)))

    # ------------------------------------------------------------ Exatinho (assistente local: situação da busca e dúvidas de uso)
    def exa_linhas():
        cfg = motor.cfg; oc = motivos.ultimas(str(core.DB_PATH)); esc_ok = any(not (cofre.info(i) or {}).get('vencido') for i in cofre.ids_escritorio())
        out = situacao.linhas(str(core.DB_PATH), cfg, None, ocorrencias=oc, diagnostico={}, acessos=dict(cfg.get('nfse_acesso') or {}))
        for l in out: l['certificado'] = cofre.info(l['cnpj']); l['cert_escritorio'] = esc_ok
        return out

    def exa_dados():
        def certs():
            lista = []
            for e in empresas_lista():
                i = e.get('certificado')
                if i: lista.append({'nome': e['nome'], 'validade': i.get('validade'), 'vencido': bool(i.get('vencido'))})
            for cid in cofre.ids_escritorio():
                i = cofre.info(cid)
                if i: lista.append({'nome': 'o certificado do contador ' + str(i.get('titular') or '').split(':')[0].title(), 'validade': i.get('validade'), 'vencido': bool(i.get('vencido'))})
            return lista
        def sem_evento():
            por = {}
            for cn, _k in (core.db_canceladas_sem_evento() or []): por[cn] = por.get(cn, 0) + 1
            return [{'cnpj': cn, 'nome': core.db_get_company_name(cn) or cn, 'qtd': q} for cn, q in sorted(por.items(), key=lambda x: -x[1])]
        def novas_hoje():
            con = sqlite3.connect(str(core.DB_PATH), timeout=15)
            try: return con.execute("SELECT COUNT(*) FROM documents WHERE first_seen_at>=? AND COALESCE(status,'')<>'Evento'", (time.strftime('%Y-%m-%dT00:00:00'),)).fetchone()[0]
            finally: con.close()
        def contagem(cnpj, de, ate):
            con = sqlite3.connect(str(core.DB_PATH), timeout=30); out = {}
            try:
                sql = "SELECT family, status, COUNT(*) FROM documents WHERE COALESCE(status,'')<>'Evento' AND substr(COALESCE(NULLIF(issued_at,''),first_seen_at),1,10) BETWEEN ? AND ?"; args = [de, ate]
                if cnpj: sql += ' AND cnpj=?'; args.append(re.sub(r'\D', '', str(cnpj)))
                for fam, st, n in con.execute(sql + ' GROUP BY family, status', args):
                    d = out.setdefault(str(fam), {'aut': 0, 'canc': 0}); d['canc' if st == 'Cancelado' else 'aut'] += n
            finally: con.close()
            return out
        import datetime as _dt
        return {'empresas': lambda: [{'cnpj': e['cnpj'], 'name': e['nome']} for e in empresas_lista()], 'linhas': exa_linhas, 'hoje': _dt.date.today, 'certs': certs, 'canceladas_sem_evento': sem_evento,
                'novas_hoje': novas_hoje, 'auto_ligado': agendador.ligado, 'contagem': contagem}

    def csrf_cabecalho(request): return csrf_ok(request, request.headers.get('x-csrf', ''))

    _cache_resumo = {}; _trava_resumo = __import__('threading').Lock()

    @app.get('/exatinho/resumo')
    def exatinho_resumo(request: Request):
        u, r = exigir(request)
        if r: return Response('{}', status_code=401, media_type='application/json')
        import json
        with _trava_resumo:          # vários pedidos ao mesmo tempo (várias abas) esperam um só montar o resumo e reaproveitam
            c_ = _cache_resumo.get(u.get('name', ''))
            if c_ and time.time() - c_[0] < 45: resp = dict(c_[1])
            else:
                resp = exa.resposta_resumo(exa_dados(), u.get('name', '')); _cache_resumo[u.get('name', '')] = (time.time(), dict(resp))
        itens = [i for i in resp.get('lines', [])]
        resp['badge'] = sum(1 for l in itens if l.startswith('⚠')) + sum(1 for l in itens if not l.startswith('⚠') and 'em dia' not in l)
        resp['sugestoes'] = exa.sugestoes_iniciais()
        return Response(json.dumps(resp, ensure_ascii=False), media_type='application/json', headers={'Cache-Control': 'no-store'})

    @app.post('/exatinho/perguntar')
    def exatinho_perguntar(request: Request, corpo: dict = Body(default=None)):
        u, r = exigir(request)
        if r: return Response('{}', status_code=401, media_type='application/json')
        import json
        if not csrf_cabecalho(request): return Response(json.dumps({'erro': 'A página expirou. Recarregue.'}), status_code=403, media_type='application/json')
        q = str((corpo or {}).get('q') or '').strip()[:400]; ctx = (corpo or {}).get('ctx') if isinstance((corpo or {}).get('ctx'), dict) else {}
        ctx = {k: ctx[k] for k in ('company', 'topic', 'period') if k in ctx and isinstance(ctx[k], (str, list)) and len(str(ctx[k])) < 200}
        resp = exa.responder(q, exa_dados(), u.get('name', ''), ctx)
        try: resp['id'] = exalog.registrar(u.get('email', ''), q, resp.get('topic', ''), 'desconhecido' if resp.get('desconhecida') else 'ok')
        except Exception: resp['id'] = 0
        return Response(json.dumps(resp, ensure_ascii=False, default=str), media_type='application/json', headers={'Cache-Control': 'no-store'})

    @app.post('/exatinho/feedback')
    def exatinho_feedback(request: Request, corpo: dict = Body(default=None)):
        u, r = exigir(request)
        if r: return Response('{}', status_code=401, media_type='application/json')
        if not csrf_cabecalho(request): return Response('{}', status_code=403, media_type='application/json')
        try: exalog.feedback(int((corpo or {}).get('id') or 0), bool((corpo or {}).get('util')))
        except Exception: pass
        return Response('{"ok": true}', media_type='application/json')

    @app.post('/exatinho/acao')
    def exatinho_acao(request: Request, corpo: dict = Body(default=None)):
        """Executa uma ação que a pessoa CONFIRMOU no chat (só buscas; nunca apaga nada)."""
        u, r = exigir(request)
        if r: return Response('{}', status_code=401, media_type='application/json')
        import json
        if not csrf_cabecalho(request): return Response(json.dumps({'ok': False, 'msg': 'A página expirou. Recarregue.'}), status_code=403, media_type='application/json')
        a = (corpo or {}).get('acao') or {}; kind = str(a.get('kind') or ''); msg = ''; ok = False
        if kind == 'buscar':
            d = re.sub(r'\D', '', str(a.get('cnpj') or '')); tipos = tuple(t for t in (a.get('tipos') or list(ROTULOS_TIPO)) if t in ROTULOS_TIPO) or tuple(ROTULOS_TIPO)
            if len(d) != 14 or not core._is_valid_cnpj(d): msg = 'Empresa inválida.'
            elif not motor.certificado_para(d): msg = 'Esta empresa não tem certificado A1 guardado (nem o do escritório). Envie em Certificados A1.'
            elif agendador.disparar(only=[d], manual=True, tipos=tipos): ok = True; msg = 'Busca iniciada.'; log(u, 'BUSCA_EXATINHO', d)
            else: msg = 'Já existe uma busca em andamento. Espere terminar.'
        elif kind in ('buscar_pendentes', 'buscar_todas'):
            only = None if kind == 'buscar_todas' else pendentes()
            if only is not None and not only: msg = 'Não há empresas pendentes de busca.'
            elif agendador.disparar(only=only, manual=True): ok = True; msg = 'Busca iniciada.'; log(u, 'BUSCA_EXATINHO', kind)
            else: msg = 'Já existe uma busca em andamento. Espere terminar.'
        else: msg = 'Ação desconhecida.'
        return Response(json.dumps({'ok': ok, 'msg': msg}, ensure_ascii=False), media_type='application/json', headers={'Cache-Control': 'no-store'})

    @app.get('/exatinho/duvidas', response_class=HTMLResponse)
    def exatinho_duvidas(request: Request):
        u, r = exigir(request)
        if r: return r
        if u.get('role') != 'admin': return RedirectResponse('/situacao', status_code=303)
        from .exatinho_base import TOPICOS
        return pagina(request, 'exatinho_duvidas.html', {'lista': exalog.para_ensinar(200), 'res': exalog.resumo(), 'topicos': [(t['id'], t['titulo']) for t in TOPICOS], 'tela': 'exatinho'}, user=u)


    # ------------------------------------------------------------ usuários (só administrador) e a minha senha
    ACOES_USUARIO = {'bloquear': 'Bloquear o acesso', 'desbloquear': 'Liberar o acesso', 'tornar_admin': 'Tornar administrador', 'tornar_usuario': 'Tornar usuário comum', 'nova_senha': 'Nova senha provisória',
                     'zerar_codigo': 'Zerar código do celular', 'encerrar_acessos': 'Encerrar acessos abertos'}

    def _lista_usuarios():
        saida = []; fantasmas = contas.sem_senha(core)
        for x in core.db_auth_list_users():
            if int(x['id']) in fantasmas: continue
            saida.append({'id': x['id'], 'nome': x.get('name') or '', 'email': x.get('email') or '', 'perfil': x.get('role'), 'perfil_nome': contas.PERFIS.get(x.get('role'), x.get('role')), 'ativo': x.get('status') == 'active',
                          'ultimo': str(x.get('last_login_at') or '')[:16].replace('T', ' '), 'trocar': bool(x.get('must_set_password')), 'codigo': totp.ativo(x['id']), 'computadores': dispositivos.contar(x['id'])})
        return saida

    def _pagina_usuarios(request, u, extra=None, status=200):
        return pagina(request, 'usuarios.html', dict({'lista': _lista_usuarios(), 'acoes': ACOES_USUARIO, 'tela': 'usuarios', 'ok': '', 'erro': '', 'novo': None}, **(extra or {})), status=status, user=u)

    @app.get('/usuarios', response_class=HTMLResponse)
    def usuarios_tela(request: Request, ok: str = '', erro: str = ''):
        u, r = _so_admin(request)
        if r: return r
        return _pagina_usuarios(request, u, {'ok': ok, 'erro': erro})

    @app.post('/usuarios/novo', response_class=HTMLResponse)
    def usuarios_novo(request: Request, nome: str = Form(''), email: str = Form(''), perfil: str = Form('user'), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/usuarios', status_code=303)
        try: novo, senha = contas.criar_usuario(core, nome, email, perfil)
        except ValueError as e: return _pagina_usuarios(request, u, {'erro': str(e)}, 400)
        log(u, 'USUARIO_CRIADO', f"{novo['email']} ({contas.PERFIS[perfil]})")
        return _pagina_usuarios(request, u, {'novo': {'titulo': 'Usuário criado', 'nome': novo['name'], 'email': novo['email'], 'senha': senha}})

    @app.post('/usuarios/{uid}/acao', response_class=HTMLResponse)
    def usuarios_acao(request: Request, uid: int, acao: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/usuarios', status_code=303)
        alvo = core.db_auth_get_user_by_id(uid)
        if not alvo or acao not in ACOES_USUARIO: return RedirectResponse(_msg('/usuarios', 'erro', 'Usuário ou ação não encontrados.'), status_code=303)
        eu = int(alvo['id']) == int(u['id']); email = alvo['email']
        try:
            if acao == 'bloquear':
                core.db_auth_set_status(uid, 'blocked', actor=u); sessoes.revogar_usuario(uid); dispositivos.revogar_usuario(uid); msg = f'Acesso de {email} bloqueado.'
            elif acao == 'desbloquear': core.db_auth_set_status(uid, 'active', actor=u); msg = f'Acesso de {email} liberado.'
            elif acao in ('tornar_admin', 'tornar_usuario'):
                if eu and acao == 'tornar_usuario': raise ValueError('Você não pode tirar o seu próprio acesso de administrador. Peça a outro administrador.')
                contas.mudar_perfil(core, uid, 'admin' if acao == 'tornar_admin' else 'user'); msg = f"{email} agora é {'administrador' if acao == 'tornar_admin' else 'usuário comum'}."
            elif acao == 'nova_senha':
                senha = contas.nova_provisoria(core, uid); sessoes.revogar_usuario(uid); dispositivos.revogar_usuario(uid); log(u, 'USUARIO_NOVA_SENHA', email)
                return _pagina_usuarios(request, u, {'novo': {'titulo': 'Nova senha provisória', 'nome': alvo['name'], 'email': email, 'senha': senha}})
            elif acao == 'zerar_codigo':
                totp.desativar(uid); sessoes.revogar_usuario(uid); dispositivos.revogar_usuario(uid); msg = f'Código do celular de {email} zerado: no próximo acesso a pessoa configura de novo.'
            else: sessoes.revogar_usuario(uid); dispositivos.revogar_usuario(uid); msg = f'Acessos abertos de {email} encerrados.'
        except ValueError as e: return RedirectResponse(_msg('/usuarios', 'erro', str(e)), status_code=303)
        log(u, 'USUARIO_' + acao.upper(), email); return RedirectResponse(_msg('/usuarios', 'ok', msg), status_code=303)

    @app.get('/conta/senha', response_class=HTMLResponse)
    def senha_tela(request: Request):
        u = usuario(request)
        if not u: return RedirectResponse('/login', status_code=303)
        return pagina(request, 'senha.html', {'erro': '', 'ok': '', 'obrigatoria': bool(u.get('must_set_password')), 'tela': 'senha'}, user=u)

    @app.post('/conta/senha', response_class=HTMLResponse)
    def senha_envio(request: Request, atual: str = Form(''), nova: str = Form(''), repita: str = Form(''), csrf: str = Form('')):
        u = usuario(request)
        if not u or not csrf_ok(request, csrf): return RedirectResponse('/login', status_code=303)
        def volta(msg, st=400): return pagina(request, 'senha.html', {'erro': msg, 'ok': '', 'obrigatoria': bool(u.get('must_set_password')), 'tela': 'senha'}, status=st, user=u)
        chave = f"senha{u['id']}"; falta = limite.bloqueado(ip(request), chave)
        if falta: return volta(f'Muitas tentativas. Tente de novo em {max(1, falta // 60)} minuto(s).', 429)
        reg = core.db_auth_get_user_by_id(u['id'])
        if not core._auth_verify_password(atual, reg.get('password_salt'), reg.get('password_hash'), reg.get('password_iterations')):
            limite.falhou(ip(request), chave); log(u, 'SENHA_ATUAL_ERRADA', ''); return volta('A senha atual não confere.', 401)
        if nova != repita: return volta('A nova senha e a repetição são diferentes.')
        try: contas.validar_senha_nova(nova, atual, u['email'])
        except ValueError as e: return volta(str(e))
        limite.acertou(ip(request), chave); core.db_auth_set_password(u['id'], nova); sessoes.revogar_usuario(u['id']); dispositivos.revogar_usuario(u['id']); log(u, 'SENHA_TROCADA', 'A própria pessoa trocou a senha')
        resp = RedirectResponse('/situacao' if totp.ativo(u['id']) or not config.EXIGIR_2FA else '/conta/2fa', status_code=303); sessao_completa(resp, u); resp.delete_cookie('exato_confiavel', path='/'); return resp

    # ------------------------------------------------------------ diagnóstico para o suporte (só administrador)
    @app.get('/diagnostico', response_class=HTMLResponse)
    def diagnostico_tela(request: Request, ok: str = '', erro: str = ''):
        u, r = _so_admin(request)
        if r: return r
        sup = (motor.cfg.get('suporte') or {}).get('email') or ''
        return pagina(request, 'diagnostico.html', {'suporte': sup, 'email_pronto': bool(motor.boxe_pronto()), 'ok': ok, 'erro': erro, 'tela': 'diagnostico'}, user=u)

    @app.post('/diagnostico/baixar')
    def diagnostico_baixar(request: Request, ocultar: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/diagnostico', status_code=303)
        dados = diagnostico.montar_zip(core, motor, ocultar=(ocultar == '1')); log(u, 'DIAGNOSTICO_BAIXADO', 'dados ocultos' if ocultar == '1' else 'dados NÃO ocultos')
        return Response(dados, media_type='application/zip', headers={'Content-Disposition': f'attachment; filename="{diagnostico.nome_arquivo()}"', 'Cache-Control': 'no-store'})

    @app.post('/diagnostico/suporte')
    def diagnostico_suporte(request: Request, email: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/diagnostico', status_code=303)
        email = (email or '').strip()
        if email and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email): return RedirectResponse(_msg('/diagnostico', 'erro', 'Esse e-mail não parece válido.'), status_code=303)
        motor.cfg.setdefault('suporte', {})['email'] = email; motor.salvar_cfg(); return RedirectResponse(_msg('/diagnostico', 'ok', 'E-mail do suporte guardado.' if email else 'E-mail do suporte removido.'), status_code=303)

    @app.post('/diagnostico/enviar')
    def diagnostico_enviar(request: Request, ocultar: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/diagnostico', status_code=303)
        destino = (motor.cfg.get('suporte') or {}).get('email') or ''
        try: diagnostico.enviar_por_email(motor, destino, diagnostico.montar_zip(core, motor, ocultar=(ocultar == '1')), diagnostico.nome_arquivo())
        except diagnostico.DiagnosticoErro as e: return RedirectResponse(_msg('/diagnostico', 'erro', str(e)), status_code=303)
        log(u, 'DIAGNOSTICO_ENVIADO', destino); return RedirectResponse(_msg('/diagnostico', 'ok', f'Diagnóstico enviado para {destino}.'), status_code=303)

    # ------------------------------------------------------------ cópia de segurança (só administrador)
    def _so_admin(request):
        u, r = exigir(request)
        if r: return None, r
        if u.get('role') != 'admin': return None, RedirectResponse('/situacao', status_code=303)
        return u, None

    # ------------------------------------------------------------ espaço em disco (só administrador)
    def _ctx_espaco(ok='', erro=''):
        espaco.medir_em_segundo_plano()
        m = espaco.medicao; d = m.get('disco') or espaco.disco_de(config.DADOS); itens = m.get('itens') or []
        total = max(1, d.get('total') or 1); maior = max([i['bytes'] for i in itens] or [1]) or 1
        return {'m': m, 'disco': d, 'itens': itens, 'maior': maior, 'pct_usado': round(100 * (d.get('usado') or 0) / total), 'situacao': espaco.situacao_disco(d.get('livre', 0)), 'legivel': espaco.legivel, 'pasta_dados': str(config.DADOS),
                'pasta_copias': str(config.ARQUIVOS), 'copias_outro_disco': (m.get('disco_copias') or {}).get('total') not in (None, 0, d.get('total')), 'ok': ok, 'erro': erro, 'tela': 'espaco', 'idade': espaco.IDADE_DIAS}

    @app.get('/espaco', response_class=HTMLResponse)
    def espaco_tela(request: Request, ok: str = '', erro: str = '', medir: str = ''):
        u, r = _so_admin(request)
        if r: return r
        if medir == '1': espaco.medir_em_segundo_plano(forcar=True)
        return pagina(request, 'espaco.html', _ctx_espaco(ok, erro), user=u)

    @app.post('/espaco/limpar')
    def espaco_limpar(request: Request, partes: list[str] = Form(default=[]), entendi: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/espaco', status_code=303)
        validas = [p for p in partes if p in ('atualizacao', 'relatorios', 'exportacoes', 'restauracao')]
        if not validas: return RedirectResponse(_msg('/espaco', 'erro', 'Marque o que você quer limpar.'), status_code=303)
        if entendi != '1': return RedirectResponse(_msg('/espaco', 'erro', 'Marque a caixa confirmando que você entendeu.'), status_code=303)
        res = espaco.limpar(validas); log(u, 'ESPACO_LIMPEZA', f"{','.join(validas)}: {res['arquivos']} arquivos, {espaco.legivel(res['bytes'])}")
        espaco.medir_em_segundo_plano(forcar=True)
        return RedirectResponse(_msg('/espaco', 'ok', f"Pronto: {res['arquivos']} arquivo(s) apagado(s), {espaco.legivel(res['bytes'])} liberados."), status_code=303)

    # ------------------------------------------------------------ primeiros passos (só administrador)
    def _ctx_comecar(passo='', ok='', erro='', extra=None):
        certs = cofre.listar(); emps = empresas_lista(); c = backup.cfg_de(motor.cfg)
        est = pp.estado(motor.cfg, certs, emps, c.get('destino') or '')
        if est['concluido'] and not pp.memoria(motor.cfg).get('concluido'): pp.memoria(motor.cfg)['concluido'] = True; motor.salvar_cfg()
        atual = passo if passo in [x[0] for x in pp.PASSOS] else (est['proximo'] or 'busca')
        nomes = {e['cnpj']: e['nome'] for e in emps}
        lista = [dict(x, nome=nomes.get(x.get('id'), 'Certificado do contador ' + str(x.get('titular') or '').split(':')[0].title() if str(x.get('id')).startswith('escritorio') else x.get('id'))) for x in certs]
        d = {'est': est, 'atual': atual, 'certs': lista, 'empresas': emps, 'copia': c, 'ok': ok, 'erro': erro, 'tela': 'comecar', 'pode_buscar': bool(certs and emps)}
        d.update(extra or {}); return d

    @app.get('/comecar', response_class=HTMLResponse)
    def comecar_tela(request: Request, passo: str = '', ok: str = '', erro: str = ''):
        u, r = _so_admin(request)
        if r: return r
        return pagina(request, 'comecar.html', _ctx_comecar(passo, ok, erro), user=u)

    @app.post('/comecar/certificado', response_class=HTMLResponse)
    def comecar_certificado(request: Request, tipo: str = Form('empresa'), cnpj: str = Form(''), senha: str = Form(''), csrf: str = Form(''), arquivo: UploadFile = File(None)):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/comecar', status_code=303)
        def volta(msg): return pagina(request, 'comecar.html', _ctx_comecar('certificado', erro=msg), status=400, user=u)
        dados = arquivo.file.read(5 * 1024 * 1024 + 1) if arquivo else b''
        if not dados or len(dados) > 5 * 1024 * 1024: return volta('Escolha o arquivo do certificado A1 (termina em .pfx ou .p12).')
        try: info = ler_pfx(dados, senha)
        except CofreErro as e: return volta(str(e))
        if info['vencido']: return volta(f"Este certificado venceu em {info['validade']}. Envie o certificado novo.")
        if tipo == 'escritorio': chave = cofre.vaga_escritorio(info.get('titular'))
        else:
            chave = info.get('titular_cnpj') or re.sub(r'\D', '', cnpj)
            if len(chave) != 14 or not core._is_valid_cnpj(chave): return volta('Não consegui ler o CNPJ deste certificado. Digite o CNPJ da empresa no campo "CNPJ", ou escolha "Certificado do escritório".')
        try: guardado = cofre.guardar(chave, dados, senha, enviado_por=u.get('email', ''))
        except CofreErro as e: return volta(str(e))
        if not chave.startswith('escritorio'): core.db_register_company(chave, pp.nome_do_certificado(info.get('titular')))
        log(u, 'CERTIFICADO_ENVIADO', f"{chave} (primeiros passos) validade {guardado['validade']}")
        quem = 'do escritório' if chave.startswith('escritorio') else f"da empresa {core._format_cnpj(chave)}"
        return RedirectResponse(_msg('/comecar', 'ok', f"Certificado {quem} guardado com segurança. Vence em {guardado['validade'][8:10]}/{guardado['validade'][5:7]}/{guardado['validade'][:4]}."), status_code=303)

    @app.post('/comecar/empresas', response_class=HTMLResponse)
    def comecar_empresas(request: Request, texto: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/comecar', status_code=303)
        bons, ruins = pp.ler_cnpjs(texto, core._is_valid_cnpj)
        if not bons: return pagina(request, 'comecar.html', _ctx_comecar('empresas', erro='Não encontrei nenhum CNPJ válido. Cole os CNPJs, um por linha.'), status=400, user=u)
        for d in bons: core.db_register_company(d, '')
        log(u, 'EMPRESAS_CADASTRADAS', f'{len(bons)} (primeiros passos)')
        msg = f"{len(bons)} empresa(s) cadastrada(s)." + (f" Não entendi: {', '.join(ruins[:5])}." if ruins else '')
        return RedirectResponse(_msg('/comecar', 'ok' if not ruins else 'erro', msg), status_code=303)

    @app.post('/comecar/copia', response_class=HTMLResponse)
    def comecar_copia(request: Request, destino: str = Form(''), pular: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/comecar', status_code=303)
        m = pp.memoria(motor.cfg)
        if pular == '1':
            m.setdefault('pulados', []).append('copia'); motor.salvar_cfg(); return RedirectResponse('/comecar', status_code=303)
        try: pasta, _aviso = backup.validar_destino(destino)
        except backup.BackupErro as e: return pagina(request, 'comecar.html', _ctx_comecar('copia', erro=str(e)), status=400, user=u)
        c = backup.cfg_de(motor.cfg); c.update(destino=str(pasta), hora=c.get('hora') or '02:00', manter=c.get('manter') or 7, ativo=True); motor.salvar_cfg(); log(u, 'BACKUP_CONFIG', f'ligado {c["destino"]} (primeiros passos)')
        return RedirectResponse(_msg('/comecar', 'ok', 'Cópia de segurança ligada: o Exato copia tudo uma vez por dia, sozinho.'), status_code=303)

    @app.post('/comecar/buscar')
    def comecar_buscar(request: Request, pular: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/comecar', status_code=303)
        m = pp.memoria(motor.cfg); m['busca_feita'] = True; m['concluido'] = True; motor.salvar_cfg()
        if pular != '1' and agendador.disparar(only=None, manual=True): log(u, 'BUSCA_PEDIDA', 'todas (primeiros passos)')
        return RedirectResponse('/situacao', status_code=303)

    @app.post('/comecar/pular')
    def comecar_pular(request: Request, csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if csrf_ok(request, csrf): pp.memoria(motor.cfg)['pulou'] = True; motor.salvar_cfg()
        return RedirectResponse('/situacao', status_code=303)

    # ------------------------------------------------------------ atualizar o Exato pela tela (só administrador)
    def _ctx_atualizacao(erro='', ok=''):
        est, msg = atualizacao.resultado(); m = atualizacao.memoria(motor.cfg)
        return {'versao': atualizacao.versao_atual(), 'possivel': bool(atualizacao.raiz_instalada()), 'estado': est, 'resumo': msg, 'erro': erro, 'ok': ok, 'nova': m.get('nova', ''), 'notas': m.get('notas', ''), 'ultima': m.get('ultima', ''), 'erro_consulta': m.get('erro', ''), 'tela': 'atualizacao'}

    @app.get('/atualizacao', response_class=HTMLResponse)
    def atualizacao_tela(request: Request, erro: str = '', ok: str = ''):
        u, r = _so_admin(request)
        if r: return r
        return pagina(request, 'atualizacao.html', _ctx_atualizacao(erro, ok), user=u)

    @app.post('/atualizacao/verificar')
    def atualizacao_verificar(request: Request, csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/atualizacao', status_code=303)
        def trabalho(avisar):
            avisar('Perguntando se há versão nova...')
            info = atualizacao.consultar(); atualizacao.guardar_consulta(motor.cfg, info); motor.salvar_cfg(); log(u, 'ATUALIZACAO_CONSULTA', info.get('versao') or info.get('erro', ''))
            if not info['ok']: return _msg('/atualizacao', 'erro', info['erro'])
            return _msg('/atualizacao', 'ok', f"Há uma versão nova: {info['versao']}." if info['nova'] else 'O Exato já está na versão mais nova.')
        tid = tarefas.iniciar('Conferindo se há versão nova', trabalho, u['id'], voltar='/atualizacao', chave='atualizacao-consulta')          # responde na hora (a internet do escritório pode demorar)
        return RedirectResponse('/tarefa/' + tid if tid else '/atualizacao', status_code=303)

    @app.post('/atualizacao/baixar', response_class=HTMLResponse)
    def atualizacao_baixar(request: Request, senha: str = Form(''), entendi: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/atualizacao', status_code=303)
        def volta(msg, st=400): return pagina(request, 'atualizacao.html', _ctx_atualizacao(erro=msg), status=st, user=u)
        if not atualizacao.raiz_instalada(): return volta('Este Exato não foi instalado pelo instalador novo. Para atualizar, rode o instalador novo no computador onde o Exato está.')
        chave = f"atualizar{u['id']}"; falta = limite.bloqueado(ip(request), chave)
        if falta: return volta(f'Muitas tentativas. Tente de novo em {max(1, falta // 60)} minuto(s).', 429)
        reg = core.db_auth_get_user_by_id(u['id'])
        if not core._auth_verify_password(senha, reg.get('password_salt'), reg.get('password_hash'), reg.get('password_iterations')):
            limite.falhou(ip(request), chave); log(u, 'ATUALIZACAO_SENHA_ERRADA', ''); return volta('A senha não confere.', 401)
        limite.acertou(ip(request), chave)
        if entendi != '1': return volta('Marque a caixa confirmando que você entendeu.')
        info = atualizacao.consultar(); atualizacao.guardar_consulta(motor.cfg, info); motor.salvar_cfg()
        if not info['ok']: return volta(info['erro'])
        if not info['nova']: return volta('O Exato já está na versão mais nova.')
        if not atualizacao.baixar_e_iniciar(info, por=u.get('email', '')): return volta('Já existe uma atualização em andamento.')
        log(u, 'ATUALIZACAO_AUTOMATICA', f"{atualizacao.versao_atual()} -> {info['versao']}")
        return pagina(request, 'baixando.html', {'nova': info['versao'], 'tela': 'atualizacao'}, user=u)

    @app.get('/atualizacao/andamento')
    def atualizacao_andamento(request: Request):
        u, r = _so_admin(request)
        if r: return JSONResponse({'fase': ''}, status_code=401)
        return JSONResponse(dict(atualizacao.estado), headers={'Cache-Control': 'no-store'})

    @app.post('/atualizacao/aplicar', response_class=HTMLResponse)
    def atualizacao_aplicar(request: Request, arquivo: UploadFile = File(None), senha: str = Form(''), entendi: str = Form(''), repetida: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/atualizacao', status_code=303)
        def volta(msg, st=400): return pagina(request, 'atualizacao.html', _ctx_atualizacao(erro=msg), status=st, user=u)
        if not atualizacao.raiz_instalada(): return volta('Este Exato não foi instalado pelo instalador novo. Para atualizar, rode o instalador novo no computador onde o Exato está.')
        chave = f"atualizar{u['id']}"; falta = limite.bloqueado(ip(request), chave)
        if falta: return volta(f'Muitas tentativas. Tente de novo em {max(1, falta // 60)} minuto(s).', 429)
        reg = core.db_auth_get_user_by_id(u['id'])
        if not core._auth_verify_password(senha, reg.get('password_salt'), reg.get('password_hash'), reg.get('password_iterations')):
            limite.falhou(ip(request), chave); log(u, 'ATUALIZACAO_SENHA_ERRADA', ''); return volta('A senha não confere.', 401)
        limite.acertou(ip(request), chave)
        if arquivo is None or not (arquivo.filename or '').strip(): return volta('Escolha o arquivo de atualização.')
        if entendi != '1': return volta('Marque a caixa confirmando que você entendeu.')
        nova = atualizacao.versao_do_nome(arquivo.filename); atual = atualizacao.versao_atual()
        if nova and atual and atualizacao.comparar(nova, atual) <= 0 and repetida != '1':
            return volta(f'Esse arquivo é da versão {nova}, e o Exato já está na versão {atual}. Se quiser instalar mesmo assim, marque "Instalar mesmo assim" e envie de novo.')
        try: exe = atualizacao.guardar(arquivo.file, arquivo.filename)
        except atualizacao.AtualizacaoErro as e: return volta(str(e))
        try: atualizacao.iniciar(exe, por=u.get('email', ''))
        except (atualizacao.AtualizacaoErro, OSError) as e: return volta(str(e) if isinstance(e, atualizacao.AtualizacaoErro) else 'Não consegui iniciar a atualização. Tente de novo.', 500)
        log(u, 'ATUALIZACAO_PEDIDA', f'{atual} -> {nova}')
        return pagina(request, 'atualizando.html', {'nova': nova, 'tela': 'atualizacao'}, user=u)

    @app.get('/backup', response_class=HTMLResponse)
    def backup_tela(request: Request, ok: str = '', erro: str = ''):
        u, r = _so_admin(request)
        if r: return r
        c = backup.cfg_de(motor.cfg); aviso_disco = ''; lista = []
        if str(c.get('destino') or '').strip():
            try: aviso_disco = backup.validar_destino(c['destino'])[1]
            except backup.BackupErro as e: aviso_disco = str(e)
            lista = backup.listar(c['destino'])
        return pagina(request, 'backup.html', {'restaurou': restauracao.ultimo_resultado(config.DADOS), 'c': c, 'lista': lista, 'aviso_disco': aviso_disco, 'rodando': backup.andamento['rodando'], 'etapa': backup.andamento['etapa'], 'ok': ok, 'erro': erro, 'dados': str(config.DADOS), 'tela': 'backup'}, user=u)

    # ------------------------------------------------------------ importar do Exato Central Fiscal (só administrador)
    @app.get('/importar', response_class=HTMLResponse)
    def importar_tela(request: Request, ok: str = '', erro: str = ''):
        u, r = _so_admin(request)
        if r: return r
        st = dict(motor.estado_importar); c = backup.cfg_de(motor.cfg)
        return pagina(request, 'importar.html', {'st': st, 'candidatos': importar.candidatos() if not st['rodando'] else [], 'backup_ok': bool(c.get('destino')), 'ok': ok, 'erro': erro, 'tela': 'importar'}, user=u)

    @app.post('/importar/iniciar')
    def importar_iniciar(request: Request, origem: str = Form(''), antes: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/importar', status_code=303)
        try: info = importar.analisar(origem)
        except ValueError as e: return RedirectResponse(_msg('/importar', 'erro', str(e)), status_code=303)
        if not motor.importar_central(origem.strip().strip('"'), antes_backup=(antes == '1'), por=u.get('email', '')): return RedirectResponse(_msg('/importar', 'erro', 'Já existe uma busca ou uma importação em andamento. Espere terminar.'), status_code=303)
        log(u, 'IMPORTACAO_CENTRAL', f"{info['tipo']} ({info['bytes'] // 1048576} MB)")
        return RedirectResponse(_msg('/importar', 'ok', 'Importação iniciada. Esta página se atualiza sozinha.'), status_code=303)

    @app.get('/backup/pastas')
    def backup_pastas(request: Request, caminho: str = '', zips: str = ''):
        u, r = _so_admin(request)
        if r: return JSONResponse({'erro': 'Entre no site como administrador.'}, status_code=403)
        try: return JSONResponse(backup.listar_pastas(caminho, zips=(zips == '1')), headers={'Cache-Control': 'no-store'})
        except backup.BackupErro as e: return JSONResponse({'erro': str(e)}, status_code=400, headers={'Cache-Control': 'no-store'})

    @app.get('/backup/restaurar', response_class=HTMLResponse)
    def backup_restaurar_tela(request: Request, arquivo: str = '', erro: str = ''):
        u, r = _so_admin(request)
        if r: return r
        c = backup.cfg_de(motor.cfg); item = next((x for x in backup.listar(c.get('destino') or '') if x['nome'] == arquivo), None)
        if not item: return RedirectResponse(_msg('/backup', 'erro', 'Essa cópia não foi encontrada na pasta de destino.'), status_code=303)
        return pagina(request, 'restaurar.html', {'item': item, 'erro': erro, 'tela': 'backup'}, user=u)

    @app.post('/backup/restaurar', response_class=HTMLResponse)
    def backup_restaurar_envio(request: Request, arquivo: str = Form(''), senha: str = Form(''), entendi: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/backup', status_code=303)
        c = backup.cfg_de(motor.cfg); item = next((x for x in backup.listar(c.get('destino') or '') if x['nome'] == arquivo), None)
        if not item: return RedirectResponse(_msg('/backup', 'erro', 'Essa cópia não foi encontrada na pasta de destino.'), status_code=303)
        def volta(msg, st=400): return pagina(request, 'restaurar.html', {'item': item, 'erro': msg, 'tela': 'backup'}, status=st, user=u)
        chave = f"restaurar{u['id']}"; falta = limite.bloqueado(ip(request), chave)
        if falta: return volta(f'Muitas tentativas. Tente de novo em {max(1, falta // 60)} minuto(s).', 429)
        reg = core.db_auth_get_user_by_id(u['id'])
        if not core._auth_verify_password(senha, reg.get('password_salt'), reg.get('password_hash'), reg.get('password_iterations')):
            limite.falhou(ip(request), chave); log(u, 'RESTAURACAO_SENHA_ERRADA', ''); return volta('A senha não confere.', 401)
        if entendi != '1': return volta('Marque a caixa confirmando que você entendeu.')
        limite.acertou(ip(request), chave)
        try: restauracao.pedir(config.DADOS, Path(c['destino']) / item['nome'], por=u.get('email', ''))
        except restauracao.RestauracaoErro as e: return volta(str(e))
        log(u, 'RESTAURACAO_PEDIDA', item['nome'])
        reinicia = bool(app.state.reiniciar)
        if reinicia: app.state.reiniciar()
        return pagina(request, 'restaurando.html', {'item': item, 'reinicia': reinicia, 'tela': 'backup'}, user=u)

    @app.post('/backup/salvar')
    def backup_salvar(request: Request, destino: str = Form(''), hora: str = Form('02:00'), manter: int = Form(7), ativo: str = Form(''), csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/backup', status_code=303)
        c = backup.cfg_de(motor.cfg)
        if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d', hora or ''): return RedirectResponse(_msg('/backup', 'erro', 'Hora inválida. Use o formato 02:00.'), status_code=303)
        try: pasta, _a = backup.validar_destino(destino)
        except backup.BackupErro as e: return RedirectResponse(_msg('/backup', 'erro', str(e)), status_code=303)
        c.update(destino=str(pasta), hora=hora, manter=max(2, min(60, int(manter or 7))), ativo=(ativo == '1')); motor.salvar_cfg(); log(u, 'BACKUP_CONFIG', f"{'ligado' if c['ativo'] else 'desligado'} {c['destino']}")
        return RedirectResponse(_msg('/backup', 'ok', 'Configuração salva.' + (' A cópia diária está ligada.' if c['ativo'] else ' A cópia diária está desligada.')), status_code=303)

    @app.post('/backup/agora')
    def backup_agora(request: Request, csrf: str = Form('')):
        u, r = _so_admin(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/backup', status_code=303)
        if backup.andamento['rodando']: return RedirectResponse(_msg('/backup', 'erro', 'Já existe uma cópia em andamento.'), status_code=303)
        if not str(backup.cfg_de(motor.cfg).get('destino') or '').strip(): return RedirectResponse(_msg('/backup', 'erro', 'Salve primeiro a pasta de destino.'), status_code=303)
        import threading
        threading.Thread(target=motor.fazer_backup, kwargs={'por': u.get('email', '')}, daemon=True, name='backup-manual').start(); log(u, 'BACKUP_AGORA', '')
        return RedirectResponse(_msg('/backup', 'ok', 'Cópia iniciada. Esta página se atualiza sozinha.'), status_code=303)

    # ------------------------------------------------------------ exportar XMLs em ZIP (com os eventos das notas)
    @app.get('/exportar', response_class=HTMLResponse)
    def exportar_tela(request: Request, empresa: str = '', de: str = '', ate: str = '', tipo: str = '', mov: str = '', desde: str = '', erro: str = '', ok: str = ''):
        u, r = exigir(request)
        if r: return r
        return pagina(request, 'exportar.html', {'empresas': empresas_lista(), 'jobs': exp.recentes(20), 'f': {'empresa': re.sub(r'\D', '', empresa), 'de': de, 'ate': ate, 'tipo': tipo if tipo in ROTULOS_TIPO else '', 'mov': mov, 'desde': desde},
                                                 'tipos_exp': list(ROTULOS_TIPO.items()), 'erro': erro, 'ok': ok, 'tela': 'exportar'}, user=u)

    @app.post('/exportar')
    async def exportar_pedir(request: Request):
        return await run_in_threadpool(_exportar_pedir, request, await request.form())          # ler o formulário é rápido; o resto roda fora do laço principal

    def _exportar_pedir(request, f):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, str(f.get('csrf') or '')): return RedirectResponse('/exportar', status_code=303)
        tipos = [t for t in f.getlist('tipo') if t in ROTULOS_TIPO] or None
        try: j = exp.pedir(str(f.get('empresa') or ''), str(f.get('de') or ''), str(f.get('ate') or ''), tipos, str(f.get('mov') or ''), str(f.get('formato') or 'organizado'), str(f.get('desde') or ''), u.get('email', ''))
        except exp.ExportarErro as e:
            return RedirectResponse(_msg('/exportar', 'erro', str(e)) + '&empresa=' + re.sub(r'\D', '', str(f.get('empresa') or '')), status_code=303)
        log(u, 'EXPORTAR_PEDIDO', f"{j['filtros']['empresa']} {j['filtros']['formato']} {j['id']}")
        return RedirectResponse(_msg('/exportar', 'ok', 'Gerando o ZIP. Quando ficar pronto, o botão Baixar aparece na lista.'), status_code=303)

    @app.get('/exportar/{jid}/zip')
    def exportar_zip(request: Request, jid: str):
        u, r = exigir(request)
        if r: return r
        p = exp.caminho_zip(jid); j = exp.ler(jid)
        if not p or not j: return PlainTextResponse('Arquivo não encontrado (ZIPs ficam disponíveis por 7 dias).', status_code=404)
        log(u, 'ZIP_BAIXADO', jid)
        fi = j['filtros']; nome = f"Exato_XML_{fi['empresa']}_que_faltavam.zip" if fi.get('chaves') else (f"Exato_XML_{fi['empresa']}_{(fi['de'] or 'inicio')}_{(fi['ate'] or 'hoje')}.zip" if not fi.get('desde') else f"Exato_XML_{fi['empresa']}_notas_novas.zip")
        return FileResponse(str(p), media_type='application/zip', filename=nome)

    @app.get('/exportar/estado')
    def exportar_estado(request: Request, jid: str = ''):
        u, r = exigir(request)
        if r: return Response('{}', status_code=401, media_type='application/json')
        import json
        j = exp.ler(jid) or {}
        return Response(json.dumps({k: j.get(k) for k in ('estado', 'total', 'feito', 'notas', 'eventos', 'canceladas', 'sem_evento', 'erro')}, ensure_ascii=False), media_type='application/json', headers={'Cache-Control': 'no-store'})

    # ------------------------------------------------------------ busca
    def pendentes():
        cfg = motor.cfg; oc = motivos.ultimas(str(core.DB_PATH))
        return [l['cnpj'] for l in situacao.linhas(str(core.DB_PATH), cfg, None, ocorrencias=oc, diagnostico={}) if l['pendentes']]

    @app.post('/busca/agora')
    def busca_agora(request: Request, empresa: str = Form(''), pendentes_so: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/situacao', status_code=303)
        only = [empresa] if empresa else (pendentes() if pendentes_so else None)
        if only is not None and not only: return RedirectResponse('/situacao', status_code=303)
        if agendador.disparar(only=only, manual=True): log(u, 'BUSCA_PEDIDA', (empresa or ('pendentes' if pendentes_so else 'todas'))[:40])
        return RedirectResponse('/situacao', status_code=303)

    @app.post('/busca/cancelar')
    def busca_cancelar(request: Request, csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if csrf_ok(request, csrf): motor.cancelar(); log(u, 'BUSCA_CANCELADA', '')
        return RedirectResponse('/situacao', status_code=303)

    @app.post('/busca/auto')
    def busca_auto(request: Request, ligar: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if csrf_ok(request, csrf): agendador.definir(ligar == '1'); log(u, 'BUSCA_AUTOMATICA', 'ligada' if ligar == '1' else 'desligada')
        return RedirectResponse('/situacao', status_code=303)

    @app.get('/busca/estado')
    def busca_estado(request: Request):
        u, r = exigir(request)
        if r: return Response('{}', status_code=401, media_type='application/json')
        import json
        e = dict(motor.estado); e['progresso'] = core.busca_progresso_texto() if e.get('rodando') else ''; e['auto'] = agendador.ligado(); e['proxima'] = agendador.proxima(); e['andamento'] = motor.and_foto()
        return Response(json.dumps(e, ensure_ascii=False), media_type='application/json', headers={'Cache-Control': 'no-store'})

    # ------------------------------------------------------------ busca manual (uma empresa, tipos escolhidos)
    TIPOS_BUSCA = (('nfe', 'NF-e'), ('nfce', 'NFC-e'), ('cte', 'CT-e'), ('nfse', 'NFS-e'))

    @app.get('/buscar', response_class=HTMLResponse)
    def buscar_tela(request: Request, empresa: str = '', erro: str = '', ok: str = ''):
        u, r = exigir(request)
        if r: return r
        d = re.sub(r'\D', '', empresa); linha = None; resumo = None
        if len(d) == 14:
            cfg = motor.cfg; oc = motivos.ultimas(str(core.DB_PATH))
            for l in situacao.linhas(str(core.DB_PATH), cfg, None, ocorrencias=oc, diagnostico={}, acessos=dict(cfg.get('nfse_acesso') or {})):
                if l['cnpj'] == d: linha = l; l['cnpj_fmt'] = core._format_cnpj(d); l['certificado'] = cofre.info(d) or next((cofre.info(i) for i in cofre.ids_escritorio()), None); l['cert_proprio'] = bool(cofre.info(d))
        resumo = motor.estado.get('resumo') if not motor.estado.get('rodando') else None
        return pagina(request, 'buscar.html', {'empresas': empresas_lista(), 'sel': d, 'l': linha, 'tipos': situacao.TIPOS, 'tipos_busca': TIPOS_BUSCA, 'resumo': resumo, 'rodando': bool(motor.estado['rodando']), 'erro': erro, 'ok': ok, 'hoje': time.strftime('%Y-%m-%d'), 'tela': 'buscar'}, user=u)

    @app.post('/buscar/manual')
    async def buscar_manual(request: Request):
        return await run_in_threadpool(_buscar_manual, request, await request.form())

    def _buscar_manual(request, f):
        u, r = exigir(request)
        if r: return r
        csrf = str(f.get('csrf') or '')
        if not csrf_ok(request, csrf): return RedirectResponse('/buscar', status_code=303)
        d = re.sub(r'\D', '', str(f.get('empresa') or ''))
        if len(d) != 14 or not core._is_valid_cnpj(d): return RedirectResponse(_msg('/buscar', 'erro', 'Escolha a empresa.'), status_code=303)
        tipos = tuple(t for t, _ in TIPOS_BUSCA if t in f.getlist('tipo'))
        if not tipos: return RedirectResponse(_msg('/buscar', 'erro', 'Marque pelo menos um tipo de nota.') + '&empresa=' + d, status_code=303)
        modo = str(f.get('modo') or 'continuar'); recomecar = modo == 'recomecar'; de = ate = None
        if modo == 'data':
            import datetime as _dt
            try: de = _dt.date.fromisoformat(str(f.get('de') or ''))
            except ValueError: return RedirectResponse(_msg('/buscar', 'erro', 'Informe a data inicial (a partir de quando buscar).') + '&empresa=' + d, status_code=303)
            try: ate = _dt.date.fromisoformat(str(f.get('ate'))) if str(f.get('ate') or '').strip() else None
            except ValueError: return RedirectResponse(_msg('/buscar', 'erro', 'A data final não é válida.') + '&empresa=' + d, status_code=303)
            if de > _dt.date.today(): return RedirectResponse(_msg('/buscar', 'erro', 'A data inicial não pode ser no futuro.') + '&empresa=' + d, status_code=303)
            if ate and ate < de: return RedirectResponse(_msg('/buscar', 'erro', 'A data final não pode ser antes da inicial.') + '&empresa=' + d, status_code=303)
        if recomecar and not f.get('confirmo'): return RedirectResponse(_msg('/buscar', 'erro', 'Para buscar desde o começo, marque a confirmação: pode demorar bastante.') + '&empresa=' + d, status_code=303)
        if not motor.certificado_para(d) and not cofre.ids_escritorio(): return RedirectResponse(_msg('/buscar', 'erro', 'Esta empresa não tem certificado A1 guardado (nem o do escritório). Envie em Certificados A1.') + '&empresa=' + d, status_code=303)
        zip_formato = (str(f.get('zip_formato') or 'organizado') if str(f.get('zip_auto') or '') == '1' else None)
        if zip_formato not in (None, 'organizado', 'dominio'): zip_formato = 'organizado'
        if not agendador.disparar(only=[d], manual=True, tipos=tipos, recomecar=recomecar, de=de, ate=ate, zip_formato=zip_formato): return RedirectResponse(_msg('/buscar', 'erro', 'Já existe uma busca em andamento. Espere terminar ou cancele.') + '&empresa=' + d, status_code=303)
        log(u, 'BUSCA_MANUAL', f"{d} {','.join(tipos)} {modo}" + (f" {de}..{ate or ''}" if de else '') + (f' zip={zip_formato}' if zip_formato else ''))
        return RedirectResponse(_msg('/buscar', 'ok', 'Busca iniciada. O andamento aparece abaixo.') + '&empresa=' + d, status_code=303)

    # ------------------------------------------------------------ auditoria
    def _msg(url, tipo, texto):
        from urllib.parse import quote
        return f'{url}?{tipo}=' + quote(texto)

    # ------------------------------------------------------------ conferência do crédito do Simples (compras)
    def _periodo_mes_anterior():
        import calendar
        hoje = time.localtime(); ant = time.localtime(time.mktime((hoje.tm_year, hoje.tm_mon, 1, 0, 0, 0, 0, 0, -1)) - 86400)
        return f'{ant.tm_year}-{ant.tm_mon:02d}-01', f'{ant.tm_year}-{ant.tm_mon:02d}-{calendar.monthrange(ant.tm_year, ant.tm_mon)[1]:02d}'

    @app.get('/credito-simples', response_class=HTMLResponse)
    def credito_tela(request: Request, ok: str = '', erro: str = '', empresa: str = '', de: str = '', ate: str = ''):
        u, r = exigir(request)
        if r: return r
        ini, fim = _periodo_mes_anterior()
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', de or '') and re.fullmatch(r'\d{4}-\d{2}-\d{2}', ate or ''): ini, fim = de, ate
        return pagina(request, 'credito_simples.html', {'empresas': empresas_lista(), 'hist': cs.historico(15, re.sub(r'\D', '', empresa)), 'ok': ok, 'erro': erro, 'ini': ini, 'fim': fim, 'f_empresa': empresa, 'avisos': list(reversed((motor.cfg.get('credito_aviso') or {}).get('itens') or []))[:100], 'tela': 'credito'}, user=u)

    @app.post('/credito-simples')
    def credito_conferir(request: Request, empresa: str = Form(''), de: str = Form(''), ate: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse(_msg('/credito-simples', 'erro', 'A página expirou. Tente de novo.'), status_code=303)
        d = re.sub(r'\D', '', empresa)
        if len(d) != 14 or not core._is_valid_cnpj(d): return RedirectResponse(_msg('/credito-simples', 'erro', 'Escolha a empresa.'), status_code=303)
        de = de if re.fullmatch(r'\d{4}-\d{2}-\d{2}', de or '') else ''; ate = ate if re.fullmatch(r'\d{4}-\d{2}-\d{2}', ate or '') else ''
        if not de or not ate or de > ate: return RedirectResponse(_msg('/credito-simples', 'erro', 'Informe o período (De e Até).'), status_code=303)
        def trabalho(avisar):
            res = cs.conferir(d, de, ate, progresso=avisar); log(u, 'CREDITO_SIMPLES', f"{res['id']} lidas={res['lidas']}"); return '/credito-simples/' + res['id']
        tid = tarefas.iniciar('Conferindo o crédito do Simples', trabalho, u['id'], voltar='/credito-simples', chave='credito:' + d)          # empresa grande: responde na hora
        if not tid: return RedirectResponse(_msg('/credito-simples', 'erro', 'Já existe uma conferência dessa empresa em andamento. Espere terminar.'), status_code=303)
        return RedirectResponse('/tarefa/' + tid, status_code=303)

    @app.post('/credito-simples/avisos/dispensar')
    def credito_dispensar(request: Request, csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if csrf_ok(request, csrf):
            n = len((motor.cfg.get('credito_aviso') or {}).get('itens') or []); motor.cfg.setdefault('credito_aviso', {})['itens'] = []; motor.salvar_cfg(); log(u, 'CREDITO_SIMPLES_AVISOS_DISPENSADOS', str(n))
        return RedirectResponse(_msg('/credito-simples', 'ok', 'Avisos dispensados.'), status_code=303)

    @app.get('/credito-simples/{aid}', response_class=HTMLResponse)
    def credito_resultado(request: Request, aid: str, grupo: str = ''):
        u, r = exigir(request)
        if r: return r
        res = cs.ler(aid)
        if not res: return RedirectResponse(_msg('/credito-simples', 'erro', 'Conferência não encontrada.'), status_code=303)
        grupo = grupo if grupo in cs.GRUPOS else ''
        linhas = [x for x in res['linhas'] if (x['grupo'] == grupo if grupo else x['grupo'] in ('divergente', 'incompleto'))]
        return pagina(request, 'credito_simples_resultado.html', {'a': res, 'linhas': linhas[:500], 'total_linhas': len(linhas), 'grupo': grupo, 'rotulo': cs.ROTULO, 'motivo': cs.MOTIVO, 'cnpj_fmt': core._format_cnpj(res['cnpj']), 'tela': 'credito'}, user=u)

    @app.get('/credito-simples/{aid}/fornecedor', response_class=HTMLResponse)
    def credito_fornecedor(request: Request, aid: str, cnpj: str = ''):
        u, r = exigir(request)
        if r: return r
        res = cs.ler(aid); d = re.sub(r'\D', '', cnpj)
        texto = cs.texto_fornecedor(res, d, u.get('name', '')) if res else ''
        if not texto: return RedirectResponse(_msg('/credito-simples', 'erro', 'Não há nota para corrigir desse fornecedor.'), status_code=303)
        return pagina(request, 'credito_fornecedor.html', {'a': res, 'texto': texto, 'forn': cs.fornecedores_a_corrigir(res)[d], 'tela': 'credito'}, user=u)

    @app.get('/credito-simples/{aid}/textos.txt')
    def credito_textos(request: Request, aid: str):
        u, r = exigir(request)
        if r: return r
        res = cs.ler(aid); texto = cs.todos_os_textos(res, u.get('name', '')) if res else ''
        if not texto: return PlainTextResponse('Não há nota para corrigir.', status_code=404)
        log(u, 'CREDITO_SIMPLES_TEXTOS', aid)
        return Response(texto.encode('utf-8'), media_type='text/plain; charset=utf-8', headers={'Content-Disposition': f'attachment; filename="Textos_para_fornecedores_{res["cnpj"]}_{res["de"]}_{res["ate"]}.txt"'})

    @app.get('/credito-simples/{aid}/pdf')
    def credito_pdf(request: Request, aid: str):
        u, r = exigir(request)
        if r: return r
        res = cs.ler(aid)
        if not res: return PlainTextResponse('Conferência não encontrada.', status_code=404)
        tmp = cs.pasta() / (aid + '.pdf'); pdf_credito.gerar(res, tmp, core); log(u, 'CREDITO_SIMPLES_PDF', aid)
        return FileResponse(str(tmp), media_type='application/pdf', filename=f"Credito_Simples_{res['cnpj']}_{res['de']}_{res['ate']}.pdf")

    @app.get('/credito-simples/{aid}/xlsx')
    def credito_xlsx(request: Request, aid: str):
        u, r = exigir(request)
        if r: return r
        res = cs.ler(aid)
        if not res: return PlainTextResponse('Conferência não encontrada.', status_code=404)
        tmp = cs.pasta() / (aid + '.xlsx'); cs.gravar_xlsx(res, tmp); log(u, 'CREDITO_SIMPLES_XLSX', aid)
        return FileResponse(str(tmp), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', filename=f"Credito_Simples_{res['cnpj']}_{res['de']}_{res['ate']}.xlsx")

    @app.get('/auditoria', response_class=HTMLResponse)
    def auditoria_tela(request: Request, ok: str = '', erro: str = '', empresa: str = ''):
        u, r = exigir(request)
        if r: return r
        hoje = time.localtime(); ini_mes = time.mktime((hoje.tm_year, hoje.tm_mon, 1, 0, 0, 0, 0, 0, -1)) - 86400
        ant = time.localtime(ini_mes); import calendar
        ini = f'{ant.tm_year}-{ant.tm_mon:02d}-01'; fim = f'{ant.tm_year}-{ant.tm_mon:02d}-{calendar.monthrange(ant.tm_year, ant.tm_mon)[1]:02d}'
        return pagina(request, 'auditoria.html', {'empresas': empresas_lista(), 'hist': aud.historico(60, empresa), 'hist_dominio': add.historico(15, re.sub(r'\D', '', empresa)), 'hist_completa': acp.historico(15, re.sub(r'\D', '', empresa)), 'ok': ok, 'erro': erro, 'ini': ini, 'fim': fim, 'f_empresa': empresa, 'tela': 'auditoria'}, user=u)

    @app.post('/auditoria')
    def auditoria_enviar(request: Request, empresa: str = Form(''), de: str = Form(''), ate: str = Form(''), tipo_nfe: str = Form(''), tipo_nfce: str = Form(''), movimento: str = Form(''),
                               csrf: str = Form(''), arquivos: list[UploadFile] = File(default=[])):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse(_msg('/auditoria', 'erro', 'A página expirou. Tente de novo.'), status_code=303)
        arqs = [a for a in (arquivos or []) if a and a.filename]
        if not arqs or len(arqs) > aud.MAX_ARQUIVOS: return RedirectResponse(_msg('/auditoria', 'erro', f'Envie de 1 a {aud.MAX_ARQUIVOS} arquivos Excel (.xlsx) do SAT.'), status_code=303)
        import tempfile, shutil
        tmp = Path(tempfile.mkdtemp(prefix='exato_aud_', dir=str(config.DADOS))); entregue = False
        try:
            caminhos = []
            for i, a in enumerate(arqs, 1):
                if not str(a.filename).lower().endswith('.xlsx'): return RedirectResponse(_msg('/auditoria', 'erro', f'"{a.filename}" não é um Excel (.xlsx) do SAT.'), status_code=303)
                dados = a.file.read(aud.MAX_ARQUIVO + 1)
                if len(dados) > aud.MAX_ARQUIVO: return RedirectResponse(_msg('/auditoria', 'erro', f'"{a.filename}" é grande demais.'), status_code=303)
                p = tmp / f'sat_{i}.xlsx'; p.write_bytes(dados); caminhos.append(p)
            fams = [f for f, v in (('nfe', tipo_nfe), ('nfce', tipo_nfce)) if v]; email = u.get('email', '')
            def trabalho(avisar):
                try:
                    res = aud.auditar(empresa, caminhos, fams, de, ate, email, progresso=avisar, movimento=movimento)
                    log(u, 'AUDITORIA_FEITA', f"{res['id']} {res['status']}"); return '/auditoria/' + res['id']
                except aud.AuditoriaErro as e: raise tf.TarefaErro(str(e), '/auditoria')
                finally: shutil.rmtree(tmp, ignore_errors=True)
            tid = tarefas.iniciar('Auditando as notas', trabalho, u['id'], voltar='/auditoria', chave='auditoria:' + re.sub(r'\D', '', empresa))
            if not tid: return RedirectResponse(_msg('/auditoria', 'erro', 'Já existe uma auditoria dessa empresa em andamento. Espere terminar.'), status_code=303)
            entregue = True; return RedirectResponse('/tarefa/' + tid, status_code=303)          # responde na hora: a página de andamento acompanha
        finally:
            if not entregue: shutil.rmtree(tmp, ignore_errors=True)

    # ------------------------------------------------------------ auditoria com a Domínio (notas lançadas, em PDF)
    @app.post('/auditoria-dominio')
    def auditoria_dominio_enviar(request: Request, empresa: str = Form(''), tipo_nfe: str = Form(''), tipo_nfce: str = Form(''), csrf: str = Form(''), arquivos: list[UploadFile] = File(default=[])):
        u, r = exigir(request)
        if r: return r
        def erro(msg): return RedirectResponse(_msg('/auditoria', 'erro', msg) + '#dominio', status_code=303)
        if not csrf_ok(request, csrf): return erro('A página expirou. Tente de novo.')
        arqs = [a for a in (arquivos or []) if a and a.filename]
        if not arqs or len(arqs) > 2: return erro('Anexe 1 ou 2 PDFs do relatório da Domínio (um de entradas e/ou um de saídas).')
        import tempfile, shutil
        tmp = Path(tempfile.mkdtemp(prefix='exato_add_', dir=str(config.DADOS))); entregue = False
        try:
            caminhos = []
            for i, a in enumerate(arqs, 1):
                if not str(a.filename).lower().endswith('.pdf'): return erro(f'"{a.filename}" não é um PDF.')
                dados = a.file.read(60 * 1024 * 1024 + 1)
                if len(dados) > 60 * 1024 * 1024: return erro(f'"{a.filename}" é grande demais.')
                pth = tmp / f'dominio_{i}.pdf'; pth.write_bytes(dados); caminhos.append(pth)
            fams = [f for f, v in (('nfe', tipo_nfe), ('nfce', tipo_nfce)) if v]; email = u.get('email', '')
            def trabalho(avisar):
                try:
                    res = add.auditar(empresa, caminhos, fams, email, progresso=avisar)
                    log(u, 'AUDITORIA_DOMINIO_FEITA', f"{res['id']} {res['status']}"); return '/auditoria-dominio/' + res['id']
                except add.AuditoriaDominioErro as e: raise tf.TarefaErro(str(e), '/auditoria')
                finally: shutil.rmtree(tmp, ignore_errors=True)
            tid = tarefas.iniciar('Comparando com a Domínio', trabalho, u['id'], voltar='/auditoria', chave='auditoria-dominio:' + re.sub(r'\D', '', empresa))
            if not tid: return erro('Já existe uma comparação dessa empresa em andamento. Espere terminar.')
            entregue = True; return RedirectResponse('/tarefa/' + tid, status_code=303)
        finally:
            if not entregue: shutil.rmtree(tmp, ignore_errors=True)

    @app.get('/auditoria-dominio/{aid}', response_class=HTMLResponse)
    def auditoria_dominio_resultado(request: Request, aid: str, situacao: str = '', mov: str = ''):
        u, r = exigir(request)
        if r: return r
        res = add.ler(aid)
        if not res: return PlainTextResponse('Comparação não encontrada.', status_code=404)
        padrao = not situacao
        linhas = [l for l in res['linhas'] if (l['situacao'] not in ('Conferida', 'Outro tipo de nota') if padrao else l['situacao'] == situacao) and (not mov or l['mov'] == mov)]
        movs = sorted({l['mov'] for l in res['linhas']})
        ids = {}
        chaves = [l['chave'] for l in linhas[:500] if l.get('chave')]
        if chaves:
            con = sqlite3.connect(str(core.DB_PATH), timeout=30)
            try: ids = {k: d for k, d in con.execute("SELECT access_key, doc_id FROM documents WHERE cnpj=? AND COALESCE(status,'')<>'Evento' AND access_key IN (SELECT value FROM json_each(?))", (res['cnpj'], json.dumps(chaves)))}
            finally: con.close()
        return pagina(request, 'auditoria_dominio_resultado.html', {'a': res, 'linhas': linhas[:500], 'total_linhas': len(linhas), 'f_situacao': situacao, 'f_mov': mov, 'movs': movs, 'ids': ids, 'situacoes': add.SITUACOES,
                      'cnpj_fmt': core._format_cnpj(res['cnpj']), 'nao_lancadas': len(add.chaves_nao_lancadas(res)), 'tela': 'auditoria'}, user=u)

    @app.get('/auditoria-dominio/{aid}/pdf')
    def auditoria_dominio_pdf(request: Request, aid: str):
        u, r = exigir(request)
        if r: return r
        p = add.caminho_pdf(aid)
        if not p: return PlainTextResponse('Comparação não encontrada.', status_code=404)
        log(u, 'AUDITORIA_DOMINIO_PDF', aid)
        return FileResponse(str(p), media_type='application/pdf', filename=f'Auditoria_Dominio_{aid}.pdf')

    @app.post('/auditoria-dominio/{aid}/zip-nao-lancados')
    def auditoria_dominio_zip(request: Request, aid: str, formato: str = Form('dominio'), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        res = add.ler(aid)
        if not res: return PlainTextResponse('Comparação não encontrada.', status_code=404)
        if not csrf_ok(request, csrf): return RedirectResponse('/auditoria-dominio/' + aid, status_code=303)
        chaves = add.chaves_nao_lancadas(res)
        if not chaves: return RedirectResponse(_msg('/auditoria-dominio/' + aid, 'erro', 'Não há XML sem lançar nesta comparação.'), status_code=303)
        try: j = exp.pedir(res['cnpj'], formato=formato if formato in ('organizado', 'dominio') else 'dominio', por=u.get('email', ''), chaves=chaves)
        except exp.ExportarErro as e: return RedirectResponse(_msg('/auditoria-dominio/' + aid, 'erro', str(e)), status_code=303)
        log(u, 'AUDITORIA_DOMINIO_ZIP', f'{aid} {len(chaves)} nota(s) {j["id"]}')
        return RedirectResponse(_msg('/exportar', 'ok', f'Gerando o ZIP só dos {len(chaves)} XML que não foram lançados. Quando ficar pronto, o botão Baixar aparece na lista.'), status_code=303)

    # ------------------------------------------------------------ auditoria completa: SAT > Domínio > XML
    @app.post('/auditoria-completa')
    def auditoria_completa_enviar(request: Request, empresa: str = Form(''), de: str = Form(''), ate: str = Form(''), tipo_nfe: str = Form(''), tipo_nfce: str = Form(''), csrf: str = Form(''),
                                  excels: list[UploadFile] = File(default=[]), pdfs: list[UploadFile] = File(default=[])):
        u, r = exigir(request)
        if r: return r
        def erro(msg): return RedirectResponse(_msg('/auditoria', 'erro', msg) + '#completa', status_code=303)
        if not csrf_ok(request, csrf): return erro('A página expirou. Tente de novo.')
        xs = [a for a in (excels or []) if a and a.filename]; ps = [a for a in (pdfs or []) if a and a.filename]
        if not xs or len(xs) > aud.MAX_ARQUIVOS: return erro(f'Envie de 1 a {aud.MAX_ARQUIVOS} arquivos Excel (.xlsx) do SAT.')
        if not ps or len(ps) > 2: return erro('Anexe 1 ou 2 PDFs da Domínio (um de entradas e/ou um de saídas).')
        import tempfile, shutil
        tmp = Path(tempfile.mkdtemp(prefix='exato_acp_', dir=str(config.DADOS))); entregue = False
        try:
            cx, cp = [], []
            for i, a in enumerate(xs, 1):
                if not str(a.filename).lower().endswith('.xlsx'): return erro(f'"{a.filename}" não é um Excel (.xlsx) do SAT.')
                dados = a.file.read(aud.MAX_ARQUIVO + 1)
                if len(dados) > aud.MAX_ARQUIVO: return erro(f'"{a.filename}" é grande demais.')
                pth = tmp / f'sat_{i}.xlsx'; pth.write_bytes(dados); cx.append(pth)
            for i, a in enumerate(ps, 1):
                if not str(a.filename).lower().endswith('.pdf'): return erro(f'"{a.filename}" não é um PDF.')
                dados = a.file.read(60 * 1024 * 1024 + 1)
                if len(dados) > 60 * 1024 * 1024: return erro(f'"{a.filename}" é grande demais.')
                pth = tmp / f'dominio_{i}.pdf'; pth.write_bytes(dados); cp.append(pth)
            fams = [f for f, v in (('nfe', tipo_nfe), ('nfce', tipo_nfce)) if v]; email = u.get('email', '')
            def trabalho(avisar):
                try:
                    res = acp.auditar(empresa, cx, cp, fams, de, ate, email, progresso=avisar)
                    log(u, 'AUDITORIA_COMPLETA_FEITA', f"{res['id']} {res['status']}"); return '/auditoria-completa/' + res['id']
                except acp.AuditoriaCompletaErro as e: raise tf.TarefaErro(str(e), '/auditoria')
                finally: shutil.rmtree(tmp, ignore_errors=True)
            tid = tarefas.iniciar('Auditoria completa (SAT, Domínio e XML)', trabalho, u['id'], voltar='/auditoria', chave='auditoria-completa:' + re.sub(r'\D', '', empresa))
            if not tid: return erro('Já existe uma auditoria completa dessa empresa em andamento. Espere terminar.')
            entregue = True; return RedirectResponse('/tarefa/' + tid, status_code=303)
        finally:
            if not entregue: shutil.rmtree(tmp, ignore_errors=True)

    @app.get('/auditoria-completa/{aid}', response_class=HTMLResponse)
    def auditoria_completa_resultado(request: Request, aid: str, situacao: str = '', mov: str = ''):
        u, r = exigir(request)
        if r: return r
        res = acp.ler(aid)
        if not res: return PlainTextResponse('Auditoria não encontrada.', status_code=404)
        linhas = [l for l in res['linhas'] if (l['situacao'] != 'Tudo certo' if not situacao else l['situacao'] == situacao) and (not mov or l['mov'] == mov)]
        movs = sorted({l['mov'] for l in res['linhas'] if l['mov']}); ids = {}
        ch = [l['chave'] for l in linhas[:500] if l.get('chave')]
        if ch:
            con = sqlite3.connect(str(core.DB_PATH), timeout=30)
            try: ids = {k: d for k, d in con.execute("SELECT access_key, doc_id FROM documents WHERE cnpj=? AND COALESCE(status,'')<>'Evento' AND access_key IN (SELECT value FROM json_each(?))", (res['cnpj'], json.dumps(ch)))}
            finally: con.close()
        return pagina(request, 'auditoria_completa_resultado.html', {'a': res, 'linhas': linhas[:500], 'total_linhas': len(linhas), 'f_situacao': situacao, 'f_mov': mov, 'movs': movs, 'ids': ids, 'situacoes': acp.SITUACOES, 'explica': acp.EXPLICA,
                      'cnpj_fmt': core._format_cnpj(res['cnpj']), 'nao_lancadas': len(acp.chaves(res, 'Não lançada na Domínio')), 'sem_xml': res['contagem']['Lançada sem XML'] + res['contagem']['Só no SAT'], 'tela': 'auditoria'}, user=u)

    @app.get('/auditoria-completa/{aid}/pdf')
    def auditoria_completa_pdf(request: Request, aid: str):
        u, r = exigir(request)
        if r: return r
        p = acp.caminho_pdf(aid)
        if not p: return PlainTextResponse('Auditoria não encontrada.', status_code=404)
        log(u, 'AUDITORIA_COMPLETA_PDF', aid)
        return FileResponse(str(p), media_type='application/pdf', filename=f'Auditoria_Completa_{aid}.pdf')

    @app.post('/auditoria-completa/{aid}/zip-nao-lancadas')
    def auditoria_completa_zip(request: Request, aid: str, formato: str = Form('dominio'), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        res = acp.ler(aid)
        if not res: return PlainTextResponse('Auditoria não encontrada.', status_code=404)
        if not csrf_ok(request, csrf): return RedirectResponse('/auditoria-completa/' + aid, status_code=303)
        ch = acp.chaves(res, 'Não lançada na Domínio')
        if not ch: return RedirectResponse(_msg('/auditoria-completa/' + aid, 'erro', 'Não há nota com XML sem lançar nesta auditoria.'), status_code=303)
        try: j = exp.pedir(res['cnpj'], formato=formato if formato in ('organizado', 'dominio') else 'dominio', por=u.get('email', ''), chaves=ch)
        except exp.ExportarErro as e: return RedirectResponse(_msg('/auditoria-completa/' + aid, 'erro', str(e)), status_code=303)
        log(u, 'AUDITORIA_COMPLETA_ZIP', f'{aid} {len(ch)} nota(s) {j["id"]}')
        return RedirectResponse(_msg('/exportar', 'ok', f'Gerando o ZIP só das {len(ch)} notas que ainda não foram lançadas. Quando ficar pronto, o botão Baixar aparece na lista.'), status_code=303)

    @app.get('/tarefa/{tid}', response_class=HTMLResponse)
    def tarefa_tela(request: Request, tid: str):
        u, r = exigir(request)
        if r: return r
        t = tarefas.estado(tid, u['id'], u.get('role') == 'admin')
        if not t: return RedirectResponse('/situacao', status_code=303)
        return pagina(request, 'tarefa.html', {'t': t, 'tela': 'auditoria' if t['voltar'].startswith('/auditoria') else ('manifestacao' if t['voltar'].startswith('/manifestacao') else '')}, user=u)

    @app.get('/tarefa/{tid}/estado')
    def tarefa_estado(request: Request, tid: str):
        u, r = exigir(request)
        if r: return JSONResponse({'erro': 'Entre de novo.'}, status_code=401)
        t = tarefas.estado(tid, u['id'], u.get('role') == 'admin')
        if not t: return JSONResponse({'erro': 'Tarefa não encontrada.'}, status_code=404, headers={'Cache-Control': 'no-store'})
        return JSONResponse(t, headers={'Cache-Control': 'no-store'})

    @app.get('/auditoria/{aid}', response_class=HTMLResponse)
    def auditoria_resultado(request: Request, aid: str, situacao: str = '', mov: str = ''):
        u, r = exigir(request)
        if r: return r
        res = aud.ler(aid)
        if not res: return PlainTextResponse('Auditoria não encontrada.', status_code=404)
        mov = mov if mov in ('Entrada', 'Saída') else ''
        linhas = [l for l in res['linhas'] if (not situacao or l['situacao'] == situacao) and (not mov or l.get('mov') == mov)]
        por_mov = {m: sum(1 for l in res['linhas'] if l.get('mov') == m) for m in ('Entrada', 'Saída')}          # auditorias antigas não têm o movimento: o filtro só aparece quando há
        return pagina(request, 'auditoria_resultado.html', {'a': res, 'rodando': bool(motor.estado['rodando']), 'linhas': linhas[:600], 'total_linhas': len(linhas), 'f_situacao': situacao, 'f_mov': mov, 'por_mov': por_mov, 'chegaram': len(_faltavam_e_chegaram(res)), 'total_faltavam': len({i['chave'] for i in res.get('faltantes', [])} | set(res.get('faltaram_antes') or [])), 'cnpj_fmt': core._format_cnpj(res['cnpj']), 'tela': 'auditoria'}, user=u)

    def _faltavam_e_chegaram(res):
        """Chaves das notas que FALTAVAM nesta auditoria (ou na que ela refez) e que agora têm XML no Exato."""
        chaves = sorted({i['chave'] for i in res.get('faltantes', []) if i.get('chave')} | set(res.get('faltaram_antes') or []))
        if not chaves: return []
        con = sqlite3.connect(str(core.DB_PATH), timeout=30)
        try: return sorted(r[0] for r in con.execute("SELECT DISTINCT access_key FROM documents WHERE cnpj=? AND COALESCE(status,'')<>'Evento' AND access_key IN (SELECT value FROM json_each(?))", (res['cnpj'], json.dumps(chaves))))
        finally: con.close()

    @app.post('/auditoria/{aid}/zip-faltantes')
    def auditoria_zip_faltantes(request: Request, aid: str, formato: str = Form('organizado'), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        res = aud.ler(aid)
        if not res: return PlainTextResponse('Auditoria não encontrada.', status_code=404)
        if not csrf_ok(request, csrf): return RedirectResponse('/auditoria/' + aid, status_code=303)
        chegaram = _faltavam_e_chegaram(res)
        if not chegaram: return RedirectResponse(_msg('/auditoria/' + aid, 'erro', 'Nenhum dos XML que faltavam chegou ao Exato ainda.'), status_code=303)
        try: j = exp.pedir(res['cnpj'], formato=formato if formato in ('organizado', 'dominio') else 'organizado', por=u.get('email', ''), chaves=chegaram)
        except exp.ExportarErro as e: return RedirectResponse(_msg('/auditoria/' + aid, 'erro', str(e)), status_code=303)
        log(u, 'AUDITORIA_ZIP_FALTANTES', f"{aid} {len(chegaram)} nota(s) {j['id']}")
        return RedirectResponse(_msg('/exportar', 'ok', f'Gerando o ZIP só dos {len(chegaram)} XML que faltavam. Quando ficar pronto, o botão Baixar aparece na lista.'), status_code=303)

    @app.get('/auditoria/{aid}/pdf')
    def auditoria_pdf(request: Request, aid: str):
        u, r = exigir(request)
        if r: return r
        p = aud.caminho_pdf(aid)
        if not p: return PlainTextResponse('Auditoria não encontrada.', status_code=404)
        log(u, 'AUDITORIA_PDF_BAIXADO', aid)
        return FileResponse(str(p), media_type='application/pdf', filename=p.name)

    def _tarefa_faltantes(aid, email, liberar=True):
        """Em segundo plano: busca só os XMLs que faltam e, se achou algum, refaz a auditoria com os mesmos Excels."""
        try:
            res = aud.ler(aid); cnpj = res['cnpj']; cid = motor.certificado_para(cnpj)
            motor.estado.update(empresa=res['empresa'], indice=1, total=1)
            if cid is None:
                aud.atualizar(aid, busca={'em': time.strftime('%Y-%m-%dT%H:%M:%S'), 'mensagem': 'Esta empresa não tem certificado A1 guardado no site (nem o do escritório). Envie o certificado na tela Certificados A1.', 'nova': ''}); return
            with cofre.usar(cid) as thumb: r = motor.buscar_faltantes(cnpj, res['faltantes'], thumb)
            total = len(res['faltantes']); restam = len(r.get('restam') or []); achadas = max(0, total - restam)
            partes = [f'{achadas} de {total} XML encontrado(s)' if not r.get('cancelado') else 'Busca cancelada']
            if restam: partes.append(f'{restam} ainda sem XML (a SEFAZ não entregou)')
            partes += r.get('esperar') or []; partes += r.get('erros') or []
            nova = ''
            if r.get('novos'):
                try: nova = aud.auditar(cnpj, aud.excels_guardados(aid), res['tipos'], res['periodo'][0], res['periodo'][1], email, movimento=res.get('movimento', ''))['id']
                except Exception: nova = ''
            aud.atualizar(aid, busca={'em': time.strftime('%Y-%m-%dT%H:%M:%S'), 'mensagem': ' • '.join(partes), 'nova': nova})
            if nova: aud.atualizar(nova, faltaram_antes=sorted({i['chave'] for i in res.get('faltantes', [])} | set(res.get('faltaram_antes') or [])))          # a auditoria refeita lembra o que faltava (para o ZIP só desses XML)
        except Exception as exc:
            try: core.log_exception('Web: auditoria (buscar o que falta)', __import__('sys').exc_info())
            except Exception: pass
            aud.atualizar(aid, busca={'em': time.strftime('%Y-%m-%dT%H:%M:%S'), 'mensagem': 'A busca não foi concluída. O detalhe foi guardado para o suporte.', 'nova': ''})
        finally:
            if liberar: motor.estado.update(rodando=False, empresa=''); motor._trava.release()          # dentro de uma rodada (fila de prioridade) quem libera é a rodada

    @app.post('/auditoria/{aid}/buscar-faltantes')
    def auditoria_buscar_faltantes(request: Request, aid: str, csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        res = aud.ler(aid)
        if not res: return PlainTextResponse('Auditoria não encontrada.', status_code=404)
        if csrf_ok(request, csrf) and res.get('faltantes'):
            if motor.reservar():
                motor._cancelar.clear(); log(u, 'AUDITORIA_BUSCAR_FALTANTES', aid)
                import threading; threading.Thread(target=_tarefa_faltantes, args=(aid, u.get('email', '')), daemon=True, name='auditoria-busca').start()
            else:          # já há uma busca (a automática, por exemplo): este pedido passa na frente das empresas que ainda faltam e roda assim que a empresa atual terminar
                log(u, 'AUDITORIA_BUSCAR_FALTANTES_FILA', aid)
                aud.atualizar(aid, busca={'em': time.strftime('%Y-%m-%dT%H:%M:%S'), 'mensagem': 'Na fila com prioridade: há uma busca em andamento. Assim que ela terminar a empresa que está buscando agora, o Exato procura os XML que faltam desta auditoria, antes das outras empresas. Volte a esta tela depois.', 'nova': ''})
                if motor.enfileirar_prioritario(lambda: _tarefa_faltantes(aid, u.get('email', ''), liberar=False)) == 'agora': pass
        return RedirectResponse('/auditoria/' + aid, status_code=303)

    # ------------------------------------------------------------ repositório (XMLs em arquivos) e download em ZIP
    repo = nucleo.modulo('exato_repositorio')

    @app.get('/repositorio', response_class=HTMLResponse)
    def repositorio_tela(request: Request, ok: str = ''):
        u, r = exigir(request)
        if r: return r
        db = str(core.DB_PATH); linhas = []; falha_banco = ''
        try:
            res = repo.resumo(db); lista_mes = repo.por_empresa_mes(db)[:300]
        except (sqlite3.Error, OSError) as exc:          # disco cheio ou banco ocupado: a tela abre mesmo assim e explica
            res = {'total': 0, 'copiados': 0, 'fila': 0, 'diferentes': 0, 'erros': 0, 'ultima_copia': '', 'motivos': [], 'proxima_tentativa': ''}; lista_mes = []
            falha_banco = 'Não consegui ler os dados do Exato agora. Se o disco do computador estiver cheio, libere espaço no C: e abra de novo.'
            try: core.log_exception('Web: tela do Repositório', __import__('sys').exc_info())
            except Exception: pass
        for cnpj, nome, mes, docs, copiados in lista_mes:
            linhas.append({'cnpj': cnpj, 'cnpj_fmt': core._format_cnpj(cnpj), 'nome': nome or cnpj, 'mes': mes, 'docs': docs, 'copiados': copiados, 'zip': bool(re.fullmatch(r'\d{4}-\d{2}', mes))})
        return pagina(request, 'repositorio.html', {'res': res, 'linhas': linhas, 'pasta': str(config.ARQUIVOS), 'copiando': bool(motor.estado_repo['copiando']), 'ultimo': motor.estado_repo.get('ultimo'), 'auto': motor.repo_cfg()['auto'], 'livre': motor.espaco_livre(), 'falha_banco': falha_banco, 'motivo': (motor.estado_repo.get('resultado') or {}).get('motivo') if isinstance(motor.estado_repo.get('resultado'), dict) else '', 'ok': ok, 'tela': 'repositorio'}, user=u)

    @app.post('/repositorio/copiar')
    def repositorio_copiar(request: Request, csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if csrf_ok(request, csrf) and not motor.estado_repo['copiando']:
            import threading; threading.Thread(target=motor.copiar_repositorio, kwargs={'ignorar_pausa': True}, daemon=True, name='repositorio').start(); log(u, 'REPOSITORIO_COPIAR', '')
        return RedirectResponse('/repositorio?ok=Copiando+os+XMLs+para+a+pasta+de+arquivos...', status_code=303)

    @app.post('/repositorio/auto')
    def repositorio_auto(request: Request, ligar: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if csrf_ok(request, csrf):
            motor.repo_cfg()['auto'] = (ligar == '1'); motor.salvar_cfg(); log(u, 'REPOSITORIO_AUTO', 'ligada' if ligar == '1' else 'desligada')
        return RedirectResponse(_msg('/repositorio', 'ok', 'Cópia automática ligada.' if ligar == '1' else 'Cópia automática desligada. Os XMLs ficam guardados só no Exato (sem a cópia em pastas); use "Copiar agora" quando quiser.').replace('/repositorio?ok=', '/repositorio?ok='), status_code=303)

    @app.get('/repositorio/zip')
    def repositorio_zip(request: Request, empresa: str = '', mes: str = '', tipo: str = ''):
        """Antigo ZIP do mês: agora é o formulário de exportação já preenchido (período do mês), com os eventos das notas e o resumo do que foi gerado."""
        u, r = exigir(request)
        if r: return r
        d = re.sub(r'\D', '', empresa)
        if len(d) != 14 or not re.fullmatch(r'\d{4}-\d{2}', mes): return PlainTextResponse('Pedido inválido.', status_code=400)
        import calendar
        ano, m = int(mes[:4]), int(mes[5:])
        return RedirectResponse(f'/exportar?empresa={d}&de={mes}-01&ate={mes}-{calendar.monthrange(ano, m)[1]:02d}' + (f'&tipo={tipo}' if tipo in ROTULOS_TIPO else ''), status_code=303)


    # ------------------------------------------------------------ conferência e relatório mensal de NFS-e
    @app.get('/nfse', response_class=HTMLResponse)
    def nfse_tela(request: Request, empresa: str = '', de: str = '', ate: str = '', erro: str = ''):
        u, r = exigir(request)
        if r: return r
        d = re.sub(r'\D', '', empresa); conf = None
        if len(d) == 14 and re.fullmatch(r'(\d{4}-\d{2}-\d{2})?', de) and re.fullmatch(r'(\d{4}-\d{2}-\d{2})?', ate):
            conf = nfc.conferir(d, de, ate)
        return pagina(request, 'nfse.html', {'empresas': empresas_lista(), 'sel': d, 'de': de, 'ate': ate, 'c': conf, 'erro': erro, 'tela': 'nfse'}, user=u)

    @app.post('/nfse/relatorio')
    def nfse_relatorio(request: Request, empresa: str = Form(''), de: str = Form(''), ate: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/nfse', status_code=303)
        try: j = rel.pedir_nfse(empresa, de, ate, u.get('email', ''))
        except rel.RelatorioErro as e: return RedirectResponse(_msg('/nfse', 'erro', str(e)), status_code=303)
        log(u, 'RELATORIO_NFSE_PEDIDO', j['id'])
        return RedirectResponse('/relatorios', status_code=303)

    # ------------------------------------------------------------ relatórios em PDF
    @app.get('/relatorios', response_class=HTMLResponse)
    def relatorios_tela(request: Request, erro: str = ''):
        u, r = exigir(request)
        if r: return r
        return pagina(request, 'relatorios.html', {'empresas': empresas_lista(), 'jobs': rel.recentes(30), 'erro': erro, 'tela': 'relatorios'}, user=u)

    @app.post('/relatorios')
    def relatorios_pedir(request: Request, empresa: str = Form(''), tipo: str = Form(''), mov: str = Form(''), de: str = Form(''), ate: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/relatorios', status_code=303)
        try: j = rel.pedir(empresa, tipo, mov, de, ate, u.get('email', ''))
        except rel.RelatorioErro as e:
            from urllib.parse import quote
            return RedirectResponse('/relatorios?erro=' + quote(str(e)), status_code=303)
        log(u, 'RELATORIO_PEDIDO', j['id'])
        return RedirectResponse('/relatorios', status_code=303)

    @app.get('/relatorios/{jid}/pdf')
    def relatorio_pdf(request: Request, jid: str):
        u, r = exigir(request)
        if r: return r
        p = rel.caminho_pdf(jid)
        if not p: return PlainTextResponse('Relatório não encontrado ou ainda sendo gerado.', status_code=404)
        j = rel.ler(jid); nome = re.sub(r'[^0-9A-Za-z_-]', '_', f"Relatorio_{j.get('empresa') or 'documentos'}_{j.get('periodo','')}")[:80] + '.pdf'
        log(u, 'RELATORIO_BAIXADO', jid)
        return FileResponse(str(p), media_type='application/pdf', filename=nome)

    # ------------------------------------------------------------ fechamento do mês e ZIPs da Domínio
    _cache_fech = {}

    @app.get('/fechamento', response_class=HTMLResponse)
    def fechamento_tela(request: Request, ok: str = ''):
        u, r = exigir(request)
        if r: return r
        chave = (core.db_data_version(), str(motor.estado_fech.get('ultimo')), bool(motor.estado_fech['fechando']), int(time.time() // 20))          # a tela de 100 mil notas leva meio segundo para montar: guarda por 20 s enquanto nada mudou
        if _cache_fech.get('chave') != chave: _cache_fech.update(chave=chave, linhas=motor.fechamento_linhas()[:400])
        linhas = [dict(l) for l in _cache_fech['linhas']]
        try: credito = cs.mensal_para([(l['cnpj'], l['mes']) for l in linhas])          # aviso do crédito do Simples: o que já foi conferido aparece; o resto é conferido em segundo plano
        except Exception: credito = {}
        for l in linhas: l['credito'] = credito.get((l['cnpj'], l['mes']), 'x') if credito else 'x'          # 'x' = sem informação (falha ao ler)
        return pagina(request, 'fechamento.html', {'linhas': linhas, 'pendente_credito': any(l['credito'] is None for l in linhas), 'fechando': bool(motor.estado_fech['fechando']), 'cfg': motor.fechamento_cfg(), 'ok': ok, 'tela': 'fechamento',
                                                   'res': motor.estado_fech.get('resultado'), 'ultimo': motor.estado_fech.get('ultimo')}, user=u)

    @app.post('/fechamento/agora')
    def fechamento_agora(request: Request, csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if csrf_ok(request, csrf) and not motor.estado_fech['fechando']:
            import threading; threading.Thread(target=motor.fechar_meses, kwargs={'manual': True}, daemon=True, name='fechamento').start(); log(u, 'FECHAMENTO_AGORA', '')
        return RedirectResponse('/fechamento?ok=Fechando+os+meses+prontos...', status_code=303)

    @app.post('/fechamento/auto')
    def fechamento_auto(request: Request, ligar: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if csrf_ok(request, csrf): motor.fechamento_cfg()['ativo'] = (ligar == '1'); motor.salvar_cfg(); log(u, 'FECHAMENTO_AUTO', ligar)
        return RedirectResponse('/fechamento', status_code=303)

    @app.get('/fechamento/arquivo')
    def fechamento_arquivo(request: Request, empresa: str = '', mes: str = '', nome: str = ''):
        u, r = exigir(request)
        if r: return r
        d = re.sub(r'\D', '', empresa)
        if len(d) != 14 or not re.fullmatch(r'\d{4}-\d{2}', mes): return PlainTextResponse('Pedido inválido.', status_code=400)
        marca = motor.fechamento_info(d, mes, core.db_get_company_name(d) or '')
        permitidos = (set(marca.get('arquivos') or []) | {x for h in marca.get('historico') or [] for x in h.get('arquivos') or []}) if marca else set()          # inclui os arquivos das revisões anteriores
        if not marca or nome not in permitidos or '/' in nome or '\\' in nome: return PlainTextResponse('Arquivo não encontrado.', status_code=404)          # só o que o fechamento gravou
        p = motor.pasta_fechamento(d, mes, core.db_get_company_name(d) or '') / nome
        if not p.exists(): return PlainTextResponse('Arquivo não encontrado.', status_code=404)
        log(u, 'FECHAMENTO_BAIXADO', f'{d} {mes} {nome}'[:100])
        return FileResponse(str(p), filename=nome, media_type='application/pdf' if nome.lower().endswith('.pdf') else 'application/zip')

    # ------------------------------------------------------------ Box-e
    boxe = nucleo.modulo('exato_boxe')

    @app.get('/boxe', response_class=HTMLResponse)
    def boxe_tela(request: Request, ok: str = '', erro: str = '', etapas: str = ''):
        u, r = exigir(request)
        if r: return r
        import json as _j
        c = dict(motor.boxe_cfg()); c.pop('senha_protegida', None)
        return pagina(request, 'boxe.html', {'c': c, 'tem_senha': bool(motor.boxe_cfg().get('senha_protegida')), 'pronto': motor.boxe_pronto(), 'res': boxe.resumo(str(core.DB_PATH)), 'ok': ok, 'erro': erro,
                                             'resumo': motor.resumo_cfg(), 'etapas': _j.loads(etapas) if etapas else [], 'enviando': bool(motor.estado_boxe['enviando']), 'ultimo': motor.estado_boxe.get('resultado'), 'tela': 'boxe'}, user=u)

    @app.post('/boxe/salvar')
    def boxe_salvar(request: Request, destino: str = Form(''), servidor: str = Form(''), porta: str = Form('587'), seguranca_: str = Form('STARTTLS'), usuario_: str = Form(''), senha: str = Form(''),
                    remetente: str = Form(''), tomadas: str = Form(''), antigas: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse(_msg('/boxe', 'erro', 'A página expirou.'), status_code=303)
        aviso = boxe.conferir_servidor(servidor)
        if aviso: return RedirectResponse(_msg('/boxe', 'erro', aviso), status_code=303)
        try: pt = int(porta)
        except ValueError: return RedirectResponse(_msg('/boxe', 'erro', 'O número da porta deve ser só números (por exemplo 587). Se não souber, escolha o provedor do e-mail na lista.'), status_code=303)
        c = motor.boxe_cfg(); c.update({'destino': destino.strip() or boxe.DESTINO_PADRAO, 'servidor': servidor.strip(), 'porta': pt, 'seguranca': seguranca_ if seguranca_ in ('STARTTLS', 'SSL', 'NENHUMA') else 'STARTTLS',
                                        'usuario': usuario_.strip(), 'remetente': remetente.strip(), 'tomadas': bool(tomadas)})
        if senha: c['senha_protegida'] = cofre.proteger_texto(senha)          # a senha nunca é mostrada de novo
        if not antigas and not c.get('desde'): c['desde'] = time.strftime('%Y-%m-%dT%H:%M:%S')          # só NFS-e novas desde agora (as antigas não são reenviadas)
        if antigas: c['desde'] = ''
        motor.salvar_cfg(); log(u, 'BOXE_CONFIGURADO', c['servidor'])
        return RedirectResponse(_msg('/boxe', 'ok', 'Configuração guardada.'), status_code=303)

    @app.post('/boxe/ativar')
    def boxe_ativar(request: Request, ligar: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/boxe', status_code=303)
        c = motor.boxe_cfg()
        if ligar == '1' and not motor.boxe_pronto(): return RedirectResponse(_msg('/boxe', 'erro', 'Preencha o servidor, o usuário, a senha e o e-mail remetente antes de ligar.'), status_code=303)
        c['ativo'] = (ligar == '1')
        if c['ativo'] and not c.get('desde'): c['desde'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        motor.salvar_cfg(); log(u, 'BOXE_LIGADO' if c['ativo'] else 'BOXE_DESLIGADO', '')
        return RedirectResponse(_msg('/boxe', 'ok', 'Box-e ligado: as NFS-e novas seguem sozinhas.' if c['ativo'] else 'Box-e desligado.'), status_code=303)

    @app.post('/boxe/testar')
    def boxe_testar(request: Request, csrf: str = Form(''), enviar: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/boxe', status_code=303)
        import json as _j
        from urllib.parse import quote
        cfg_ = motor.boxe_cfg_envio()
        def trabalho(avisar):
            if enviar:
                avisar('Enviando o e-mail de teste...')
                try: boxe.enviar_teste(cfg_)
                except Exception as e: return _msg('/boxe', 'erro', boxe.erro_amigavel(e))
                return _msg('/boxe', 'ok', 'E-mail de teste enviado para ' + str(cfg_.get('remetente')) + '.')
            avisar('Testando a conexão do e-mail...')
            return '/boxe?etapas=' + quote(_j.dumps(boxe.testar_conexao(cfg_), ensure_ascii=False))
        tid = tarefas.iniciar('Testando o e-mail do Box-e', trabalho, u['id'], voltar='/boxe', chave='boxe-teste')          # responde na hora (servidor de e-mail lento não derruba a página)
        return RedirectResponse('/tarefa/' + tid if tid else '/boxe', status_code=303)

    # ------------------------------------------------------------ resumo diário
    @app.get('/resumo/previa', response_class=HTMLResponse)
    def resumo_previa(request: Request):
        u, r = exigir(request)
        if r: return r
        return pagina(request, 'resumo_previa.html', {'r': motor.resumo_montar(), 'tela': 'boxe'}, user=u)

    @app.post('/resumo/salvar')
    def resumo_salvar(request: Request, destino: str = Form(''), ligar: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse(_msg('/boxe', 'erro', 'A página expirou.'), status_code=303)
        d = destino.strip()
        if ligar and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', d): return RedirectResponse(_msg('/boxe', 'erro', 'Informe o e-mail que vai receber o resumo.'), status_code=303)
        c = motor.resumo_cfg(); c['destino'] = d; c['ativo'] = bool(ligar); motor.salvar_cfg(); log(u, 'RESUMO_DIARIO', 'ligado' if ligar else 'desligado')
        aviso = '' if motor.boxe_pronto() or not ligar else ' Atenção: falta configurar o e-mail de envio abaixo; o resumo só sai depois disso.'
        return RedirectResponse(_msg('/boxe', 'ok', ('Resumo diário ligado.' if ligar else 'Resumo diário desligado.') + aviso), status_code=303)

    @app.post('/resumo/enviar')
    def resumo_enviar(request: Request, csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse('/boxe', status_code=303)
        def trabalho(avisar):
            avisar('Montando e enviando o resumo...')
            res = motor.enviar_resumo(True)
            if res['enviado']: return _msg('/boxe', 'ok', 'Resumo enviado para ' + str(motor.resumo_cfg().get('destino')) + '.')
            msg = {'sem_destino': 'Informe o e-mail que vai receber o resumo e clique em Guardar.', 'sem_email': 'Configure primeiro o e-mail de envio (servidor, usuário e senha).'}.get(res['motivo'], res.get('erro') or 'Não consegui enviar agora.')
            return _msg('/boxe', 'erro', msg)
        tid = tarefas.iniciar('Enviando o resumo por e-mail', trabalho, u['id'], voltar='/boxe', chave='resumo-envio')
        return RedirectResponse('/tarefa/' + tid if tid else '/boxe', status_code=303)

    # ------------------------------------------------------------ manifestação do destinatário
    @app.get('/manifestacao', response_class=HTMLResponse)
    def manifestacao_tela(request: Request, ok: str = '', erro: str = ''):
        u, r = exigir(request)
        if r: return r
        cont = motor.manifestador.contagem(); cfgm = motor.manif_cfg(); nomes = {e['cnpj']: e for e in empresas_lista()}
        linhas = [{'cnpj': c, 'nome': (nomes.get(c) or {}).get('nome') or c, 'cnpj_fmt': core._format_cnpj(c), 'pendentes': n, 'auto': bool(cfgm['auto'].get(c)), 'a1': bool(motor.certificado_para(c))} for c, n in sorted(cont.items(), key=lambda x: -x[1])]
        for e in nomes.values():
            if e['cnpj'] not in cont: linhas.append({'cnpj': e['cnpj'], 'nome': e['nome'], 'cnpj_fmt': e['cnpj_fmt'], 'pendentes': 0, 'auto': bool(cfgm['auto'].get(e['cnpj'])), 'a1': bool(motor.certificado_para(e['cnpj']))})
        return pagina(request, 'manifestacao.html', {'linhas': linhas, 'hist': motor.manifestador.historico(60), 'homolog': bool(cfgm.get('homologacao')), 'ok': ok, 'erro': erro, 'limite': manif.LIMITE_PADRAO, 'tela': 'manifestacao'}, user=u)

    @app.post('/manifestacao/agora')
    def manifestacao_agora(request: Request, empresa: str = Form(''), confirmo: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if not csrf_ok(request, csrf): return RedirectResponse(_msg('/manifestacao', 'erro', 'A página expirou.'), status_code=303)
        d = re.sub(r'\D', '', empresa)
        if len(d) != 14: return RedirectResponse(_msg('/manifestacao', 'erro', 'Escolha a empresa.'), status_code=303)
        if not confirmo: return RedirectResponse(_msg('/manifestacao', 'erro', 'Marque a confirmação: a Ciência da Operação é registrada na SEFAZ em nome da empresa.'), status_code=303)
        email = u.get('email', '')
        def trabalho(avisar):
            avisar('Registrando a Ciência da Operação na SEFAZ... (até ' + str(manif.LIMITE_PADRAO) + ' notas por vez)')
            res = motor.manifestar(d, manif.LIMITE_PADRAO, email)
            log(u, 'MANIFESTACAO_CIENCIA', f"{d} registradas={res['registradas']} erros={len(res['erros'])}")
            partes = [f"{res['registradas']} ciência(s) registrada(s)"] + ([f"{res['ja']} já estavam registradas"] if res['ja'] else []) + ([f"{res['restantes']} ainda pendentes (clique de novo)"] if res['restantes'] else [])
            if res['erros']: return _msg('/manifestacao', 'erro', ' • '.join(partes) + ' • ' + ' | '.join(res['erros'][:3]))
            return _msg('/manifestacao', 'ok', ' • '.join(partes) + '. O XML completo chega na próxima busca.')
        tid = tarefas.iniciar('Registrando a Ciência da Operação', trabalho, u['id'], voltar='/manifestacao', chave='manifestacao:' + d)          # responde na hora (a SEFAZ pode demorar)
        if not tid: return RedirectResponse(_msg('/manifestacao', 'erro', 'Já existe um registro em andamento para essa empresa.'), status_code=303)
        return RedirectResponse('/tarefa/' + tid, status_code=303)

    @app.post('/manifestacao/auto')
    def manifestacao_auto(request: Request, empresa: str = Form(''), ligar: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        d = re.sub(r'\D', '', empresa)
        if csrf_ok(request, csrf) and len(d) == 14:
            motor.manif_cfg()['auto'][d] = (ligar == '1'); motor.salvar_cfg(); log(u, 'MANIFESTACAO_AUTO', f'{d} {ligar}')
        return RedirectResponse('/manifestacao', status_code=303)

    @app.post('/manifestacao/ambiente')
    def manifestacao_ambiente(request: Request, homolog: str = Form(''), csrf: str = Form('')):
        u, r = exigir(request)
        if r: return r
        if csrf_ok(request, csrf): motor.manif_cfg()['homologacao'] = (homolog == '1'); motor.salvar_cfg(); log(u, 'MANIFESTACAO_AMBIENTE', 'homologação' if homolog == '1' else 'produção')
        return RedirectResponse('/manifestacao', status_code=303)

    return app


def _sair_para_reiniciar():
    """Fecha o Exato daqui a pouco com código de erro: a tarefa do Windows o abre de novo sozinha (e a restauração é aplicada na abertura)."""
    import os, threading
    threading.Timer(1.5, lambda: os._exit(3)).start()


def app_producao():
    """Fábrica usada pelo servidor: igual ao site de teste, mas com o agendador da busca automática ligado.
    Antes de abrir qualquer arquivo de dados, aplica uma restauração de cópia de segurança que tenha sido pedida pela tela."""
    try: restauracao.aplicar_se_pedido(config.DADOS)
    except Exception: pass
    app = criar_app(iniciar_agendador=True); app.state.reiniciar = _sair_para_reiniciar; return app
