"""Lê PIs em PDF (uma por página). Sem IA: cada layout de agência tem uma função própria."""
import re, unicodedata
from datetime import date, datetime
import pymupdf

RE_CNPJ = re.compile(r'\d{2}\.\d{3}\.\d{3}[./]\d{4}-\d{2}')
RE_TAM = re.compile(r'(?<!\d)(\d{2,4})\s*(?:PX)?\s*[xX×]\s*(\d{2,4})(?!\d)')
# Parágrafo padrão de formatos opcionais: os tamanhos dali não foram contratados.
RE_OPCIONAIS = re.compile(r'(O (?:portal|site|blog|ve[ií]culo) al[eé]m de|Ficar[aá] a crit[eé]rio)', re.I)


class LayoutDesconhecido(Exception):
    pass


def sem_acento(s):
    return ''.join(c for c in unicodedata.normalize('NFD', s or '') if not unicodedata.combining(c))


def limpa(s):
    return re.sub(r'\s+', ' ', s or '').strip()


def centavos(s):
    return int(re.sub(r'\D', '', s)) if s and re.fullmatch(r'[\d.]*\d,\d{2}', s) else None


def data_iso(s):
    try:
        return datetime.strptime(s.strip(' .'), '%d/%m/%Y').date().isoformat()
    except (ValueError, AttributeError):
        return None


def cnpj_valido(c):
    c = re.sub(r'\D', '', c or '')
    if len(c) != 14 or c == c[0] * 14:
        return False
    for n in (12, 13):
        pesos = ([5, 4, 3, 2] if n == 12 else [6, 5, 4, 3, 2]) + [9, 8, 7, 6, 5, 4, 3, 2]
        r = sum(int(a) * b for a, b in zip(c, pesos)) % 11
        if int(c[n]) != (0 if r < 2 else 11 - r):
            return False
    return True


def tamanhos(texto):
    vistos = []
    for a, b in RE_TAM.findall(texto or ''):
        t = f'{int(a)}x{int(b)}'
        if t not in vistos:
            vistos.append(t)
    return vistos


def busca(padrao, texto, flags=0):
    m = re.search(padrao, texto, flags)
    return limpa(m.group(1)) if m else None


def meio(w):
    return (w[1] + w[3]) / 2


class Coluna:
    """Bloco 'rótulo: valor' do PDF; acha o valor pela posição, não pela ordem do texto."""

    def __init__(self, palavras, rotulo, rotulo_proxima=None):
        achados = [w for w in palavras if w[4].rstrip(':') == rotulo]
        if not achados:
            raise LayoutDesconhecido(f'rótulo "{rotulo}" não encontrado')
        self.r = min(achados, key=lambda w: w[1])
        self.p, self.fim = palavras, 1e9
        if rotulo_proxima:
            prox = [w for w in palavras if w[4].rstrip(':') == rotulo_proxima and w[0] > self.r[0]]
            if not prox:
                raise LayoutDesconhecido(f'rótulo "{rotulo_proxima}" não encontrado')
            self.fim = min(prox, key=lambda w: w[1])[0] - 3
        linha = [w for w in self._linha(self.r) if w[0] > self.r[2]]
        if not linha:
            raise LayoutDesconhecido(f'"{rotulo}" sem valor')
        self.x_valor = min(w[0] for w in linha) - 3

    def _linha(self, r):
        return sorted((w for w in self.p if abs(meio(w) - meio(r)) < 4 and w[0] < self.fim), key=lambda w: w[0])

    def valor(self, rotulo, parar=()):
        cand = [w for w in self.p if w[4].rstrip(':') == rotulo and abs(w[0] - self.r[0]) < 8]
        if not cand:
            return ''
        saida = []
        for w in self._linha(min(cand, key=lambda w: w[1])):
            if w[0] < self.x_valor:
                continue
            if w[4] in parar:
                break
            saida.append(w[4])
        return limpa(' '.join(saida))


def tabela_dias(palavras):
    """Linhas da grade de inserções: descrição, dias marcados, quantidade e valores."""
    linhas = []
    for w in sorted(palavras, key=meio):
        if linhas and abs(meio(w) - meio(linhas[-1][0])) < 3:
            linhas[-1].append(w)
        else:
            linhas.append([w])
    ini = next((i for i, l in enumerate(linhas) if sum(bool(re.fullmatch(r'[0-3]\d', w[4])) for w in l) >= 28), None)
    if ini is None:
        raise LayoutDesconhecido('grade de dias não encontrada')
    dias = {int(w[4]): (w[0] + w[2]) / 2 for w in linhas[ini] if re.fullmatch(r'[0-3]\d', w[4])}
    x1, x31 = min(dias.values()) - 6, max(dias.values()) + 6
    itens = []
    for l in linhas[ini + 1:]:
        l = sorted(l, key=lambda w: w[0])
        texto = ' '.join(w[4] for w in l)
        if 'Inser' in texto and 'Total' in texto:
            return itens
        nome = limpa(' '.join(w[4] for w in l if w[2] < x1 and w[4] != '/'))
        marcas = [w for w in l if x1 <= (w[0] + w[2]) / 2 <= x31 and w[4].isdigit()]
        if not nome or not marcas:
            continue
        direita = [w[4] for w in l if (w[0] + w[2]) / 2 > x31]
        valores = [centavos(t) for t in direita if centavos(t) is not None]
        itens.append({
            'descricao': nome,
            'dias': sorted({min(dias, key=lambda d: abs(dias[d] - (w[0] + w[2]) / 2)) for w in marcas}),
            'qtd': next((int(t) for t in direita if t.isdigit()), None),
            'unitario': valores[0] if len(valores) > 1 else None,
            'total': valores[-1] if valores else None})
    raise LayoutDesconhecido('fim da grade de dias não encontrado')


def layout_view360(pal, txt):
    v = Coluna(pal, 'Veículo', 'Mês')
    d = Coluna(pal, 'Mês')
    formato = d.valor('Formato')
    corpo = RE_OPCIONAIS.split(txt[txt.find('Título Campanha'):])[0]
    itens = tabela_dias(pal)
    tam = tamanhos(formato)
    tam += [t for t in tamanhos(corpo) if t not in tam]
    val = lambda r: centavos(busca(r + r'\s*:?\s+([\d.]*\d,\d{2})', txt))
    return {
        'numero': busca(r'Inserção Nº\s*(\S+)', txt),
        'veiculo': v.valor('Veículo'), 'razao_social': v.valor('Razão'),
        'cnpj': v.valor('CNPJ', ('Ins.Est.:',)), 'email': '', 'fone': '',
        'campanha': busca(r'Título Campanha:[ ]*(.*)', txt),
        'inicio': data_iso(busca(r'nicio:\s*(\d\S+)', txt)), 'fim': data_iso(busca(r'Término:\s*(\d\S+)', txt)),
        'formato_original': formato, 'formatos': tam, 'itens': itens,
        # O campo Formato corta o texto comprido; só é problema se o corpo não completar.
        'formato_cortado': bool(re.search(r'\d+\s*[xX]?$|/$', formato)) and not RE_TAM.search(formato[-9:])
                           and not tamanhos(corpo),
        'total': val(r'Total Negociado'), 'comissao': val(r'Comissão / Agência \(\d+%\)'),
        'liquido': val(r'Valor Líquido / Veículo')}


def layout_mene(pal, txt):
    v = Coluna(pal, 'VEÍCULO', 'PERÍODO')
    d = Coluna(pal, 'PERÍODO')
    corpo = RE_OPCIONAIS.split(txt[txt.find('COLOCAÇÃO'):])[0]
    # O início às vezes vem sem ano: "09/09 A 15/09/2020".
    per = re.search(r'PER.ODO DE VE.CULA..O:?\s*(\d\d/\d\d)(/\d{4})?\s+a\s+(\d\d/\d\d)(/\d{4})', corpo, re.I)
    num = [w[4] for w in pal if w[0] > d.r[0] and w[1] < d.r[1] and re.fullmatch(r'\d{5,7}', w[4])]
    val = lambda r: centavos(busca(r + r' R\$\s+([\d.]*\d,\d{2})', txt))
    praca = next((w for w in pal if w[4] == 'E-MAIL' and w[0] > v.r[0]), None)
    email = [w[4] for w in pal if praca and abs(meio(w) - meio(praca)) < 4 and praca[2] < w[0] < v.fim and '@' in w[4]]
    return {
        'numero': num[0] if num else None,
        'veiculo': v.valor('VEÍCULO', ('Tipo',)), 'razao_social': v.valor('RAZÃO'),
        'cnpj': v.valor('CNPJ', ('CONTATO',)), 'email': (email or [''])[0].lower(),
        'fone': re.sub(r'\s*/\s*(\(\s*\)\s*-?)?\s*$', '', v.valor('FONE/FAX', ('REPRES.',))),
        'campanha': busca(r'Campanha:\s+(.*)', txt),
        'inicio': data_iso(per.group(1) + (per.group(2) or per.group(4))) if per else None, 'fim': data_iso(per.group(3) + per.group(4)) if per else None,
        'formato_original': limpa(' '.join(re.findall(r'FORMATOS?[^\n:]*:.*', corpo, re.I))),
        'formatos': tamanhos(corpo), 'itens': [], 'formato_cortado': False,
        'total': val('VALOR NEGOCIADO'), 'comissao': val('DESCONTO PADRÃO'), 'liquido': val('VALOR FATURADO')}


def ler_pagina(pagina):
    txt = unicodedata.normalize('NFC', pagina.get_text(sort=True))
    if len(txt.strip()) < 100:
        raise LayoutDesconhecido('página sem texto (escaneada?)')
    pal = [(*w[:4], unicodedata.normalize('NFC', w[4])) for w in pagina.get_text('words')]
    if 'Pedido de Inserção Nº' in txt and 'Título Campanha' in txt:
        layout, d = 'view360', layout_view360(pal, txt)
    elif 'PLANILHA' in txt and 'VALOR FATURADO' in txt and 'COLOCAÇÃO' in txt:
        layout, d = 'mene', layout_mene(pal, txt)
    else:
        raise LayoutDesconhecido('layout de PI não reconhecido')
    faltam = [c for c in ('numero', 'veiculo', 'campanha') if not d[c]]
    if faltam:
        raise LayoutDesconhecido('não achei: ' + ', '.join(faltam))
    ag = RE_CNPJ.search(txt)
    nome = next(l for l in txt.splitlines() if l.strip())
    d.update(layout=layout, agencia=limpa(nome), agencia_cnpj=re.sub(r'\D', '', ag.group()) if ag else '',
             cnpj_original=d['cnpj'], cnpj=re.sub(r'\D', '', d['cnpj']))
    return d


def validar(d):
    """Lista de problemas que uma pessoa precisa olhar."""
    a = []
    if not d['cnpj']:
        a.append('CNPJ do veículo em branco')
    elif not cnpj_valido(d['cnpj']):
        a.append(f"CNPJ do veículo inválido: {d['cnpj_original']}")
    if not d['formatos']:
        a.append('Sem tamanho de banner válido' + (f" (no PDF: {d['formato_original']})" if d['formato_original'] else ' (campo vazio no PDF)'))
    elif d['formato_cortado']:
        a.append(f"Formato cortado no PDF: {d['formato_original']}")
    if not d['inicio'] or not d['fim']:
        a.append('Período não encontrado')
    elif d['fim'] < d['inicio']:
        a.append('Término antes do início')
    else:
        n = (date.fromisoformat(d['fim']) - date.fromisoformat(d['inicio'])).days + 1
        fora = [i['descricao'] for i in d['itens'] if d['inicio'][:7] == d['fim'][:7] and
                any(not int(d['inicio'][8:]) <= x <= int(d['fim'][8:]) for x in i['dias'])]
        if fora:
            a.append('Dias marcados fora do período: ' + ', '.join(fora))
        parciais = [i['descricao'] for i in d['itens'] if len(i['dias']) < n]
        if parciais:
            a.append('Não roda todos os dias (exige itens de linha separados): ' + ', '.join(parciais))
    if None in (d['total'], d['comissao'], d['liquido']):
        a.append('Valores incompletos')
    elif abs(d['total'] - d['comissao'] - d['liquido']) > 2:
        a.append('Total menos comissão não bate com o líquido do veículo')
    soma = sum(i['total'] or 0 for i in d['itens'])
    if soma and d['total'] and abs(soma - d['total']) > 2:
        a.append('Soma dos itens não bate com o total')
    return a


def ler_pdf(caminho):
    """Gera (página, dados | None, motivo | None)."""
    with pymupdf.open(caminho) as doc:
        for i, pagina in enumerate(doc, 1):
            try:
                yield i, ler_pagina(pagina), None
            except LayoutDesconhecido as e:
                yield i, None, str(e)
