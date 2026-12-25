# Auditoria contínua da execução orçamentária federal

Pipeline em Python que analisa **100% das linhas** da base mensal de despesas do Portal da Transparência, aplica seis testes de auditoria e gera um **score de risco de 0 a 100** por linha. O resultado alimenta um dashboard interativo (HTML e Power BI).

O estudo de caso usa as **despesas de outubro de 2026**: 69.819 linhas, 36 órgãos superiores, 3.171 unidades gestoras e R$ 486,6 bilhões pagos.

> **Aviso:** o score indica prioridade de revisão, não prova de irregularidade. Unidades grandes e legítimas aparecem no topo por causa do volume. Este projeto não aponta fraude, só onde um auditor deveria olhar primeiro.

## Principais resultados

| Nível de risco | Linhas |
|---|---|
| Crítico | 114 |
| Alto | 165 |
| Médio | 736 |
| Baixo | 68.804 |

- **R$ 31,2 bilhões** foram pagos em linhas de nível Alto ou Crítico, cerca de **6,4%** do total pago no mês.
- **Lei de Benford:** o valor liquidado e o valor pago seguem a distribuição esperada (MAD de 0,001 no 1º dígito e de 0,004 no 2º). O **valor empenhado não passa no 2º dígito** (MAD de 0,015), porque empenho é uma estimativa e concentra números redondos.
- **Calibragem:** a primeira versão do teste de Benford por linha marcava 12,6% da base, o que não discrimina nada. Ao exigir z maior que 3 e pelo menos 20% acima do esperado, a taxa caiu para 2,3%.

## Os seis testes

| Teste | Como funciona | Peso no score |
|---|---|---|
| Outlier no elemento | Z robusto (mediana e MAD) do valor pago ou empenhado dentro do mesmo elemento de despesa | 30 |
| Anomalia (ML) | Isolation Forest sobre valores, razões do ciclo da despesa (empenho, liquidação, pagamento) e z dentro do elemento | 25 |
| Anulação grande | Anulação de empenho de R$ 1 milhão ou mais | 15 |
| Benford | Pares de 2 primeiros dígitos sobre-representados no valor pago | 10 |
| Valor redondo | Valores múltiplos de R$ 10 mil e a partir de R$ 50 mil | 10 |
| Estorno grande | Estorno de pagamento ou liquidação de R$ 1 milhão ou mais | 10 |

Níveis: Baixo (0 a 14), Médio (15 a 29), Alto (30 a 49) e Crítico (50 ou mais). Todos os limiares ficam no topo de `auditoria_execucao_orcamentaria.py` e podem ser ajustados.

## Dashboard

- **HTML interativo:** `dashboard/dashboard_auditoria_out2026.html`, com KPIs, órgãos com mais valor em risco, teste de Benford interativo e tabela filtrável das linhas Alto e Crítico. É um arquivo único e pode ser publicado com o GitHub Pages.
- **Power BI:** importe `linhas_risco.csv` e os resumos gerados em `saida_execucao/`.

![Níveis de risco](docs/img/niveis_risco.png)
![Risco por órgão](docs/img/risco_por_orgao.png)
![Benford, 2º dígito do empenhado](docs/img/benford_d2_empenhado.png)

## Estrutura do repositório

```
.
├── auditoria_execucao_orcamentaria.py   # pipeline principal (base de execução orçamentária)
├── auditoria_eda.py                     # versão para bases de pagamentos com favorecido e data
├── gerar_dados_exemplo.py               # gera dados sintéticos com fraudes plantadas
├── requirements.txt
├── dashboard/
│   └── dashboard_auditoria_out2026.html
├── docs/img/                            # gráficos usados neste README
├── dados/                               # NÃO versionado (veja abaixo)
└── saida_execucao/                      # gerada pelo script
```

## Como rodar

```bash
pip install -r requirements.txt

# 1. baixe o CSV mensal de despesas no Portal da Transparência (Download de dados > Despesas)
#    e coloque o .zip (ou o .csv) em dados/
# 2. rode a partir da raiz do projeto
python auditoria_execucao_orcamentaria.py
```

O arquivo lido é definido em `CSV_PATH`, no topo do script (por padrão `dados/202610_Despesas.zip`). A pasta `dados/` e a `saida_execucao/` não vão para o Git por causa do tamanho. Adicione ao `.gitignore`:

```
dados/
saida_execucao/
```

Saídas geradas em `saida_execucao/`: `linhas_risco.csv` (tabela principal), `resumo_orgao.csv`, `resumo_elemento.csv`, `benford.csv` e gráficos em PNG. Os CSVs saem com `;` e vírgula decimal, prontos para o Power BI em português. Para o padrão internacional, troque `EXPORT_PT_BR` para `False`.

## Dois scripts, duas bases

A base mensal de despesas do Portal é **agregada** (unidade gestora, ação e elemento de despesa), sem favorecido, data ou documento. Por isso `auditoria_execucao_orcamentaria.py` usa testes de padrão numérico e comparação entre pares.

Para bases transacionais, com favorecido e data de pagamento, use `auditoria_eda.py`. Ele roda também duplicidade, fracionamento (compras logo abaixo do limite de dispensa) e pagamentos em fim de semana. Antes de usar o fracionamento, confira o valor vigente em `LIMITE_DISPENSA`. O `gerar_dados_exemplo.py` cria um CSV sintético para testar esse pipeline.

## Limitações

- Os valores são agregados, então um valor atípico pode ser um conjunto legítimo de operações.
- Benford não vale para valores tabelados ou com teto, como salários e tarifas fixas.
- O score é uma regra de priorização com pesos escolhidos manualmente, não um modelo calibrado com fraudes rotuladas.
- Pagamentos de dívida pública, previdência e transferências constitucionais têm valores enormes e legítimos, e precisam de contexto na leitura.

## Próximos passos

- Rodar vários meses e acompanhar a evolução do risco por órgão.
- Cruzar com bases por documento e favorecido, quando disponíveis.
- Ajustar os pesos com feedback de quem faz auditoria na prática.

## Tecnologias

Python (pandas, NumPy, SciPy, scikit-learn, Matplotlib), Chart.js, HTML e CSS, Power BI e DAX.

## Autor

Adrian José De Souza · [LinkedIn]www.linkedin.com/in/adrian-josé-de-souza

## Licença

MIT
