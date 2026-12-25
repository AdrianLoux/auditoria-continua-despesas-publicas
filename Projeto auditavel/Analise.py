"""
auditoria_execucao_orcamentaria.py
----------------------------------
Auditoria contínua sobre o CSV mensal de DESPESAS do Portal da Transparência
(ex.: 202610_Despesas.zip). Cada linha dessa base é uma execução orçamentária
AGREGADA (unidade gestora x ação x elemento de despesa), com valores
empenhado / liquidado / pago. Não há favorecido, data nem documento, então os
testes são de padrão numérico e de comparação entre pares:

  1. Lei de Benford (1º, 2º dígito e 2 primeiros dígitos) em empenhado/liquidado/pago
  2. Outlier robusto dentro do mesmo elemento de despesa (mediana + MAD)
  3. Isolation Forest (valores, razões do ciclo da despesa e z dentro do elemento)
  4. Anulação de empenho de grande monta
  5. Estorno/devolução de pagamento de grande monta
  6. Valores "redondos" (múltiplos de R$ 10 mil)

Uso:  python auditoria_execucao_orcamentaria.py
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy import stats
from sklearn.ensemble import IsolationForest

# =====================================================================
# CONFIGURAÇÃO
# =====================================================================
CSV_PATH = Path("dados/dados.zip")   # pode ser o .zip ou o .csv
SEP, ENCODING = ";", "latin-1"
SAIDA = Path("saida_execucao")
EXPORT_PT_BR = True                 # ";" e vírgula decimal (Power BI pt-BR)

Z_OUTLIER = 3.5                     # z robusto (mediana/MAD) dentro do elemento
MIN_ITENS_ELEMENTO = 30             # mínimo de linhas no elemento p/ comparar
ANULACAO_MIN = 1_000_000            # anulação de empenho relevante (R$)
ESTORNO_MIN = 1_000_000             # estorno de pagamento relevante (R$)
REDONDO_MULTIPLO, REDONDO_MIN = 10_000, 50_000
CONTAMINACAO_IF = 0.01
BENFORD_Z = 3.0                     # z mínimo de um par de dígitos (1,96 marca ~17% das linhas)
BENFORD_EXCESSO_MIN = 0.20          # e pelo menos 20% acima do esperado

PESOS = {
    "flag_outlier_elemento": 30,
    "flag_ml": 25,
    "flag_anulacao": 15,
    "flag_benford": 10,
    "flag_redondo": 10,
    "flag_estorno": 10,
}

VAL = {"empenhado": "Valor Empenhado (R$)", "liquidado": "Valor Liquidado (R$)",
       "pago": "Valor Pago (R$)", "rp_pago": "Valor Restos a Pagar Pagos (R$)"}
DIM = {"mes": "Ano e mês do lançamento", "orgao_superior": "Nome Órgão Superior",
       "orgao_subordinado": "Nome Órgão Subordinado", "cod_ug": "Código Unidade Gestora",
       "unidade_gestora": "Nome Unidade Gestora", "uf": "UF", "municipio": "Município",
       "funcao": "Nome Função", "subfuncao": "Nome Subfunção",
       "programa": "Nome Programa Orçamentário", "acao": "Nome Ação",
       "grupo_despesa": "Nome Grupo de Despesa", "elemento": "Nome Elemento de Despesa",
       "modalidade": "Modalidade da Despesa", "autor_emenda": "Nome Autor Emenda"}

LIM_D1 = [(0.006, "Conformidade próxima"), (0.012, "Conformidade aceitável"),
          (0.015, "Conformidade marginal"), (np.inf, "NÃO conformidade")]
LIM_D2 = [(0.008, "Conformidade próxima"), (0.010, "Conformidade aceitável"),
          (0.012, "Conformidade marginal"), (np.inf, "NÃO conformidade")]


# =====================================================================
# CARGA
# =====================================================================
def num(s):
    return pd.to_numeric(s.str.replace(".", "", regex=False)
                          .str.replace(",", ".", regex=False), errors="coerce")


def carregar():
    if not CSV_PATH.exists():
        sys.exit(f"Arquivo {CSV_PATH} não encontrado. Ajuste CSV_PATH.")
    bruto = pd.read_csv(CSV_PATH, sep=SEP, encoding=ENCODING, dtype=str, low_memory=False)
    faltam = [c for c in list(VAL.values()) + list(DIM.values()) if c not in bruto.columns]
    if faltam:
        print("Colunas do arquivo:", list(bruto.columns))
        sys.exit(f"Colunas não encontradas: {faltam}. Ajuste os dicts VAL e DIM.")
    d = pd.DataFrame({k: bruto[c].fillna("NÃO INFORMADO").str.strip() for k, c in DIM.items()})
    for k, c in VAL.items():
        d[k] = num(bruto[c]).fillna(0.0).round(2)
    d.insert(0, "id_linha", np.arange(1, len(d) + 1))
    return d


def perfil(d):
    print("\n" + "=" * 70 + "\nPERFIL DA BASE\n" + "=" * 70)
    print(f"Linhas: {len(d):,} | Mês: {', '.join(sorted(d.mes.unique()))}")
    print(f"Órgãos superiores: {d.orgao_superior.nunique()} | "
          f"Unidades gestoras: {d.cod_ug.nunique():,} | Elementos: {d.elemento.nunique()}")
    tot = d[["empenhado", "liquidado", "pago"]].sum() / 1e9
    print("\nTotais (R$ bilhões):", tot.round(2).to_dict())
    print("\nLinhas com valor zero (%):",
          (d[["empenhado", "liquidado", "pago"]] == 0).mean().mul(100).round(1).to_dict())
    print("Linhas com valor negativo:",
          (d[["empenhado", "liquidado", "pago"]] < 0).sum().to_dict())
    print("\nTop 8 órgãos superiores por valor pago (R$ bi):")
    print((d.groupby("orgao_superior").pago.sum().sort_values(ascending=False)
           .head(8) / 1e9).round(2).to_string())


# =====================================================================
# BENFORD
# =====================================================================
ESP_D1 = pd.Series({k: np.log10(1 + 1 / k) for k in range(1, 10)})
ESP_D2 = pd.Series({k: sum(np.log10(1 + 1 / (10 * j + k)) for j in range(1, 10))
                    for k in range(0, 10)})
ESP_D12 = pd.Series({k: np.log10(1 + 1 / k) for k in range(10, 100)})


def primeiros_digitos(v, n):
    exp = np.floor(np.log10(v))
    return np.floor(v / 10 ** (exp - (n - 1))).astype(int)


def benford(digitos, esperado, limites=None, nome=""):
    n = len(digitos)
    cont = digitos.value_counts().reindex(esperado.index, fill_value=0)
    obs = cont / n
    mad = (obs - esperado).abs().mean()
    z = (((obs - esperado).abs() - 1 / (2 * n)).clip(lower=0)
         / np.sqrt(esperado * (1 - esperado) / n))
    tab = pd.DataFrame({"digito": esperado.index, "esperado": esperado.values,
                        "observado": obs.values, "diferenca": (obs - esperado).values,
                        "z": z.values})
    veredito = None
    if limites:
        veredito = next(t for lim, t in limites if mad <= lim)
        print(f"  Benford {nome}: n = {n:,} | MAD = {mad:.5f} → {veredito} | "
              f"dígitos com z>1,96: {list(tab.loc[tab.z > 1.96, 'digito']) or 'nenhum'}")
    return tab, mad, veredito


# =====================================================================
# TESTES POR LINHA
# =====================================================================
def z_robusto(valor, grupo):
    lv = np.log10(valor.where(valor > 0))
    med = lv.groupby(grupo).transform("median")
    mad = (lv - med).abs().groupby(grupo).transform("median")
    n = lv.groupby(grupo).transform("count")
    z = 0.6745 * (lv - med) / mad.replace(0, np.nan)
    return z.where(n >= MIN_ITENS_ELEMENTO)


def slog(v):
    return np.sign(v) * np.log10(1 + v.abs())


def aplicar_testes(d):
    # --- Benford por linha (valor pago): 2 primeiros dígitos sobre-representados
    pos = d.pago > 0
    dig12 = pd.Series(0, index=d.index)
    dig12[pos] = primeiros_digitos(d.pago[pos], 2)
    t12, _, _ = benford(dig12[pos], ESP_D12)
    sobre = t12.loc[(t12.z > BENFORD_Z) & (t12.diferenca > 0)
                    & (t12.diferenca / t12.esperado >= BENFORD_EXCESSO_MIN), "digito"]
    d["flag_benford"] = pos & dig12.isin(sobre)

    # --- outlier robusto dentro do elemento de despesa
    d["z_pago_elemento"] = z_robusto(d.pago, d.elemento)
    d["z_empenhado_elemento"] = z_robusto(d.empenhado, d.elemento)
    d["flag_outlier_elemento"] = ((d.z_pago_elemento > Z_OUTLIER)
                                  | (d.z_empenhado_elemento > Z_OUTLIER))

    # --- anulações e estornos grandes
    d["flag_anulacao"] = d.empenhado <= -ANULACAO_MIN
    d["flag_estorno"] = (d.pago <= -ESTORNO_MIN) | (d.liquidado <= -ESTORNO_MIN)

    # --- valores redondos
    def redondo(v):
        c = (v * 100).round().astype("int64")
        return (c % (REDONDO_MULTIPLO * 100) == 0) & (v >= REDONDO_MIN)
    d["flag_redondo"] = redondo(d.empenhado) | redondo(d.liquidado) | redondo(d.pago)

    # --- Isolation Forest
    X = pd.DataFrame({
        "emp": slog(d.empenhado), "liq": slog(d.liquidado), "pago": slog(d.pago),
        "rp_pago": slog(d.rp_pago),
        "razao_pago_liq": np.clip(np.log10((d.pago.abs() + 1) / (d.liquidado.abs() + 1)), -3, 3),
        "razao_liq_emp": np.clip(np.log10((d.liquidado.abs() + 1) / (d.empenhado.abs() + 1)), -3, 3),
        "z_pago_el": d.z_pago_elemento.fillna(0).clip(-10, 10),
        "z_emp_el": d.z_empenhado_elemento.fillna(0).clip(-10, 10),
    })
    iso = IsolationForest(n_estimators=200, contamination=CONTAMINACAO_IF, random_state=42)
    d["flag_ml"] = iso.fit_predict(X) == -1
    d["ml_score"] = pd.Series(-iso.decision_function(X), index=d.index).rank(pct=True)

    # --- score final
    d["score_risco"] = sum(d[c].astype(int) * p for c, p in PESOS.items())
    d["nivel_risco"] = pd.cut(d.score_risco, [-1, 14, 29, 49, 100],
                              labels=["Baixo", "Médio", "Alto", "Crítico"])
    return d


# =====================================================================
# GRÁFICOS E EXPORTAÇÃO
# =====================================================================
def grafico_benford(tab, titulo, arquivo):
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.bar(tab.digito, tab.observado, color="#4C78A8", label="Observado")
    ax.plot(tab.digito, tab.esperado, color="#E45756", marker="o", label="Esperado (Benford)")
    ax.set_title(titulo)
    ax.set_xticks(tab.digito)
    ax.legend()
    fig.tight_layout()
    fig.savefig(SAIDA / arquivo, dpi=150)
    plt.close(fig)


def graficos(d, benford_tabs):
    for var, (t1, t2) in benford_tabs.items():
        grafico_benford(t1, f"Benford — 1º dígito — {var}", f"benford_d1_{var}.png")
        grafico_benford(t2, f"Benford — 2º dígito — {var}", f"benford_d2_{var}.png")

    fig, ax = plt.subplots(figsize=(6, 4))
    d.nivel_risco.value_counts().reindex(["Baixo", "Médio", "Alto", "Crítico"]).plot(
        kind="bar", ax=ax, color=["#54A24B", "#F2CF5B", "#F58518", "#E45756"])
    ax.set_title("Linhas por nível de risco")
    ax.set_xlabel("")
    plt.xticks(rotation=0)
    fig.tight_layout()
    fig.savefig(SAIDA / "niveis_risco.png", dpi=150)
    plt.close(fig)

    risco = (d[d.nivel_risco.isin(["Alto", "Crítico"])].groupby("orgao_superior")
             .pago.sum().sort_values().tail(10) / 1e9)
    fig, ax = plt.subplots(figsize=(8, 4.5))
    risco.plot(kind="barh", ax=ax, color="#E45756")
    ax.set_title("Valor pago em linhas de risco Alto/Crítico (R$ bi) — top 10 órgãos")
    ax.set_ylabel("")
    fig.tight_layout()
    fig.savefig(SAIDA / "risco_por_orgao.png", dpi=150)
    plt.close(fig)


def exportar(d, benford_rows):
    kw = dict(index=False, encoding="utf-8-sig",
              sep=";" if EXPORT_PT_BR else ",", decimal="," if EXPORT_PT_BR else ".")
    flags = list(PESOS)
    out = d.copy()
    for c in flags:
        out[c] = out[c].astype(int)
    cols = (["id_linha", "mes", "orgao_superior", "orgao_subordinado", "cod_ug",
             "unidade_gestora", "uf", "municipio", "funcao", "subfuncao", "programa",
             "acao", "grupo_despesa", "elemento", "modalidade", "autor_emenda",
             "empenhado", "liquidado", "pago", "rp_pago", "z_pago_elemento"]
            + flags + ["ml_score", "score_risco", "nivel_risco"])
    out[cols].to_csv(SAIDA / "linhas_risco.csv", **kw)

    em_risco = d.nivel_risco.isin(["Alto", "Crítico"])
    for chave, nome in [("orgao_superior", "resumo_orgao.csv"), ("elemento", "resumo_elemento.csv")]:
        r = d.assign(pago_em_risco=d.pago.where(em_risco, 0.0), linhas_risco=em_risco.astype(int)
                     ).groupby(chave).agg(
            linhas=("id_linha", "size"), pago_total=("pago", "sum"),
            pago_em_risco=("pago_em_risco", "sum"), linhas_risco=("linhas_risco", "sum"),
            score_medio=("score_risco", "mean"), score_max=("score_risco", "max")
        ).reset_index()
        r["pct_pago_em_risco"] = np.where(r.pago_total > 0, r.pago_em_risco / r.pago_total, 0)
        r.sort_values("pago_em_risco", ascending=False).to_csv(SAIDA / nome, **kw)

    pd.concat(benford_rows).to_csv(SAIDA / "benford.csv", **kw)
    print(f"\nArquivos salvos em {SAIDA.resolve()}")


# =====================================================================
# MAIN
# =====================================================================
def main():
    SAIDA.mkdir(exist_ok=True)
    d = carregar()
    perfil(d)

    print("\n" + "=" * 70 + "\nBENFORD (valores > 0)\n" + "=" * 70)
    benford_tabs, benford_rows = {}, []
    for var in ["empenhado", "liquidado", "pago"]:
        v = d.loc[d[var] >= 1, var]
        t1, mad1, ver1 = benford(primeiros_digitos(v, 1), ESP_D1, LIM_D1, f"{var} 1º dígito")
        t2, mad2, ver2 = benford(primeiros_digitos(v, 2) % 10, ESP_D2, LIM_D2, f"{var} 2º dígito")
        benford_tabs[var] = (t1, t2)
        for nome, t, mad, ver in [("1º dígito", t1, mad1, ver1), ("2º dígito", t2, mad2, ver2)]:
            benford_rows.append(t.assign(variavel=var, teste=nome, mad=mad, veredito=ver))

    d = aplicar_testes(d)

    print("\n" + "=" * 70 + "\nRESULTADO DOS TESTES\n" + "=" * 70)
    for c in PESOS:
        print(f"  {c:<24} {int(d[c].sum()):>8,}  ({d[c].mean():.2%})")
    print("\nLinhas por nível de risco:")
    print(d.nivel_risco.value_counts().reindex(["Baixo", "Médio", "Alto", "Crítico"]).to_string())
    em_risco = d.nivel_risco.isin(["Alto", "Crítico"])
    print(f"\nValor pago em linhas Alto/Crítico: R$ {d.pago[em_risco].sum() / 1e9:,.2f} bi "
          f"({d.pago[em_risco].sum() / d.pago.sum():.1%} do total)")

    print("\nTop 15 linhas por score (e valor pago):")
    top = d.sort_values(["score_risco", "pago"], ascending=False).head(15)
    print(top[["orgao_superior", "unidade_gestora", "elemento", "pago", "score_risco"]]
          .to_string(index=False, float_format=lambda x: f"{x:,.0f}",
                     formatters={"unidade_gestora": lambda s: s[:34], "elemento": lambda s: s[:30],
                                 "orgao_superior": lambda s: s[:28]}))

    graficos(d, benford_tabs)
    exportar(d, benford_rows)


if __name__ == "__main__":
    main()