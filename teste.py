"""python teste.py — confere leitor, reimportação e junção num banco temporário, com PDFs gerados na hora."""
import tempfile
from datetime import datetime
from pathlib import Path
import openpyxl, pymupdf
import banco, detalhe, leitor

assert leitor.cnpj_valido('04.665.345/0001-15') and not leitor.cnpj_valido('04.665.345/0001-16')
assert leitor.tamanhos('300 X 250/ 970X90PX/300x250 px/ 970X') == ['300x250', '970x90']
assert leitor.centavos('40.526,31') == 4052631 and leitor.centavos('27') is None
assert banco.chave_agencia('MENE E PORTELLA PUBLICIDADE LTDA.') == banco.chave_agencia('Agencia Mene & Portella') == 'mene-portella'
assert banco.nucleo('PORTAL TEFÉNEWS') == banco.nucleo('Site Tefé News.com')


def pdf(caminho, numero, veiculo, cnpj, total='1.000,00', extra=''):
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)
    t = lambda x, y, s: pg.insert_text((x, y), s, fontsize=6)
    t(40, 20, 'AGENCIA TESTE LTDA'); t(40, 30, 'CNPJ: 08.530.304/0001-72'); t(680, 40, numero)
    t(350, 95, 'VEÍCULO'); t(400, 95, veiculo); t(660, 95, 'PERÍODO'); t(720, 95, 'Setembro/2020')
    t(350, 105, 'RAZÃO SOCIAL'); t(400, 105, 'EMPRESA X'); t(350, 115, 'CNPJ'); t(400, 115, cnpj); t(660, 115, 'PLANILHA')
    t(40, 150, 'Campanha:   TESTE'); t(40, 200, 'COLOCAÇÃO')
    t(40, 220, 'PERÍODO DE VEICULAÇÃO: 09/09 A 15/09/2020'); t(40, 235, 'FORMATO: 728X90PX' + extra)
    t(600, 400, 'VALOR NEGOCIADO R$   ' + total); t(600, 410, 'DESCONTO PADRÃO R$   200,00'); t(600, 420, 'VALOR FATURADO R$   800,00')
    t(40, 440, 'Ficará a critério do veículo LightBox 400x400')
    doc.new_page().insert_text((50, 50), 'pagina de outra coisa qualquer ' * 6)
    doc.save(caminho); doc.close()


with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    banco.DADOS = t / 'dados'
    pdf(t / 'a.pdf', '000101', 'PORTAL ALFA', '04.354.908/0001-54')
    r = banco.importar(t / 'a.pdf')
    assert (r['novas'], r['nao_lidas']) == (1, 1), r
    with banco.abrir() as con:
        p = banco.pis(con, '')[0]
        assert (p['inicio'], p['fim'], p['total'], p['liquido']) == ('2020-09-09', '2020-09-15', 100000, 80000), p
        assert [f['t'] for f in p['formatos']] == ['728x90'] and p['alertas'] == [], p
        banco.editar_pi(con, p['id'], {'home': 1})
    assert banco.importar(t / 'a.pdf')['iguais'] == 1            # reprocessa por causa da página não lida, sem duplicar
    pdf(t / 'b.pdf', '000101', 'PORTAL ALFA', '04.354.908/0001-54', '1.500,00', '/300X250')
    assert banco.importar(t / 'b.pdf')['alteradas'] == 1
    pdf(t / 'c.pdf', '000102', 'SITE ALFA NEWS', '04.354.908/0001-54')
    banco.importar(t / 'c.pdf')
    with banco.abrir() as con:
        lista = banco.pis(con, 'ORDER BY p.id')
        assert len(lista) == 2 and lista[0]['home'] == 1          # o que a pessoa marcou não se perde
        assert any('reenviada' in a for a in lista[0]['alertas']) and any('não bate' in a for a in lista[0]['alertas'])
        assert con.execute('SELECT COUNT(*) FROM pi_versao').fetchone()[0] == 1
        s = banco.sugestoes(con)
        assert len(s) == 1
        banco.juntar(con, s[0]['a'], s[0]['b'])
        assert len(banco.sites(con)) == 1 and banco.sites(con)[0]['pis'] == 2

    # Relatório do Ad Manager
    def gam(caminho, linhas):
        w = openpyxl.Workbook()
        w.active.append(['Relatório'])
        a = w.create_sheet('Ad Manager Report')
        a.append([*banco.COLUNAS_GAM, 'Domínio', 'Impressões do servidor de anúncios'])
        for l in linhas:
            a.append(l)
        w.save(caminho)
    ini, fim = datetime(2025, 4, 1), datetime(9999, 12, 31)
    linha = lambda i, link, imp, dom='', n=0, pi='77': [f'001 {link} ABR25 - TESTE', i, 'TESTE', pi, link, '728x90, 300x250', ini, fim, 'Concluída', 'AG', 'AN', imp, 1, dom, n]
    gam(t / 'g.xlsx', [linha(1, 'portalbeta.com.br', 10, 'google.com', 9), linha(1, 'portalbeta.com.br', 10, 'outro.com', 1), linha(2, 'alfa.com.br', 5), linha(3, '', 0, pi='0')])
    r = banco.importar_qualquer(t / 'g.xlsx')
    assert r['novas'] == 3 and banco.importar_gam(t / 'g.xlsx')['iguais'] == 3, r
    with banco.abrir() as con:
        g = {p['id']: p for p in banco.pedidos(con, '')}
        assert g[1]['dominio_exibido'] == 'outro.com' and g[1]['alertas'] == ['Banner mais exibido em outro.com'] and g[1]['fim'] is None, g[1]
        assert g[3]['site_id'] is None and len(g[3]['alertas']) == 2, g[3]
        alfa = con.execute("SELECT * FROM site WHERE id=?", (g[2]['site_id'],)).fetchone()
        assert alfa['dominio'] == 'alfa.com.br' and len(banco.sites(con)) == 2      # ligou ao PORTAL ALFA das PIs
        assert [c['pedidos'] for c in banco.campanhas(con)] == [3, 0]
        d = banco.painel(con)
        assert len(d['pedidos']) == 3 and len(d['pis']) == 2 and set(d['agencias']) == {'ag', 'teste'}, d['agencias']
        banco.juntar(con, g[2]['site_id'], g[1]['site_id'])
    gam(t / 'g.xlsx', [linha(1, 'portalbeta.com.br', 20)])
    assert banco.importar_gam(t / 'g.xlsx')['alteradas'] == 1
    with banco.abrir() as con:
        p = banco.pedidos(con, 'WHERE g.id=1')[0]
        assert (p['impressoes'], p['site_id'], p['dominio_exibido']) == (20, g[2]['site_id'], 'outro.com'), p   # junção e domínio não se perdem

    # Valor digitado e valor da PI em PDF
    assert [banco.dinheiro(x) for x in ('R$ 1.234,56', '1500', '1.500', '1234.5', '')] == [123456, 150000, 150000, 123450, None]
    assert banco.numero_pi('037291') == '37291' and banco.numero_pi('12961/2022') == '12961' and banco.numero_pi('26/667') == '26/667'
    for ruim in ('abc', '-5', '1,234,5'):
        try:
            banco.dinheiro(ruim); assert False, ruim
        except banco.Erro:
            pass
    with banco.abrir() as con:
        assert banco.editar_pedido(con, 1, {'valor': '2.000,00', 'liquido': '1.600,00'}) == {'valor': 200000, 'liquido': 160000}
        try:
            banco.editar_pedido(con, 1, {'liquido': '3.000,00'}); assert False
        except banco.Erro:
            pass
        con.execute("UPDATE pedido SET agencia='Teste', pi='101' WHERE id=2")
    gam(t / 'g.xlsx', [linha(1, 'portalbeta.com.br', 21)])
    banco.importar_gam(t / 'g.xlsx')
    with banco.abrir() as con:
        g = {p['id']: p for p in banco.pedidos(con, '')}
        assert (g[1]['impressoes'], g[1]['valor'], g[1]['doc']) == (21, 200000, None), g[1]   # reimportar não apaga o valor
        assert g[2]['doc']['total'] == 150000, g[2]
        con.execute("UPDATE pedido SET agencia='AG', pi='77' WHERE id=2")

    # Relatórios de detalhe
    def det(caminho, periodo, linhas):
        w = openpyxl.Workbook()
        w.active.append(['Período', periodo])
        a = w.create_sheet('Cópia')
        a.append(['Pedido', 'ID do pedido', 'País', 'Cidade', 'ID do país', 'ID da cidade', 'Total de impressões'])
        for l in linhas:
            a.append(l)
        w.save(caminho)
    total = lambda con, **f: detalhe.publico(con, **f)['dims'].get('cidade', {}).get('total', 0)
    mao = lambda i, n: ['x', i, 'Brasil', 'Manaus', 2076, 1001511, n]
    det(t / 'd1.xlsx', 'dez. 28, 2023 - jun. 30, 2024', [mao(1, 6), ['x', 1, 'Brasil', 'Manaus', 2076, 999, 4], mao(2, 5), ['x', 1, 'Chile', '-', 1, 0, 3]])
    det(t / 'd2.xlsx', 'jul. 1, 2024 - dez. 31, 2024', [mao(1, 7)])
    det(t / 'd3.xlsx', 'dez. 1, 2024 - jan. 31, 2025', [mao(1, 99)])
    assert banco.importar_qualquer(t / 'd1.xlsx')['novas'] == 4
    banco.importar_gam(t / 'd1.xlsx'); banco.importar_gam(t / 'd2.xlsx')             # repetir não dobra; outro período soma
    try:
        banco.importar_gam(t / 'd3.xlsx'); assert False
    except banco.Erro as erro:
        assert 'cruza' in str(erro)
    with banco.abrir() as con:
        assert total(con) == 25 and total(con, ano='2025') == 25 and total(con, ano='2020') == 0, total(con)
        r = detalhe.publico(con, agencia='ag')
        assert r['dims']['cidade']['linhas'][0] == ['Manaus', 22, 'Brasil'] and r['paises'][1] == ('Chile', 3), r
    try:
        gam(t / 'x.xlsx', []); w = openpyxl.load_workbook(t / 'x.xlsx'); del w['Ad Manager Report']; w.save(t / 'x.xlsx')
        banco.importar_gam(t / 'x.xlsx'); assert False
    except banco.Erro:
        pass
print('ok')
