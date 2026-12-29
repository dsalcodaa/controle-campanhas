# Controle de Campanhas

Plataforma local para controlar as PIs das campanhas de sites. Lê os PDFs sem IA.

## Uso
- `ABRIR.bat`: abre a tela em http://127.0.0.1:8765. Feche a janela preta para encerrar.
- Todo mês: arraste os PDFs para a tela, ou coloque-os em `ENTRADA` e rode `ATUALIZAR.bat`.
- Depois, resolva o que aparecer em **Conferir**.

Reimportar o mesmo PDF não duplica. PI reenviada com mudança guarda a versão anterior no banco e gera alerta.

## Relatório do Ad Manager
Em Relatórios interativos, exportar em XLSX com as colunas: Pedido, ID do pedido, Nome da Campanha, Pedido de Inserção, Endereço do veículo,
Formatos, datas de início e término do pedido, Status de entrega do pedido, Order agency, Anunciante, impressões e cliques do pedido durante a vida útil.
Importar como os PDFs. Reimportar atualiza pelo ID do pedido. A coluna Domínio é opcional e esconde pedidos anteriores a dez/2024:
para histórico, exportar um arquivo com ela e outro sem. O Ad Manager só entrega os últimos 3 anos.

## Relatório para impressão
Na campanha: **Imprimir relatório** (resumo, resumo com uma página por portal, ou um portal). Usa a impressão do navegador, que também salva em PDF.
O valor vem da PI em PDF com o mesmo número e agência. Sem PDF, digite em "Ver pedido", na campanha: fica salvo e reimportar o GAM não apaga.
CPM = valor negociado / impressões x 1.000. CPC = valor negociado / cliques.

## Versão on-line
`python publicar.py --enviar` gera e publica uma cópia só de consulta no GitHub Pages, com os dados criptografados.
A senha fica em `dados/senha-online.txt`. Para trocar, apague o arquivo e publique de novo.
E-mail, telefone, observação, PDFs e a tela Conferir não vão. Precisa de `pip install cryptography`.

## Público (relatórios de detalhe do Ad Manager)
Navegador, Sistema operacional, Categoria de dispositivo, Dia da semana, Cidade (com País e ID da cidade), Tamanho do criativo renderizado e Bloco de anúncios.
Colunas obrigatórias: ID do pedido e Total de impressões. Exportar em XLSX com "Incluir propriedades do relatório" (de lá sai o período).
- Reimportar o mesmo período, ou um maior, substitui. Períodos separados somam. Período que cruza com outro é recusado.
- Todo mês: exportar a partir do dia seguinte ao último período importado.
- O Ad Manager exporta até 1 milhão de linhas: Cidades precisa ir por semestre.
- Ficam em `dados/detalhe.db`, fora do backup; para refazer, reimportar os XLSX de `PROCESSADOS`.

## Agências e desempenho
- **Agências**: ranking por métrica e ano. Cada agência tem evolução mensal, ranking de portais e de campanhas.
- **Campanha**: desempenho por portal, com participação, comparação com a mediana da campanha e os pedidos de cada um.
- Impressões e cliques são o total de cada pedido, lançado no mês em que ele começou.
- CTR só entra na disputa a partir de 1.000 impressões. Pedido sem agência no Ad Manager fica fora do ranking.

## Layouts reconhecidos
- View 360 (2021 e 2022)
- Mene e Portella (2020)

Página de outro layout não é adivinhada: vai para Conferir. Para uma agência nova, criar uma função em `leitor.py`
(como `layout_mene`), incluir em `ler_pagina` e reimportar o PDF: só as páginas pendentes entram.

## Dados
- `dados/controle.db`: banco. `dados/backup`: 15 últimas cópias, feitas antes de importar ou juntar sites.
- `dados/pdfs`: PDFs usados pelos links da tela.
- Valores em centavos. "Líquido" é o que o site recebe: "Valor Líquido / Veículo" na View 360 e "Valor Faturado" na Mene.
- "Novo" significa primeira vez nas PIs importadas e nos pedidos importados do Ad Manager.

A pasta tem CNPJ, contato e valores: não publicar. A tela só responde nesta máquina e não tem login.

Teste: `python teste.py`. Dependências: `pip install pymupdf openpyxl`.
