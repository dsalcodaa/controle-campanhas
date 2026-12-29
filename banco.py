"""Banco SQLite: importação das PIs e consultas."""
import hashlib, json, re, shutil, sqlite3
from contextlib import contextmanager
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
import openpyxl
import leitor

RAIZ = Path(__file__).resolve().parent
ENTRADA, PROCESSADOS = RAIZ / 'ENTRADA', RAIZ / 'PROCESSADOS'
DADOS = RAIZ / 'dados'
ETAPAS = ('codigo', 'pedido_gam', 'home', 'interna', 'comprovante')

ESQUEMA = """
CREATE TABLE IF NOT EXISTS arquivo(id INTEGER PRIMARY KEY, sha TEXT UNIQUE, nome TEXT, paginas INT, em TEXT);
CREATE TABLE IF NOT EXISTS pendencia(id INTEGER PRIMARY KEY, arquivo_id INT REFERENCES arquivo, pagina INT, motivo TEXT,
  resolvida INT DEFAULT 0, UNIQUE(arquivo_id, pagina));
CREATE TABLE IF NOT EXISTS agencia(cnpj TEXT PRIMARY KEY, nome TEXT);
CREATE TABLE IF NOT EXISTS campanha(id INTEGER PRIMARY KEY, titulo TEXT, competencia TEXT, UNIQUE(titulo, competencia));
CREATE TABLE IF NOT EXISTS site(id INTEGER PRIMARY KEY, nome TEXT, dominio TEXT DEFAULT '', email TEXT DEFAULT '',
  fone TEXT DEFAULT '', obs TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS apelido(nome TEXT, cnpj TEXT, site_id INT REFERENCES site, PRIMARY KEY(nome, cnpj));
CREATE TABLE IF NOT EXISTS sites_diferentes(a INT, b INT, PRIMARY KEY(a, b));
CREATE TABLE IF NOT EXISTS pi(id INTEGER PRIMARY KEY, agencia_cnpj TEXT REFERENCES agencia, numero TEXT,
  campanha_id INT REFERENCES campanha, site_id INT REFERENCES site, inicio TEXT, fim TEXT,
  total INT, comissao INT, liquido INT, lido TEXT, dados TEXT, alertas TEXT, conferida INT DEFAULT 0,
  arquivo_id INT REFERENCES arquivo, pagina INT, obs TEXT DEFAULT '',
  codigo INT DEFAULT 0, pedido_gam INT DEFAULT 0, home INT DEFAULT 0, interna INT DEFAULT 0, comprovante INT DEFAULT 0,
  UNIQUE(agencia_cnpj, numero));
CREATE TABLE IF NOT EXISTS pi_formato(pi_id INT REFERENCES pi, tamanho TEXT, PRIMARY KEY(pi_id, tamanho));
CREATE TABLE IF NOT EXISTS pi_versao(id INTEGER PRIMARY KEY, pi_id INT REFERENCES pi, dados TEXT, arquivo_id INT, pagina INT, em TEXT);
CREATE TABLE IF NOT EXISTS pedido(id INTEGER PRIMARY KEY, nome TEXT, campanha_id INT REFERENCES campanha, site_id INT REFERENCES site,
  agencia TEXT, anunciante TEXT, pi TEXT, link TEXT, formatos TEXT, inicio TEXT, fim TEXT, status TEXT, impressoes INT, cliques INT,
  dominio_exibido TEXT, alertas TEXT);
CREATE INDEX IF NOT EXISTS pedido_site ON pedido(site_id);
CREATE INDEX IF NOT EXISTS pedido_campanha ON pedido(campanha_id);
"""
SEM_USO = 'DELETE FROM campanha WHERE id NOT IN (SELECT campanha_id FROM pi UNION SELECT campanha_id FROM pedido)'


class Erro(Exception):
    pass


@contextmanager
def abrir():
    DADOS.mkdir(exist_ok=True)
    con = sqlite3.connect(DADOS / 'controle.db', timeout=20)
    con.row_factory = sqlite3.Row
    try:
        con.execute('PRAGMA foreign_keys=ON')
        con.executescript(ESQUEMA)
        if 'valor' not in {r[1] for r in con.execute('PRAGMA table_info(pedido)')}:  # digitados na tela, em centavos
            con.execute('ALTER TABLE pedido ADD COLUMN valor INT')
            con.execute('ALTER TABLE pedido ADD COLUMN liquido INT')
        with con:
            yield con
    finally:
        con.close()


def agora():
    return datetime.now().isoformat(timespec='seconds')


def copia_seguranca():
    origem = DADOS / 'controle.db'
    if not origem.exists():
        return
    pasta = DADOS / 'backup'
    pasta.mkdir(exist_ok=True)
    with sqlite3.connect(origem) as a, sqlite3.connect(pasta / f'controle-{datetime.now():%Y%m%d-%H%M%S}.db') as b:
        a.backup(b)
    a.close(); b.close()
    for velho in sorted(pasta.glob('controle-*.db'))[:-15]:
        velho.unlink()


def dic(linhas):
    return [dict(l) for l in linhas]


# ---------- sites ----------
def norma(nome):
    return leitor.limpa(re.sub(r'[^A-Z0-9]+', ' ', leitor.sem_acento(nome).upper()))


def nucleo(nome):
    """'PORTAL TEFÉNEWS' e 'PORTAL TEFÉ NEWS' -> 'TEFENEWS'."""
    junto = ''.join(p for p in norma(nome).split() if p not in ('PORTAL', 'SITE', 'BLOG', 'COM', 'BR'))
    return re.sub(r'^(PORTAL|SITE|BLOG)(?=.{4})', '', junto)  # domínio vem colado: portaltucuma.com.br


def colado(nome):
    """Mantém o prefixo: BLOG DA FLORESTA não é portaldafloresta.com.br."""
    return ''.join(p for p in norma(nome).split() if p not in ('COM', 'BR'))


def parecidos(x, y):
    s = SequenceMatcher(None, x, y)
    return s.real_quick_ratio() >= .9 and s.quick_ratio() >= .9 and s.ratio() >= .9


def achar_site(con, d):
    nome = norma(d['veiculo'])
    r = con.execute('SELECT site_id FROM apelido WHERE nome=? AND cnpj=?', (nome, d['cnpj'])).fetchone()
    if r:
        site = r[0]
    else:
        # Junta sozinho só com o mesmo CNPJ e o mesmo nome; o resto vira sugestão para a pessoa decidir.
        site = next((a['site_id'] for a in con.execute('SELECT * FROM apelido WHERE cnpj=? AND cnpj<>""', (d['cnpj'],))
                     if nucleo(a['nome']) == nucleo(nome)), None)
        if site is None:
            site = con.execute('INSERT INTO site(nome) VALUES(?)', (d['veiculo'],)).lastrowid
        con.execute('INSERT INTO apelido VALUES(?,?,?)', (nome, d['cnpj'], site))
    # O PDF corta e-mail comprido; só aproveita o que terminar em domínio completo.
    email = d['email'] if re.fullmatch(r'[^@\s]+@[^@\s]+\.(com|net|org|jor|[a-z]{3}\.br|com\.br)', d['email']) else ''
    fone = d['fone'] if len(re.sub(r'\D', '', d['fone'])) >= 10 else ''
    con.execute("UPDATE site SET email=CASE email WHEN '' THEN ? ELSE email END, fone=CASE fone WHEN '' THEN ? ELSE fone END WHERE id=?",
                (email, fone, site))
    return site


def sugestoes(con):
    nomes = {}
    for r in con.execute('SELECT a.*, s.nome AS site FROM apelido a JOIN site s ON s.id=a.site_id'):
        s = nomes.setdefault(r['site_id'], {'id': r['site_id'], 'nome': r['site'], 'cnpjs': set(), 'nucleos': set()})
        s['cnpjs'].add(r['cnpj']); s['nucleos'].add(nucleo(r['nome']))
    fora = {tuple(r) for r in con.execute('SELECT a,b FROM sites_diferentes')}
    lista, saida = sorted(nomes.values(), key=lambda s: s['id']), []
    for i, a in enumerate(lista):
        for b in lista[i + 1:]:
            if (a['id'], b['id']) in fora:
                continue
            if (a['cnpjs'] & b['cnpjs']) - {''}:
                motivo = 'mesmo CNPJ, nomes diferentes'
            elif any(parecidos(x, y) for x in a['nucleos'] for y in b['nucleos']):
                motivo = 'nome parecido, CNPJ diferente' if a['cnpjs'] - {''} and b['cnpjs'] - {''} else 'nome parecido'
            else:
                continue
            saida.append({'a': a['id'], 'a_nome': a['nome'], 'a_cnpj': sorted(a['cnpjs']),
                          'b': b['id'], 'b_nome': b['nome'], 'b_cnpj': sorted(b['cnpjs']), 'motivo': motivo})
    return saida


def juntar(con, manter, remover):
    if manter == remover:
        raise Erro('Escolha dois sites diferentes')
    m, r = (con.execute('SELECT * FROM site WHERE id=?', (x,)).fetchone() for x in (manter, remover))
    if not m or not r:
        raise Erro('Site não encontrado')
    con.execute('UPDATE pi SET site_id=? WHERE site_id=?', (manter, remover))
    con.execute('UPDATE pedido SET site_id=? WHERE site_id=?', (manter, remover))
    con.execute('UPDATE apelido SET site_id=? WHERE site_id=?', (manter, remover))
    for c in ('dominio', 'email', 'fone', 'obs'):
        if not m[c] and r[c]:
            con.execute(f'UPDATE site SET {c}=? WHERE id=?', (r[c], manter))
    con.execute('DELETE FROM sites_diferentes WHERE a=? OR b=?', (remover, remover))
    con.execute('DELETE FROM site WHERE id=?', (remover,))


# ---------- importação ----------
def gravar(con, pi_id, d, alertas):
    con.execute('UPDATE pi SET inicio=?,fim=?,total=?,comissao=?,liquido=?,dados=?,alertas=? WHERE id=?',
                (d['inicio'], d['fim'], d['total'], d['comissao'], d['liquido'], json.dumps(d, ensure_ascii=False),
                 json.dumps(alertas, ensure_ascii=False), pi_id))
    con.execute('DELETE FROM pi_formato WHERE pi_id=?', (pi_id,))
    con.executemany('INSERT INTO pi_formato VALUES(?,?)', [(pi_id, t) for t in d['formatos']])


def campanha_de(con, d):
    titulo, comp = d['campanha'].upper(), (d['inicio'] or '')[:7]
    con.execute('INSERT OR IGNORE INTO campanha(titulo, competencia) VALUES(?,?)', (titulo, comp))
    return con.execute('SELECT id FROM campanha WHERE titulo=? AND competencia=?', (titulo, comp)).fetchone()[0]


def importar(caminho, nome=None):
    """Lê um PDF. Pode rodar de novo sem duplicar nada."""
    caminho = Path(caminho)
    bruto = caminho.read_bytes()
    nome = nome or caminho.name
    if b'%PDF' not in bruto[:1024]:  # alguns geradores põem bytes antes do cabeçalho
        raise Erro(f'{nome}: não é um PDF')
    sha = hashlib.sha256(bruto).hexdigest()
    r = {'arquivo': nome, 'novas': 0, 'iguais': 0, 'alteradas': 0, 'nao_lidas': 0, 'repetido': False}
    with abrir() as con:
        ja = con.execute('SELECT id FROM arquivo WHERE sha=?', (sha,)).fetchone()
        if ja and not con.execute('SELECT 1 FROM pendencia WHERE arquivo_id=? AND resolvida=0', (ja[0],)).fetchone():
            return {**r, 'repetido': True}
        try:
            paginas = list(leitor.ler_pdf(caminho))
        except Exception as e:
            raise Erro(f'{nome}: não consegui abrir o PDF ({e})')
        (DADOS / 'pdfs').mkdir(exist_ok=True)
        (DADOS / 'pdfs' / f'{sha}.pdf').write_bytes(bruto)
        arq = ja[0] if ja else con.execute('INSERT INTO arquivo(sha,nome,paginas,em) VALUES(?,?,?,?)',
                                           (sha, nome, len(paginas), agora())).lastrowid
        for pagina, d, motivo in paginas:
            if d is None:
                r['nao_lidas'] += 1
                con.execute('INSERT INTO pendencia(arquivo_id,pagina,motivo) VALUES(?,?,?) '
                            'ON CONFLICT DO UPDATE SET motivo=excluded.motivo', (arq, pagina, motivo))
                continue
            con.execute('DELETE FROM pendencia WHERE arquivo_id=? AND pagina=?', (arq, pagina))
            con.execute('INSERT OR IGNORE INTO agencia VALUES(?,?)', (d['agencia_cnpj'], d['agencia']))
            lido, alertas = json.dumps(d, ensure_ascii=False, sort_keys=True), leitor.validar(d)
            atual = con.execute('SELECT * FROM pi WHERE agencia_cnpj=? AND numero=?', (d['agencia_cnpj'], d['numero'])).fetchone()
            if atual and atual['lido'] == lido:
                r['iguais'] += 1
                continue
            if atual:
                antes = json.loads(atual['lido'])
                mudou = [k for k in d if d[k] != antes.get(k)]
                con.execute('INSERT INTO pi_versao(pi_id,dados,arquivo_id,pagina,em) VALUES(?,?,?,?,?)',
                            (atual['id'], atual['dados'], atual['arquivo_id'], atual['pagina'], agora()))
                alertas.insert(0, 'PI reenviada com mudança em: ' + ', '.join(mudou))
                pi_id = atual['id']
                r['alteradas'] += 1
            else:
                pi_id = con.execute('INSERT INTO pi(agencia_cnpj,numero) VALUES(?,?)', (d['agencia_cnpj'], d['numero'])).lastrowid
                r['novas'] += 1
            con.execute('UPDATE pi SET campanha_id=?,site_id=?,lido=?,conferida=0,arquivo_id=?,pagina=? WHERE id=?',
                        (campanha_de(con, d), achar_site(con, d), lido, arq, pagina, pi_id))
            gravar(con, pi_id, d, alertas)
    return r


def dominio(v):
    return re.sub(r'^(https?://)?(www\.)?|[/?#\s].*$', '', str(v or '').strip().lower())


def site_do_link(con, link, unicos):
    chave = norma(link)
    r = con.execute("SELECT site_id FROM apelido WHERE nome=? AND cnpj=''", (chave,)).fetchone()
    if r:
        return r[0]
    # Só liga sozinho quando um único cadastro sem domínio tem exatamente o mesmo nome; o parecido vira sugestão.
    achados = {a['site_id'] for a in con.execute('SELECT a.*, s.dominio FROM apelido a JOIN site s ON s.id=a.site_id')
               if colado(a['nome']) == colado(link) or nucleo(a['nome']) == colado(link)} if nucleo(link) in unicos else set()
    site = achados.pop() if len(achados) == 1 else None
    if site and not con.execute('SELECT dominio FROM site WHERE id=?', (site,)).fetchone()[0]:
        con.execute('UPDATE site SET dominio=? WHERE id=?', (link, site))
    else:
        site = con.execute('INSERT INTO site(nome,dominio) VALUES(?,?)', (link, link)).lastrowid
    con.execute("INSERT INTO apelido VALUES(?,'',?)", (chave, site))
    return site


COLUNAS_GAM = ('Pedido', 'ID do pedido', 'Nome da Campanha', 'Pedido de Inserção', 'Endereço do veículo', 'Formatos',
               'Data de início do pedido', 'Data de término do pedido', 'Status de entrega do pedido', 'Order agency', 'Anunciante',
               'Impressões do pedido durante a vida útil', 'Cliques do pedido durante a vida útil')


def ler_gam(caminho, nome=''):
    """Relatório interativo do Ad Manager em XLSX. Com a coluna Domínio há várias linhas por pedido.
    Relatório de detalhe (navegador, cidade...) vai direto para detalhe.py e devolve só a quantidade de linhas."""
    try:
        livro = openpyxl.load_workbook(caminho, read_only=True)
    except Exception as e:
        raise Erro(f'não consegui abrir a planilha ({e})')
    try:
        for aba in livro:
            linhas = aba.iter_rows(values_only=True)
            cab = next(linhas, None) or ()
            if 'ID do pedido' in cab:
                if set(detalhe.COLUNAS) & set(cab):
                    return detalhe.importar(livro, linhas, list(cab), nome)
                falta = [c for c in COLUNAS_GAM if c not in cab]
                if falta:
                    raise Erro('faltam colunas no relatório: ' + ', '.join(falta))
                saida = {}
                for l in linhas:
                    d = dict(zip(cab, l))
                    if not d['ID do pedido']:
                        continue
                    p = saida.setdefault(int(d['ID do pedido']), {**d, 'dominios': []})
                    dom = dominio(d.get('Domínio'))
                    if dom and not re.search('google|doubleclick', dom):
                        p['dominios'].append((int(d.get('Impressões do servidor de anúncios') or 0), dom))
                return saida
    finally:
        livro.close()
    raise Erro('não é um relatório de pedidos do Ad Manager (falta a coluna "ID do pedido")')


def importar_gam(caminho, nome=None):
    """Pode rodar de novo: atualiza os pedidos pelo ID, sem duplicar."""
    nome = nome or Path(caminho).name
    try:
        pedidos = ler_gam(caminho, nome)
    except Erro as e:
        raise Erro(f'{nome}: {e}')
    r = {'arquivo': nome, 'novas': 0, 'iguais': 0, 'alteradas': 0, 'nao_lidas': 0, 'repetido': False}
    if isinstance(pedidos, int):
        return {**r, 'novas': pedidos}
    texto = lambda v: '' if str(v or '').strip() in ('-', '0', '00') else leitor.limpa(str(v or ''))
    dia = lambda v: v.date().isoformat() if hasattr(v, 'date') and v.year < 9999 else None  # 9999 = sem data de término
    for d in pedidos.values():
        no_nome = re.match(r'\s*\d*\s*([\w-]+(?:\.[\w-]+)+)\s', d['Pedido'])
        d['link'] = dominio(texto(d['Endereço do veículo'])) or dominio(no_nome[1] if no_nome else '')
    nucleos = [nucleo(l) for l in {d['link'] for d in pedidos.values()} if l]
    unicos = {n for n in nucleos if nucleos.count(n) == 1}
    with abrir() as con:
        for i, d in pedidos.items():
            campo, inicio, link, alertas = texto(d['Nome da Campanha']), dia(d['Data de início do pedido']), d['link'], []
            atual = con.execute('SELECT * FROM pedido WHERE id=?', (i,)).fetchone()
            exibido = max(d['dominios'])[1] if d['dominios'] else atual['dominio_exibido'] if atual else ''
            if campo and not norma(d['Pedido']).replace(' ', '').endswith(norma(campo).replace(' ', '')):
                alertas.append('Campanha do campo difere do nome do pedido')
            if not texto(d['Pedido de Inserção']):
                alertas.append('Pedido sem número de PI')
            if not link:
                alertas.append('Pedido sem link do site')
            elif exibido and not (exibido == link or exibido.endswith('.' + link) or link.endswith('.' + exibido)):
                alertas.append('Banner mais exibido em ' + exibido)
            novo = {'nome': d['Pedido'].strip(), 'campanha_id': campanha_de(con, {'campanha': campo or leitor.limpa(d['Pedido']), 'inicio': inicio}),
                    'site_id': site_do_link(con, link, unicos) if link else None,
                    'agencia': texto(d['Order agency']), 'anunciante': texto(d['Anunciante']), 'pi': texto(d['Pedido de Inserção']),
                    'link': link, 'formatos': json.dumps(leitor.tamanhos(texto(d['Formatos']))), 'inicio': inicio,
                    'fim': dia(d['Data de término do pedido']), 'status': texto(d['Status de entrega do pedido']),
                    'impressoes': int(d['Impressões do pedido durante a vida útil'] or 0),
                    'cliques': int(d['Cliques do pedido durante a vida útil'] or 0),
                    'dominio_exibido': exibido, 'alertas': json.dumps(alertas, ensure_ascii=False)}
            if atual and all(atual[k] == v for k, v in novo.items()):
                r['iguais'] += 1
                continue
            r['alteradas' if atual else 'novas'] += 1
            con.execute(f"INSERT INTO pedido(id,{','.join(novo)}) VALUES(?{',?' * len(novo)}) ON CONFLICT(id) DO UPDATE SET "
                        + ','.join(f'{k}=excluded.{k}' for k in novo), (i, *novo.values()))
        con.execute(SEM_USO)
    return r


def importar_qualquer(caminho, nome=None):
    return (importar_gam if Path(nome or caminho).suffix.lower() == '.xlsx' else importar)(caminho, nome)


def importar_pasta():
    copia_seguranca()
    saida = []
    ENTRADA.mkdir(exist_ok=True); PROCESSADOS.mkdir(exist_ok=True)
    for f in sorted(p for p in ENTRADA.iterdir() if p.suffix.lower() in ('.pdf', '.xlsx') and not p.name.startswith('~$')):
        try:
            saida.append(importar_qualquer(f))
        except Erro as e:
            saida.append({'arquivo': f.name, 'erro': str(e)})
            continue
        destino = PROCESSADOS / f.name
        n = 1
        while destino.exists():
            n += 1
            destino = PROCESSADOS / f'{f.stem} ({n}){f.suffix}'
        shutil.move(f, destino)
    return saida


# ---------- edição ----------
def editar_pi(con, pi_id, mud):
    p = con.execute('SELECT * FROM pi WHERE id=?', (pi_id,)).fetchone()
    if not p:
        raise Erro('PI não encontrada')
    for c in ETAPAS + ('conferida',):
        if c in mud:
            con.execute(f'UPDATE pi SET {c}=? WHERE id=?', (int(bool(mud[c])), pi_id))
    if 'obs' in mud:
        con.execute('UPDATE pi SET obs=? WHERE id=?', (str(mud['obs'])[:2000], pi_id))
    if not {'inicio', 'fim', 'cnpj', 'formatos'} & set(mud):
        return
    d = json.loads(p['dados'])
    for c in ('inicio', 'fim'):
        if c in mud:
            try:
                d[c] = datetime.strptime(mud[c], '%Y-%m-%d').date().isoformat()
            except (ValueError, TypeError):
                raise Erro('Data inválida')
    if 'cnpj' in mud:
        d['cnpj_original'], d['cnpj'] = mud['cnpj'], re.sub(r'\D', '', mud['cnpj'])
        if not leitor.cnpj_valido(d['cnpj']):
            raise Erro('CNPJ inválido')
        con.execute('INSERT OR IGNORE INTO apelido VALUES(?,?,?)', (norma(d['veiculo']), d['cnpj'], p['site_id']))
    if 'formatos' in mud:
        d['formatos'], d['formato_cortado'] = leitor.tamanhos(mud['formatos']), False
        if not d['formatos']:
            raise Erro('Escreva os tamanhos como 300x250, 728x90')
    gravar(con, pi_id, d, leitor.validar(d))
    if 'inicio' in mud:
        con.execute('UPDATE pi SET campanha_id=? WHERE id=?', (campanha_de(con, d), pi_id))
        con.execute(SEM_USO)


def dinheiro(v):
    """'R$ 1.234,56', '1234,56', '1.500' ou '1500' -> centavos. Vazio apaga."""
    s = re.sub(r'[R$\s]', '', str(v or ''))
    if not s:
        return None
    if ',' in s or re.fullmatch(r'\d{1,3}(\.\d{3})+', s):
        s = s.replace('.', '').replace(',', '.')
    if not re.fullmatch(r'\d{1,9}(\.\d{1,2})?', s):
        raise Erro('Valor inválido. Escreva como 1.234,56')
    reais, _, cent = s.partition('.')
    return int(reais) * 100 + int(cent.ljust(2, '0') or 0)


def editar_pedido(con, pid, mud):
    p = con.execute('SELECT valor, liquido FROM pedido WHERE id=?', (pid,)).fetchone()
    if not p:
        raise Erro('Pedido não encontrado')
    novo = {c: dinheiro(mud[c]) if c in mud else p[c] for c in ('valor', 'liquido')}
    if None not in novo.values() and novo['liquido'] > novo['valor']:
        raise Erro('O líquido do portal não pode ser maior que o valor negociado')
    con.execute('UPDATE pedido SET valor=?, liquido=? WHERE id=?', (novo['valor'], novo['liquido'], pid))
    return novo


# ---------- consultas ----------
def numero_pi(n):
    """'037291' = '37291' e '12961/2022' = '12961'; '26/667' fica como está."""
    return re.sub(r'/20\d\d$', '', (n or '').strip()).lstrip('0')


def chave_agencia(nome):
    """'MENE E PORTELLA PUBLICIDADE LTDA.' (PI) e 'Agencia Mene & Portella' (Ad Manager) -> 'mene-portella'."""
    p = norma(nome).split()
    return '-'.join([x for x in p if x not in ('AGENCIA', 'PUBLICIDADE', 'LTDA', 'E', 'DE', 'COMUNICACAO', 'INT')] or p).lower()


def painel(con):
    """Linhas enxutas; a tela soma e filtra."""
    ped = con.execute('SELECT agencia, campanha_id, site_id, inicio, impressoes, cliques, formatos FROM pedido ORDER BY id DESC').fetchall()
    pi = con.execute('SELECT a.nome, campanha_id, site_id, inicio, total, liquido FROM pi JOIN agencia a ON a.cnpj=agencia_cnpj').fetchall()
    chaves = {n: chave_agencia(n) for n in {r[0] for r in ped + pi}}
    nomes = {}
    for r in ped + pi:  # o nome do Ad Manager tem prioridade
        nomes.setdefault(chaves[r[0]], r[0])
    return {'agencias': nomes, 'campanhas': dict(con.execute('SELECT id, titulo FROM campanha').fetchall()),
            'sites': dict(con.execute('SELECT id, nome FROM site').fetchall()),
            'pedidos': [[chaves[r[0]], *r[1:6], json.loads(r[6])] for r in ped],
            'pis': [[chaves[r[0]], *r[1:]] for r in pi]}


def campanhas(con):
    return dic(con.execute(f"""
      WITH x AS (SELECT campanha_id, COUNT(*) pis, SUM(total) total, SUM(liquido) liquido, MIN(inicio) inicio, MAX(fim) fim,
          GROUP_CONCAT(DISTINCT a.nome) agencias, SUM(alertas<>'[]' AND NOT conferida) alertas, {','.join(f'SUM({e}) {e}' for e in ETAPAS)}
          FROM pi JOIN agencia a ON a.cnpj=agencia_cnpj GROUP BY campanha_id),
        g AS (SELECT campanha_id, COUNT(*) pedidos, MIN(inicio) inicio, MAX(fim) fim, GROUP_CONCAT(DISTINCT NULLIF(agencia,'')) agencias,
          SUM(impressoes) impressoes, SUM(cliques) cliques FROM pedido GROUP BY campanha_id)
      SELECT c.*, COALESCE(x.pis,0) pis, x.total, x.liquido, COALESCE(x.alertas,0) alertas, {','.join('x.' + e for e in ETAPAS)},
        COALESCE(g.pedidos,0) pedidos, g.impressoes, g.cliques, COALESCE(x.inicio,g.inicio) inicio, COALESCE(x.fim,g.fim) fim,
        COALESCE(x.agencias,g.agencias,'') agencias,
        (SELECT COUNT(*) FROM (SELECT site_id FROM pi WHERE campanha_id=c.id
          UNION SELECT site_id FROM pedido WHERE campanha_id=c.id AND site_id IS NOT NULL)) portais
      FROM campanha c LEFT JOIN x ON x.campanha_id=c.id LEFT JOIN g ON g.campanha_id=c.id
      ORDER BY COALESCE(x.inicio,g.inicio) DESC, c.titulo"""))


def pedidos(con, onde, args=()):
    saida = dic(con.execute('SELECT g.*, s.nome site, c.titulo campanha FROM pedido g LEFT JOIN site s ON s.id=g.site_id '
                            'JOIN campanha c ON c.id=g.campanha_id ' + onde, args))
    docs = {(chave_agencia(d['agencia']), numero_pi(d['numero'])): d for d in dic(con.execute(
        "SELECT p.id, p.numero, p.total, p.liquido, p.arquivo_id, p.pagina, a.nome agencia, json_extract(p.dados,'$.cnpj') cnpj, "
        "json_extract(p.dados,'$.razao_social') razao FROM pi p JOIN agencia a ON a.cnpj=p.agencia_cnpj"))}
    for p in saida:
        for c in ('alertas', 'formatos'):
            p[c] = json.loads(p[c])
        p['doc'] = docs.get((chave_agencia(p['agencia']), numero_pi(p['pi']))) if p['pi'] else None
        p['agencia_chave'] = chave_agencia(p['agencia'])
    return saida


SQL_PI = f"""SELECT p.id, p.numero, p.inicio, p.fim, p.total, p.liquido, p.alertas, p.conferida, p.arquivo_id, p.pagina, p.obs,
  {','.join('p.' + e for e in ETAPAS)}, s.id site_id, s.nome site, s.dominio, c.id campanha_id, c.titulo campanha, a.nome agencia,
  json_extract(p.dados,'$.cnpj') cnpj, json_extract(p.dados,'$.veiculo') veiculo, json_extract(p.dados,'$.razao_social') razao, json_extract(p.dados,'$.itens') itens,
  NOT EXISTS(SELECT 1 FROM pi x WHERE x.site_id=p.site_id AND x.inicio<p.inicio)
    AND NOT EXISTS(SELECT 1 FROM pedido g WHERE g.site_id=p.site_id AND g.inicio<p.inicio AND g.pi<>p.numero) site_novo,
  (SELECT json_group_array(json_object('t', f.tamanho, 'novo', NOT EXISTS(
      SELECT 1 FROM pi x JOIN pi_formato y ON y.pi_id=x.id
      WHERE x.site_id=p.site_id AND y.tamanho=f.tamanho AND x.inicio<p.inicio)
      AND NOT EXISTS(SELECT 1 FROM pedido g, json_each(g.formatos) j
      WHERE g.site_id=p.site_id AND j.value=f.tamanho AND g.inicio<p.inicio AND g.pi<>p.numero)))
   FROM pi_formato f WHERE f.pi_id=p.id) formatos
  FROM pi p JOIN site s ON s.id=p.site_id JOIN campanha c ON c.id=p.campanha_id JOIN agencia a ON a.cnpj=p.agencia_cnpj """


def pis(con, onde, args=()):
    saida = dic(con.execute(SQL_PI + onde, args))
    for p in saida:
        for c in ('alertas', 'formatos', 'itens'):
            p[c] = json.loads(p[c] or '[]')
    return saida


def campanha(con, cid):
    c = con.execute('SELECT * FROM campanha WHERE id=?', (cid,)).fetchone()
    if not c:
        raise Erro('Campanha não encontrada')
    lista = pis(con, 'WHERE p.campanha_id=? ORDER BY p.total DESC, s.nome', (cid,))
    # Falha na numeração: só avisa buracos pequenos, pois a agência usa a mesma sequência para outros clientes.
    faltam = []
    for ag in {p['agencia'] for p in lista}:
        n = sorted((int(p['numero'].split('/')[0]), p['numero']) for p in lista if p['agencia'] == ag and p['numero'].split('/')[0].isdigit())
        for (x, _), (y, _) in zip(n, n[1:]):
            if 1 < y - x <= 4:
                faltam += list(range(x + 1, y))
    faltam = [n for n in faltam if not any(int(r[0].split('/')[0]) == n for r in con.execute(
        'SELECT numero FROM pi WHERE agencia_cnpj IN (SELECT agencia_cnpj FROM pi WHERE campanha_id=?)', (cid,)))]
    return {**dict(c), 'pis': lista, 'faltam': faltam,
            'pedidos': pedidos(con, 'WHERE g.campanha_id=? ORDER BY g.nome', (cid,)),
            # só quando o portal tem um CNPJ; com dois, a tela não adivinha qual é o da campanha
            'cnpjs': dict(con.execute("SELECT site_id, MAX(cnpj) FROM apelido WHERE cnpj<>'' GROUP BY site_id HAVING COUNT(DISTINCT cnpj)=1").fetchall())}


def sites(con):
    return dic(con.execute("""SELECT s.*, COUNT(p.id) pis, SUM(p.liquido) liquido,
      (SELECT COUNT(*) FROM (SELECT campanha_id FROM pi WHERE site_id=s.id UNION SELECT campanha_id FROM pedido WHERE site_id=s.id)) campanhas,
      (SELECT MAX(d) FROM (SELECT MAX(inicio) d FROM pi WHERE site_id=s.id UNION SELECT MAX(inicio) FROM pedido WHERE site_id=s.id)) ultima,
      (SELECT SUM(impressoes) FROM pedido WHERE site_id=s.id) impressoes,
      (SELECT GROUP_CONCAT(t) FROM (SELECT f.tamanho t FROM pi_formato f JOIN pi x ON x.id=f.pi_id WHERE x.site_id=s.id
        UNION SELECT j.value FROM pedido g, json_each(g.formatos) j WHERE g.site_id=s.id)) tamanhos,
      (SELECT GROUP_CONCAT(DISTINCT cnpj) FROM apelido WHERE site_id=s.id AND cnpj<>'') cnpjs
      FROM site s LEFT JOIN pi p ON p.site_id=s.id GROUP BY s.id ORDER BY s.nome"""))


def site(con, sid):
    s = con.execute('SELECT * FROM site WHERE id=?', (sid,)).fetchone()
    if not s:
        raise Erro('Site não encontrado')
    return {**dict(s), 'apelidos': dic(con.execute('SELECT nome, cnpj FROM apelido WHERE site_id=?', (sid,))),
            'pis': pis(con, 'WHERE p.site_id=? ORDER BY p.inicio DESC', (sid,)),
            'pedidos': pedidos(con, 'WHERE g.site_id=? ORDER BY g.inicio DESC, g.nome', (sid,))}


def conferir(con):
    return {'pis': pis(con, "WHERE p.alertas<>'[]' AND NOT p.conferida ORDER BY p.inicio DESC"),
            'paginas': dic(con.execute('SELECT d.*, a.nome arquivo FROM pendencia d JOIN arquivo a ON a.id=d.arquivo_id WHERE NOT resolvida')),
            'sugestoes': sugestoes(con)}


import detalhe  # no fim: detalhe usa este módulo
