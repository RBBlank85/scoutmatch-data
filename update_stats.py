import json
import os
import time
import pandas as pd
import requests
from datetime import datetime, timezone

API_KEY = os.environ.get("APIFOOTBALL_KEY", "").strip()
BASE_URL = "https://v3.football.api-sports.io"
ARQUIVO_SAIDA = "jogadores.json"
MINUTOS_MINIMOS = 270

# Margem de segurança alta para rodar até o bloqueio real da API ou limite diário
MAX_REQUISICOES_POR_EXECUCAO = 98

LIGAS_CONFIG = [
    {"id": 71, "nome": "Brasileirão Série A", "fator": 0.85, "temporadas": [2026, 2025, 2024], "max_paginas": 10},
    {"id": 39, "nome": "Premier League", "fator": 1.00, "temporadas": [2025, 2024], "max_paginas": 8},
    {"id": 140, "nome": "La Liga", "fator": 0.95, "temporadas": [2025, 2024], "max_paginas": 8},
    {"id": 78, "nome": "Bundesliga", "fator": 0.93, "temporadas": [2025, 2024], "max_paginas": 8},
    {"id": 135, "nome": "Serie A", "fator": 0.92, "temporadas": [2025, 2024], "max_paginas": 8},
    {"id": 61, "nome": "Ligue 1", "fator": 0.88, "temporadas": [2025, 2024], "max_paginas": 8},
    {"id": 72, "nome": "Brasileirão Série B", "fator": 0.72, "temporadas": [2026, 2025, 2024], "max_paginas": 10},
    {"id": 94, "nome": "Liga Portugal", "fator": 0.84, "temporadas": [2025, 2024], "max_paginas": 6},
    {"id": 88, "nome": "Eredivisie", "fator": 0.82, "temporadas": [2025, 2024], "max_paginas": 6},
]


class LimiteDiarioAtingido(Exception):
    pass


def calcular_percentil(serie):
    if serie.nunique() <= 1:
        return pd.Series(50.0, index=serie.index)
    return (serie.rank(pct=True) * 100).round(1)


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


def mapear_posicao(pos_api):
    pos = (pos_api or "").strip().upper()
    if pos in ("G", "GK"):
        return "GOL"
    if pos in ("D", "DEF"):
        return "ZAG"
    if pos in ("M", "MID"):
        return "MEI"
    if pos in ("F", "FWD", "A", "ATT"):
        return "ATA"
    return pos or "MEI"


def _detectou_bloqueio_cota(status_code, payload_erros, texto_resposta=""):
    if status_code == 429:
        return True
    texto = f"{payload_erros or ''} {texto_resposta or ''}".lower()
    termos_limite = [
        "rate limit",
        "too many requests",
        "request limit",
        "requests limit",
        "daily limit",
        "quota",
        "limit reached",
        "exceeded",
        "plan",
        "suspended",
    ]
    return any(termo in texto for termo in termos_limite)


def formatar_registros(registros, cfg):
    if not registros:
        return []

    df = pd.DataFrame(registros)
    for _, idx in df.groupby("posicao").groups.items():
        df.loc[idx, "ataqueArea"] = calcular_percentil(df.loc[idx, "ataque_bruto"])
        df.loc[idx, "criacao"] = calcular_percentil(df.loc[idx, "criacao_bruto"])
        df.loc[idx, "drible1x1"] = calcular_percentil(df.loc[idx, "drible_bruto"])
        df.loc[idx, "cruzamento"] = calcular_percentil(df.loc[idx, "cruzamento_bruto"])
        df.loc[idx, "construcao"] = calcular_percentil(df.loc[idx, "construcao_bruto"])
        df.loc[idx, "defesa"] = calcular_percentil(df.loc[idx, "defesa_bruto"])
        df.loc[idx, "dueloAereo"] = calcular_percentil(df.loc[idx, "aereo_bruto"])

    jogadores_formatados = []
    for _, row in df.iterrows():
        if not row["nome"]:
            continue
        ident = f"apifb_{cfg['id']}_{row['api_id']}_{row['nome']}_{row['clube']}".lower()
        ident = "".join(c if c.isalnum() or c == "_" else "_" for c in ident)
        jogadores_formatados.append({
            "id": ident,
            "nome": row["nome"],
            "clube": row["clube"],
            "liga": row["liga"],
            "fatorLiga": float(row["fatorLiga"]),
            "idade": int(row["idade"]),
            "posicao": row["posicao"],
            "minutos": int(row["minutos"]),
            "ataqueArea": float(row["ataqueArea"]),
            "criacao": float(row["criacao"]),
            "drible1x1": float(row["drible1x1"]),
            "cruzamento": float(row["cruzamento"]),
            "construcao": float(row["construcao"]),
            "defesa": float(row["defesa"]),
            "dueloAereo": float(row["dueloAereo"]),
        })
    return jogadores_formatados


def buscar_jogadores_liga(cfg, estado_reqs):
    headers = {"x-apisports-key": API_KEY}
    nome_liga = cfg["nome"]
    liga_id = cfg["id"]
    max_paginas = cfg.get("max_paginas", 5)

    for temporada in cfg.get("temporadas", []):
        if estado_reqs["usadas"] >= MAX_REQUISICOES_POR_EXECUCAO:
            raise LimiteDiarioAtingido("Limite configurado por execução atingido.")

        print(f"[INFO] Consultando {nome_liga} (ID {liga_id}) - temporada {temporada}...")
        registros = []
        pagina = 1
        total_paginas = 1
        bloqueio_temporada = False

        while pagina <= total_paginas and pagina <= max_paginas:
            if estado_reqs["usadas"] >= MAX_REQUISICOES_POR_EXECUCAO:
                raise LimiteDiarioAtingido("Limite configurado por execução atingido.")

            try:
                estado_reqs["usadas"] += 1
                resp = requests.get(
                    f"{BASE_URL}/players",
                    headers=headers,
                    params={"league": liga_id, "season": temporada, "page": pagina},
                    timeout=25,
                )
                status = resp.status_code
                texto = resp.text
                if status == 429 or _detectou_bloqueio_cota(status, None, texto):
                    raise LimiteDiarioAtingido(f"Bloqueio/limite detectado no HTTP {status}.")
                resp.raise_for_status()
                payload = resp.json()
            except LimiteDiarioAtingido:
                raise
            except Exception as erro:
                print(f"[ERRO] Falha na requisição ({nome_liga}, {temporada}, pág {pagina}): {erro}")
                break

            erros = payload.get("errors")
            if erros:
                if _detectou_bloqueio_cota(resp.status_code, erros, texto):
                    raise LimiteDiarioAtingido(f"API-Football bloqueou por limite: {erros}")
                print(f"[AVISO] API retornou erro em {nome_liga} ({temporada}): {erros}")
                registros = []
                bloqueio_temporada = True
                break

            paging = payload.get("paging") or {}
            total_paginas = int(paging.get("total") or 1)
            resposta = payload.get("response") or []

            if not resposta:
                break

            for item in resposta:
                jogador = item.get("player") or {}
                stats_lista = item.get("statistics") or []
                if not stats_lista:
                    continue

                st = next(
                    (s for s in stats_lista if (s.get("league") or {}).get("id") == liga_id),
                    stats_lista[0],
                )
                time_info = st.get("team") or {}
                jogos = st.get("games") or {}
                gols = st.get("goals") or {}
                chutes = st.get("shots") or {}
                passes = st.get("passes") or {}
                dribles = st.get("dribbles") or {}
                desarmes = st.get("tackles") or {}
                duelos = st.get("duels") or {}

                minutos = int(jogos.get("minutes") or 0)
                if minutos < MINUTOS_MINIMOS:
                    continue

                n90 = max(minutos / 90.0, 1.0)
                gols_total = float(gols.get("total") or 0)
                assist_total = float(gols.get("assists") or 0)
                chutes_alvo = float(chutes.get("on") or 0)
                passes_chave = float(passes.get("key") or 0)
                passes_total = float(passes.get("total") or 0)
                passes_precisao = float(passes.get("accuracy") or 0)
                dribles_certos = float(dribles.get("success") or 0)
                tkl_total = float(desarmes.get("total") or 0)
                intercept = float(desarmes.get("interceptions") or 0)
                duelos_ganhos = float(duelos.get("won") or 0)

                registros.append({
                    "api_id": jogador.get("id"),
                    "nome": str(jogador.get("name") or "").strip(),
                    "clube": str(time_info.get("name") or "").strip(),
                    "liga": nome_liga,
                    "fatorLiga": cfg["fator"],
                    "idade": int(jogador.get("age") or 0),
                    "posicao": mapear_posicao(jogos.get("position")),
                    "minutos": minutos,
                    "ataque_bruto": (gols_total + 0.35 * chutes_alvo) / n90,
                    "criacao_bruto": (assist_total + 0.4 * passes_chave) / n90,
                    "drible_bruto": dribles_certos / n90,
                    "cruzamento_bruto": passes_chave / n90,
                    "construcao_bruto": (passes_total / n90) * (passes_precisao / 100.0 if passes_precisao else 0.75),
                    "defesa_bruto": (tkl_total + intercept) / n90,
                    "aereo_bruto": duelos_ganhos / n90,
                })

            pagina += 1
            time.sleep(1.2)

        if len(registros) > 0:
            return formatar_registros(registros, cfg)

        if bloqueio_temporada:
            continue

    return []


def salvar_json(mapa_por_id, atualizar_data, data_anterior):
    jogadores_finais = list(mapa_por_id.values())
    if len(jogadores_finais) == 0:
        print("[AVISO] Nenhum jogador disponível para salvar. Mantendo base intacta.")
        return

    timestamp_final = (
        datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if (atualizar_data or not data_anterior)
        else data_anterior
    )

    saida = {
        "atualizado_em": timestamp_final,
        "total_jogadores": len(jogadores_finais),
        "jogadores": jogadores_finais,
    }

    with open(ARQUIVO_SAIDA, "w", encoding="utf-8") as arquivo:
        json.dump(saida, arquivo, ensure_ascii=False, indent=2)

    print(f"[SALVO] {len(jogadores_finais)} jogadores gravados em {ARQUIVO_SAIDA} ({timestamp_final}).")


def processar_dados():
    if not API_KEY:
        print("[AVISO] Secret APIFOOTBALL_KEY não encontrada. Mantendo base anterior.")
        return

    base_anterior, data_anterior = carregar_base_anterior(ARQUIVO_SAIDA)

    mapa_por_id = {}
    for j in base_anterior:
        jid = j.get("id")
        if jid:
            mapa_por_id[jid] = j

    estado_reqs = {"usadas": 0}
    teve_atualizacao = False

    try:
        for cfg in LIGAS_CONFIG:
            nome_liga = cfg["nome"]
            novos = buscar_jogadores_liga(cfg, estado_reqs)
            if len(novos) > 0:
                for item in novos:
                    mapa_por_id[item["id"]] = item
                teve_atualizacao = True
                print(f"[OK] {nome_liga}: +{len(novos)} jogadores (acumulado: {len(mapa_por_id)}).")
            else:
                print(f"[AVISO] {nome_liga}: sem dados novos nesta tentativa.")
            time.sleep(1.5)
    except LimiteDiarioAtingido as motivo:
        print(f"[PARADA SEGURA] {motivo} Salvando tudo que foi coletado até agora...")
    finally:
        salvar_json(mapa_por_id, teve_atualizacao, data_anterior)
        print(f"[RESUMO] Requisições usadas nesta execução: {estado_reqs['usadas']}/{MAX_REQUISICOES_POR_EXECUCAO}.")


if __name__ == "__main__":
    processar_dados()
