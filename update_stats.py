import json
import os
import time
import traceback
import numpy as np
import pandas as pd
import soccerdata as sd
from datetime import datetime, timezone

# Tentamos códigos comuns no soccerdata; se a API mudar ou bloquear, o log mostra na hora
LIGAS_CONFIG = {
    "ENG-Premier League": {"nome": "Premier League", "fator": 1.00, "temporadas": ["2526", "2025-2026", "2026"]},
    "ESP-La Liga": {"nome": "La Liga", "fator": 0.96, "temporadas": ["2526", "2025-2026", "2026"]},
    "BRA-Brasileirao Serie A": {"nome": "Brasileirão Série A", "fator": 0.85, "temporadas": ["2026", "2025"]},
}

MINUTOS_MINIMOS = 450
ARQUIVO_SAIDA = "jogadores.json"


def calcular_percentil(serie):
    if serie.nunique() <= 1:
        return pd.Series(50.0, index=serie.index)
    return (serie.rank(pct=True) * 100).round(1)


def extrair_coluna(df, candidatos, padrao=0.0):
    for col in candidatos:
        if col in df.columns:
            return pd.to_numeric(df[col], errors="coerce").fillna(padrao)
    return pd.Series(padrao, index=df.index)


def carregar_base_anterior(caminho):
    if not os.path.exists(caminho):
        return [], None
    try:
        with open(caminho, "r", encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
            jogadores = dados.get("jogadores", [])
            atualizado_em = dados.get("atualizado_em")
            if isinstance(jogadores, list):
                return jogadores, atualizado_em
    except Exception as erro:
        print(f"[AVISO] Não foi possível ler a base anterior: {erro}")
    return [], None


def normalizar_dataframe(std):
    std.columns = [
        "_".join(str(parte) for parte in col if parte and str(parte) != "nan").strip()
        if isinstance(col, tuple)
        else str(col)
        for col in std.columns
    ]
    df = std.reset_index()

    # Achata nomes de colunas do índice caso venham em tupla ou com espaços
    novas_colunas = {}
    for c in df.columns:
        if isinstance(c, tuple):
            novas_colunas[c] = "_".join(str(p) for p in c if p and str(p) != "nan").strip()
    if novas_colunas:
        df = df.rename(columns=novas_colunas)

    return df


def buscar_liga(codigo_liga, info):
    nome_liga = info["nome"]
    temporadas = info.get("temporadas", ["2526"])

    for temp in temporadas:
        print(f"[INFO] Tentando {nome_liga} ({codigo_liga}) na temporada '{temp}'...")
        try:
            fbref = sd.FBref(leagues=codigo_liga, seasons=temp)
            std = fbref.read_player_season_stats(stat_type="standard")
            if std is None or len(std) == 0:
                print(f"[AVISO] {nome_liga} ({temp}) retornou tabela vazia.")
                continue

            df = normalizar_dataframe(std)
            print(f"[INFO] Colunas encontradas em {nome_liga} ({temp}): {list(df.columns)[:12]}")

            minutos = extrair_coluna(df, ["Playing Time_Min", "Min_"], 0)
            df_filtrado = df[minutos >= MINUTOS_MINIMOS].copy()
            print(
                f"[INFO] {nome_liga} ({temp}): {len(df)} linhas totais | "
                f"{len(df_filtrado)} com >= {MINUTOS_MINIMOS} min."
            )
            if df_filtrado.empty:
                continue

            n90 = np.maximum(extrair_coluna(df_filtrado, ["Playing Time_90s", "90s_"], 1.0), 1.0)

            df_filtrado["ataque_bruto"] = (
                extrair_coluna(df_filtrado, ["Performance_Gls", "Gls_"])
                + extrair_coluna(df_filtrado, ["Expected_xG", "xG_"])
            ) / n90
            df_filtrado["criacao_bruto"] = (
                extrair_coluna(df_filtrado, ["Performance_Ast", "Ast_"])
                + extrair_coluna(df_filtrado, ["Expected_xAG", "xAG_"])
            ) / n90
            df_filtrado["drible_bruto"] = (
                extrair_coluna(df_filtrado, ["Progression_PrgC", "PrgC_"]) / n90
            )
            df_filtrado["construcao_bruto"] = (
                extrair_coluna(df_filtrado, ["Progression_PrgP", "PrgP_"]) / n90
            )
            df_filtrado["cruzamento_bruto"] = df_filtrado["criacao_bruto"] * 0.8
            df_filtrado["defesa_bruto"] = 0.0
            df_filtrado["aereo_bruto"] = 50.0

            coluna_pos = "pos" if "pos" in df_filtrado.columns else None
            if coluna_pos:
                df_filtrado["pos_grupo"] = (
                    df_filtrado[coluna_pos].astype(str).str.split(",").str[0].str.strip()
                )
            else:
                df_filtrado["pos_grupo"] = "MF"

            for _, idx in df_filtrado.groupby("pos_grupo").groups.items():
                df_filtrado.loc[idx, "ataqueArea"] = calcular_percentil(
                    df_filtrado.loc[idx, "ataque_bruto"]
                )
                df_filtrado.loc[idx, "criacao"] = calcular_percentil(
                    df_filtrado.loc[idx, "criacao_bruto"]
                )
                df_filtrado.loc[idx, "drible1x1"] = calcular_percentil(
                    df_filtrado.loc[idx, "drible_bruto"]
                )
                df_filtrado.loc[idx, "cruzamento"] = calcular_percentil(
                    df_filtrado.loc[idx, "cruzamento_bruto"]
                )
                df_filtrado.loc[idx, "construcao"] = calcular_percentil(
                    df_filtrado.loc[idx, "construcao_bruto"]
                )
                df_filtrado.loc[idx, "defesa"] = calcular_percentil(
                    df_filtrado.loc[idx, "defesa_bruto"]
                )
                df_filtrado.loc[idx, "dueloAereo"] = calcular_percentil(
                    df_filtrado.loc[idx, "aereo_bruto"]
                )

            jogadores_liga = []
            for _, row in df_filtrado.iterrows():
                nome_jogador = str(row.get("player", "")).strip()
                clube_jogador = str(row.get("team", "")).strip()
                if not nome_jogador:
                    continue

                identificador = f"{codigo_liga}_{nome_jogador}_{clube_jogador}".lower()
                identificador = "".join(
                    c if c.isalnum() or c == "_" else "_" for c in identificador
                )

                min_val = int(
                    extrair_coluna(pd.DataFrame([row]), ["Playing Time_Min", "Min_"], 0).iloc[0]
                )

                jogadores_liga.append({
                    "id": identificador,
                    "nome": nome_jogador,
                    "clube": clube_jogador,
                    "liga": nome_liga,
                    "fatorLiga": info["fator"],
                    "idade": int(row.get("age", 0)) if pd.notna(row.get("age")) else 0,
                    "posicao": str(row.get("pos_grupo", "MF")),
                    "minutos": min_val,
                    "ataqueArea": float(row.get("ataqueArea", 50.0)),
                    "criacao": float(row.get("criacao", 50.0)),
                    "drible1x1": float(row.get("drible1x1", 50.0)),
                    "cruzamento": float(row.get("cruzamento", 50.0)),
                    "construcao": float(row.get("construcao", 50.0)),
                    "defesa": float(row.get("defesa", 50.0)),
                    "dueloAereo": float(row.get("dueloAereo", 50.0)),
                })

            if jogadores_liga:
                return jogadores_liga

        except Exception as erro:
            print(f"[ERRO] {nome_liga} na temporada '{temp}' falhou: {type(erro).__name__}: {erro}")
            traceback.print_exc(limit=2)
            time.sleep(2)

    return []


def processar_dados():
    base_anterior, data_anterior = carregar_base_anterior(ARQUIVO_SAIDA)
    mapa_por_liga = {}

    for jogador in base_anterior:
        liga_nome = jogador.get("liga")
        if liga_nome:
            mapa_por_liga.setdefault(liga_nome, []).append(jogador)

    ligas_atualizadas = 0

    for codigo_liga, info in LIGAS_CONFIG.items():
        nome_liga = info["nome"]
        novos_da_liga = buscar_liga(codigo_liga, info)
        if len(novos_da_liga) > 0:
            mapa_por_liga[nome_liga] = novos_da_liga
            ligas_atualizadas += 1
            print(f"[OK] {nome_liga} atualizada com {len(novos_da_liga)} jogadores.")
        else:
            print(
                f"[AVISO] {nome_liga} não retornou jogadores novos. "
                f"Preservando dados anteriores dessa liga se existirem."
            )
        time.sleep(3)

    jogadores_finais = []
    for lista_liga in mapa_por_liga.values():
        jogadores_finais.extend(lista_liga)

    if len(jogadores_finais) == 0:
        print(
            "[AVISO] Nenhum jogador disponível (nem novo nem anterior). "
            "Arquivo existente preservado sem sobrescrever com vazio."
        )
        return

    timestamp_final = (
        datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if (ligas_atualizadas > 0 or not data_anterior)
        else data_anterior
    )

    saida = {
        "atualizado_em": timestamp_final,
        "total_jogadores": len(jogadores_finais),
        "jogadores": jogadores_finais,
    }

    with open(ARQUIVO_SAIDA, "w", encoding="utf-8") as arquivo:
        json.dump(saida, arquivo, ensure_ascii=False, indent=2)

    print(
        f"[CONCLUÍDO] {len(jogadores_finais)} jogadores salvos em {ARQUIVO_SAIDA} "
        f"(ligas atualizadas agora: {ligas_atualizadas})."
    )


if __name__ == "__main__":
    processar_dados()
