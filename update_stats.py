import json
import pandas as pd
import numpy as np
import soccerdata as sd
from datetime import datetime, timezone

LIGAS_CONFIG = {
    "ENG-Premier League": {"nome": "Premier League", "fator": 1.00},
    "ESP-La Liga": {"nome": "La Liga", "fator": 0.96},
    "BRA-Brasileirao Serie A": {"nome": "Brasileirão Série A", "fator": 0.85},
}

TEMPORADA = "2526"
MINUTOS_MINIMOS = 450


def calcular_percentil(serie):
    if serie.nunique() <= 1:
        return pd.Series(50.0, index=serie.index)
    return (serie.rank(pct=True) * 100).round(1)


def extrair_coluna(df, candidatos, padrao=0.0):
    for col in candidatos:
        if col in df.columns:
            return pd.to_numeric(df[col], errors="coerce").fillna(padrao)
    return pd.Series(padrao, index=df.index)


def processar_dados():
    todos_jogadores = []

    for codigo_liga, info in LIGAS_CONFIG.items():
        print(f"Buscando dados de: {info['nome']}...")
        try:
            fbref = sd.FBref(leagues=codigo_liga, seasons=TEMPORADA)
            std = fbref.read_player_season_stats(stat_type="standard")
        except Exception as erro:
            print(f"Aviso: não foi possível carregar {codigo_liga} agora ({erro}). Pulando...")
            continue

        std.columns = [
            "_".join(str(parte) for parte in col if parte).strip()
            if isinstance(col, tuple)
            else str(col)
            for col in std.columns
        ]
        df = std.reset_index()

        minutos = extrair_coluna(df, ["Playing Time_Min", "Min_"], 0)
        df = df[minutos >= MINUTOS_MINIMOS].copy()
        if df.empty:
            continue

        n90 = np.maximum(extrair_coluna(df, ["Playing Time_90s", "90s_"], 1.0), 1.0)

        df["ataque_bruto"] = (
            extrair_coluna(df, ["Performance_Gls", "Gls_"])
            + extrair_coluna(df, ["Expected_xG", "xG_"])
        ) / n90
        df["criacao_bruto"] = (
            extrair_coluna(df, ["Performance_Ast", "Ast_"])
            + extrair_coluna(df, ["Expected_xAG", "xAG_"])
        ) / n90
        df["drible_bruto"] = extrair_coluna(df, ["Progression_PrgC", "PrgC_"]) / n90
        df["construcao_bruto"] = extrair_coluna(df, ["Progression_PrgP", "PrgP_"]) / n90
        df["cruzamento_bruto"] = df["criacao_bruto"] * 0.8
        df["defesa_bruto"] = 0.0
        df["aereo_bruto"] = 50.0

        df["pos_grupo"] = df["pos"].astype(str).str.split(",").str[0].str.strip()

        for _, idx in df.groupby("pos_grupo").groups.items():
            df.loc[idx, "ataqueArea"] = calcular_percentil(df.loc[idx, "ataque_bruto"])
            df.loc[idx, "criacao"] = calcular_percentil(df.loc[idx, "criacao_bruto"])
            df.loc[idx, "drible1x1"] = calcular_percentil(df.loc[idx, "drible_bruto"])
            df.loc[idx, "cruzamento"] = calcular_percentil(df.loc[idx, "cruzamento_bruto"])
            df.loc[idx, "construcao"] = calcular_percentil(df.loc[idx, "construcao_bruto"])
            df.loc[idx, "defesa"] = calcular_percentil(df.loc[idx, "defesa_bruto"])
            df.loc[idx, "dueloAereo"] = calcular_percentil(df.loc[idx, "aereo_bruto"])

        for _, row in df.iterrows():
            nome_jogador = str(row.get("player", "")).strip()
            clube_jogador = str(row.get("team", "")).strip()
            if not nome_jogador:
                continue

            identificador = f"{codigo_liga}_{nome_jogador}_{clube_jogador}".lower()
            identificador = "".join(c if c.isalnum() or c == "_" else "_" for c in identificador)

            todos_jogadores.append({
                "id": identificador,
                "nome": nome_jogador,
                "clube": clube_jogador,
                "liga": info["nome"],
                "fatorLiga": info["fator"],
                "idade": int(row.get("age", 0)) if pd.notna(row.get("age")) else 0,
                "posicao": str(row.get("pos_grupo", "MF")),
                "minutos": int(extrair_coluna(pd.DataFrame([row]), ["Playing Time_Min", "Min_"], 0).iloc[0]),
                "ataqueArea": float(row.get("ataqueArea", 50.0)),
                "criacao": float(row.get("criacao", 50.0)),
                "drible1x1": float(row.get("drible1x1", 50.0)),
                "cruzamento": float(row.get("cruzamento", 50.0)),
                "construcao": float(row.get("construcao", 50.0)),
                "defesa": float(row.get("defesa", 50.0)),
                "dueloAereo": float(row.get("dueloAereo", 50.0)),
            })

    saida = {
        "atualizado_em": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total_jogadores": len(todos_jogadores),
        "jogadores": todos_jogadores,
    }

    with open("jogadores.json", "w", encoding="utf-8") as arquivo:
        json.dump(saida, arquivo, ensure_ascii=False, indent=2)

    print(f"Concluído! {len(todos_jogadores)} jogadores salvos em jogadores.json.")


if __name__ == "__main__":
    processar_dados()
