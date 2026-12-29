"""Relatórios de detalhe do Ad Manager: navegador, sistema, dispositivo, dia da semana, cidade, tamanho e bloco.
Fica em dados/detalhe.db, fora do backup: são milhões de linhas e dá para refazer reimportando os XLSX."""
import re, sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
import banco

COLUNAS = {'Categoria do navegador': 'navegador', 'Sistema operacional': 'sistema', 'Categoria de dispositivo': 'dispositivo',
           'Dia da semana': 'dia', 'Cidade': 'cidade', 'Tamanho do criativo renderizado': 'tamanho',
           'Bloco de anúncios (todos os níveis)': 'bloco'}
MESES = 'jan fev mar abr mai jun jul ago set out nov dez'.split()

ESQUEMA = """
CREATE TABLE IF NOT EXISTS lote(id INTEGER PRIMARY KEY, dim TEXT, inicio TEXT, fim TEXT, arquivo TEXT, em TEXT);
CREATE TABLE IF NOT EXISTS valor(id INTEGER PRIMARY KEY, dim TEXT, chave TEXT, nome TEXT, pais TEXT, UNIQUE(dim, chave));
CREATE TABLE IF NOT EXISTS detalhe(pedido_id INT, valor_id INT, lote_id INT, imp INT, PRIMARY KEY(pedido_id, valor_id, lote_id)) WITHOUT ROWID;
"""


@contextmanager
def abrir():
    banco.DADOS.mkdir(exist_ok=True)
    con = sqlite3.connect(banco.DADOS / 'detalhe.db', timeout=60)
    try:
        con.executescript(ESQUEMA)
        with con:
            yield con
    finally:
        con.close()


def periodo(livro):
    """Aba Propriedades: 'dez. 28, 2023 - jun. 30, 2024'."""
    for aba in livro:
        for l in aba.iter_rows(max_row=20, values_only=True):
            if l and l[0] == 'Período':
                d = [date(int(a), MESES.index(m.lower()) + 1, int(dd)).isoformat()
                     for m, dd, a in re.findall(r'([A-Za-zç]{3})[a-zç]*\.? (\d{1,2}), (\d{4})', str(l[1]))]
                if d:
                    return d[0], d[-1]
    raise banco.Erro('exporte com "Incluir propriedades do relatório" marcado, para eu saber o período')


def importar(livro, linhas, cab, nome):
    if 'Total de impressões' not in cab:
        raise banco.Erro('falta a coluna "Total de impressões"')
    ini, fim = periodo(livro)
    pos = {d: cab.index(c) for c, d in COLUNAS.items() if c in cab}
    ped, imp = cab.index('ID do pedido'), cab.index('Total de impressões')
    pais, cod = (cab.index(c) if c in cab else None for c in ('País', 'ID da cidade'))
    if 'cidade' in pos and None in (pais, cod):
        raise banco.Erro('o relatório de cidades precisa das colunas País e ID da cidade')
    soma, valores, n = {}, {}, 0
    for l in linhas:
        if not l[ped]:
            continue
        n += 1
        for dim, i in pos.items():
            v = str(l[i] or '').strip()
            v = '' if v == '-' else v.lower() if dim == 'dia' else v
            p = str(l[pais] or '').strip().strip('-') if dim == 'cidade' else ''
            chave = f'{int(l[cod])}' if dim == 'cidade' and l[cod] else f'{v}|{p}'
            valores[dim, chave] = (v, p)
            k = (int(l[ped]), dim, chave)
            soma[k] = soma.get(k, 0) + int(l[imp] or 0)
    with abrir() as con:
        lotes = {}
        for dim in pos:
            for i, a, b in con.execute('SELECT id, inicio, fim FROM lote WHERE dim=?', (dim,)).fetchall():
                if ini <= a and b <= fim:  # período igual ou maior: substitui
                    con.execute('DELETE FROM detalhe WHERE lote_id=?', (i,))
                    con.execute('DELETE FROM lote WHERE id=?', (i,))
                elif a <= fim and ini <= b:  # sobreposição parcial contaria em dobro
                    raise banco.Erro(f'o período {ini} a {fim} cruza com {a} a {b}, já importado para {dim}. '
                                     f'Exporte a partir do dia seguinte ou um período que cubra o anterior inteiro')
            lotes[dim] = con.execute('INSERT INTO lote(dim,inicio,fim,arquivo,em) VALUES(?,?,?,?,?)', (dim, ini, fim, nome, banco.agora())).lastrowid
        con.executemany('INSERT OR IGNORE INTO valor(dim,chave,nome,pais) VALUES(?,?,?,?)', [(*k, *v) for k, v in valores.items()])
        ids = {(d, c): i for i, d, c in con.execute('SELECT id, dim, chave FROM valor')}
        con.executemany('INSERT INTO detalhe VALUES(?,?,?,?)', sorted((p, ids[d, c], lotes[d], v) for (p, d, c), v in soma.items()))
    return n


def publico(principal, campanha=None, site=None, agencia=None, ano=None, cidades=30, blocos=15):
    """Soma por dimensão dos pedidos escolhidos. Sem filtro, a rede toda."""
    onde, args = ['1'], []
    for c, v in (('campanha_id', campanha), ('site_id', site)):
        if v:
            onde.append(f'{c}=?'); args.append(int(v))
    if ano:
        onde.append('substr(inicio,1,4)=?'); args.append(ano)
    ids = [r[0] for r in principal.execute('SELECT id, agencia FROM pedido WHERE ' + ' AND '.join(onde), args)
           if not agencia or banco.chave_agencia(r[1]) == agencia]
    with abrir() as con:
        con.execute('CREATE TEMP TABLE escolhido(pedido_id INTEGER PRIMARY KEY)')
        con.executemany('INSERT INTO escolhido VALUES(?)', [(i,) for i in ids])
        # CROSS JOIN obriga a partir dos pedidos escolhidos; sem isso o SQLite varre a tabela inteira
        somas = con.execute('SELECT v.dim, v.nome, v.pais, t.s FROM (SELECT valor_id, SUM(imp) s FROM escolhido CROSS JOIN detalhe USING(pedido_id) '
                            'GROUP BY valor_id) t JOIN valor v ON v.id=t.valor_id ORDER BY t.s DESC').fetchall()
        lotes = {d: [a, b] for d, a, b in con.execute('SELECT dim, MIN(inicio), MAX(fim) FROM lote GROUP BY dim')}
    saida, paises = {}, {}
    for dim, nome, pais, s in somas:
        d = saida.setdefault(dim, {})
        d[nome, pais] = d.get((nome, pais), 0) + s  # o Ad Manager usa mais de um código para a mesma cidade (Manaus)
        if dim == 'cidade':
            paises[pais] = paises.get(pais, 0) + s
    r = {'pedidos': len(ids), 'periodos': lotes, 'paises': sorted(paises.items(), key=lambda x: -x[1])[:15], 'dims': {}}
    for dim, d in saida.items():
        l = sorted(([n, s, p] for (n, p), s in d.items()), key=lambda x: -x[1])
        corte = {'cidade': cidades, 'bloco': blocos}.get(dim, 200)
        r['dims'][dim] = {'total': sum(x[1] for x in l), 'quantos': len(l), 'linhas': l[:corte]}
    return r
