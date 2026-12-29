"""Servidor local. Uso: python app.py (abre a tela) | python app.py atualizar (só lê a pasta ENTRADA)."""
import csv, io, json, re, sys, tempfile, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit
import banco, detalhe

PORTA = 8765
LIMITE = 100 * 1024 * 1024


def planilha(con, cid):
    c = banco.campanha(con, cid)
    f = io.StringIO()
    w = csv.writer(f, delimiter=';')
    w.writerow(['PI', 'Agência', 'Site', 'Domínio', 'CNPJ', 'Início', 'Término', 'Tamanho', 'Site novo', 'Tamanho novo', 'Líquido da PI', 'PDF página'])
    seguro = lambda v: "'" + v if isinstance(v, str) and v[:1] in ('=', '+', '-', '@') else v  # evita fórmula no Excel
    for p in c['pis']:
        for t in p['formatos'] or [{'t': '', 'novo': 0}]:
            w.writerow([seguro(v) for v in (p['numero'], p['agencia'], p['site'], p['dominio'], p['cnpj'], p['inicio'], p['fim'], t['t'],
                        'sim' if p['site_novo'] else '', 'sim' if t['novo'] else '', f"{(p['liquido'] or 0) / 100:.2f}".replace('.', ','), p['pagina'])])
    return ('\ufeff' + f.getvalue()).encode('utf-8')


class Tela(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def responde(self, corpo, tipo='application/json; charset=utf-8', status=200, extra=()):
        if not isinstance(corpo, bytes):
            corpo = json.dumps(corpo, ensure_ascii=False).encode()
        self.send_response(status)
        for k, v in (('Content-Type', tipo), ('Content-Length', str(len(corpo))), ('Cache-Control', 'no-store'),
                     ('X-Content-Type-Options', 'nosniff'), *extra):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(corpo)

    def trata(self, rota):
        # Só aceita a própria máquina, mesmo que outro site aberto no navegador tente chamar.
        if self.headers.get('Host') not in (f'127.0.0.1:{PORTA}', f'localhost:{PORTA}'):
            return self.responde({'erro': 'acesso negado'}, status=403)
        try:
            rota()
        except banco.Erro as e:
            self.responde({'erro': str(e)}, status=400)
        except (ValueError, KeyError, TypeError) as e:
            self.responde({'erro': f'pedido inválido: {e}'}, status=400)

    def do_GET(self):
        self.trata(self.rota_get)

    def do_POST(self):
        self.trata(self.rota_post)

    def rota_get(self):
        cam = self.path.split('?')[0]
        if cam == '/':
            return self.responde((banco.RAIZ / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        m = re.fullmatch(r'/(?:api/)?(\w+)(?:/(\d+))?', cam)
        nome, n = (m[1], int(m[2]) if m[2] else None) if m else (None, None)
        with banco.abrir() as con:
            if nome == 'pdf' and n:
                r = con.execute('SELECT sha FROM arquivo WHERE id=?', (n,)).fetchone()
                if r:
                    return self.responde((banco.DADOS / 'pdfs' / f'{r[0]}.pdf').read_bytes(), 'application/pdf')
            elif nome == 'planilha' and n:
                return self.responde(planilha(con, n), 'text/csv; charset=utf-8',
                                     extra=[('Content-Disposition', f'attachment; filename="veiculacao-{n}.csv"')])
            elif nome == 'campanhas':
                return self.responde(banco.campanhas(con))
            elif nome == 'campanha' and n:
                return self.responde(banco.campanha(con, n))
            elif nome == 'publico':
                q = dict(parse_qsl(urlsplit(self.path).query))
                return self.responde(detalhe.publico(con, **{k: q.get(k) for k in ('campanha', 'site', 'agencia', 'ano')}))
            elif nome == 'painel':
                return self.responde(banco.painel(con))
            elif nome == 'sites':
                return self.responde(banco.sites(con))
            elif nome == 'site' and n:
                return self.responde(banco.site(con, n))
            elif nome == 'conferir':
                return self.responde(banco.conferir(con))
        self.responde({'erro': 'não encontrado'}, status=404)

    def rota_post(self):
        tam = int(self.headers.get('Content-Length') or 0)
        if self.headers.get('X-Controle') != '1' or tam > LIMITE:
            return self.responde({'erro': 'pedido recusado'}, status=403)
        corpo = self.rfile.read(tam)
        if self.path == '/api/importar':
            nome = Path(unquote(self.headers.get('X-Nome') or 'arquivo.pdf')).name
            banco.copia_seguranca()
            with tempfile.TemporaryDirectory() as t:
                f = Path(t) / ('envio' + Path(nome).suffix)
                f.write_bytes(corpo)
                return self.responde([banco.importar_qualquer(f, nome)])
        if self.path == '/api/pasta':
            return self.responde(banco.importar_pasta())
        d = json.loads(corpo or b'{}')
        m = re.fullmatch(r'/api/(pi|pedido|site|pendencia|juntar|separar)(?:/(\d+))?', self.path)
        if not m:
            return self.responde({'erro': 'não encontrado'}, status=404)
        if m[1] == 'juntar':
            banco.copia_seguranca()
        with banco.abrir() as con:
            if m[1] == 'pi':
                banco.editar_pi(con, int(m[2]), d)
            elif m[1] == 'pedido':
                return self.responde(banco.editar_pedido(con, int(m[2]), d))
            elif m[1] == 'site':
                for c in ('nome', 'dominio', 'email', 'fone', 'obs'):
                    if c in d:
                        v = str(d[c]).strip()[:500]
                        if c == 'nome' and not v:
                            raise banco.Erro('O nome não pode ficar vazio')
                        if c == 'dominio':
                            v = re.sub(r'^https?://(www\.)?|/.*$', '', v.lower())
                        con.execute(f'UPDATE site SET {c}=? WHERE id=?', (v, int(m[2])))
            elif m[1] == 'pendencia':
                con.execute('UPDATE pendencia SET resolvida=1 WHERE id=?', (int(m[2]),))
            elif m[1] == 'juntar':
                banco.juntar(con, int(d['manter']), int(d['remover']))
            else:
                con.execute('INSERT OR IGNORE INTO sites_diferentes VALUES(?,?)', tuple(sorted((int(d['a']), int(d['b'])))))
        self.responde({'ok': True})


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    if sys.argv[1:] == ['atualizar']:
        res = banco.importar_pasta()
        for r in res:
            print('-', r['arquivo'], '|', r.get('erro') or ('já importado antes' if r['repetido'] else
                  f"{r['novas']} novas, {r['alteradas']} alteradas, {r['iguais']} iguais, {r['nao_lidas']} páginas não lidas"))
        print('Pronto.' if res else 'Nenhum PDF ou XLSX na pasta ENTRADA.')
        sys.exit(any('erro' in r for r in res))
    url = f'http://127.0.0.1:{PORTA}'
    try:
        srv = ThreadingHTTPServer(('127.0.0.1', PORTA), Tela)
    except OSError:
        print('A porta', PORTA, 'já está em uso; a plataforma talvez já esteja aberta em', url)
        sys.exit(1)
    print('Plataforma aberta em', url, '- feche esta janela para encerrar.')
    if '--sem-navegador' not in sys.argv:
        threading.Timer(.5, webbrowser.open, [url]).start()
    srv.serve_forever()
