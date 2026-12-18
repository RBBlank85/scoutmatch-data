import json
import os
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone

API_KEY = os.environ.get("FOOTBALL_DATA_KEY", "")
BASE_URL = "https://api.football-data.org/v4"
OUTPUT_FILE = "jogadores.json"

COMPETICOES = {
    "BSA": {"nome": "Brasileirão Série A", "fatorLiga": 0.78},
    "PL": {"nome": "Premier League", "fatorLiga": 1.00},
    "PD": {"nome": "La Liga", "fatorLiga": 0.96},
    "SA": {"nome": "Serie A", "fatorLiga": 0.94},
    "BL1": {"nome": "Bundesliga", "fatorLiga": 0.93},
    "FL1": {"nome": "Ligue 1", "fatorLiga": 0.90},
}

ALIASES_CLUBE = {
    "gremio": "Grêmio",
    "gremio fbpa": "Grêmio",
    "atletico mg": "Atlético-MG",
    "atletico mineiro": "Atlético-MG",
    "sao paulo fc": "São Paulo",
}

MAPA_POSICAO = {
    "Goalkeeper": "GOL",
    "Defence": "ZAG",
    "Centre-Back": "ZAG",
    "Left-Back": "ZAG",
    "Right-Back": "ZAG",
    "Midfield": "MEI",
    "Central Midfield": "MEI",
    "Defensive Midfield": "MEI",
    "Attacking Midfield": "MEI",
    "Offence": "ATA",
    "Centre-Forward": "ATA",
    "Left Winger": "ATA",
    "Right Winger": "ATA",
}


def normalizar_texto(texto: str) -> str:
    if not texto:
        return ""
    sem_acento = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(ch for ch in sem_acento if not unicodedata.combining(ch))
    return " ".join(sem_acento.lower().strip().split())


def normalizar_clube(clube: str) -> str:
    chave = normalizar_texto(clube)
    return ALIASES_CLUBE.get(chave, (clube or "Sem Clube").strip())


def chave_jogador(jogador: dict) -> str:
    nome = normalizar_texto(jogador.get("nome", ""))
    clube = normalizar_texto(normalizar_clube(jogador.get("clube", "")))
    return f"{nome}|{clube}"


def get_json(path: str):
    url = f"{BASE_URL}{path}"
    req = urllib.request.Request(url, headers={"X-Auth-Token": API_KEY})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"[ERRO HTTP {e.code}] {path}: {e.reason}")
        return None
    except Exception as e:
        print(f"[ERRO] {path}: {e}")
        return None


def calcular_idade(data_nasc: str) -> int:
    if not data_nasc:
        return 25
    try:
        nasc = datetime.strptime(data_nasc, "%Y-%m-%d")
        hoje = datetime.now()
        return hoje.year - nasc.year - ((hoje.month, hoje.day) < (nasc.month, nasc.day))
    except Exception:
        return 25


def estimar_metricas(posicao: str, gols: int = 0, assistencias: int = 0):
    bonus_ata = min(35, gols * 4)
    bonus_cri = min(30, assistencias * 6)

    if posicao == "GOL":
        return {
            "ataqueArea": 10,
            "criacao": 20,
            "drible1x1": 15,
            "cruzamento": 10,
            "construcao": 55,
            "defesa": 80,
            "dueloAereo": 78,
        }
    if posicao == "ZAG":
        return {
            "ataqueArea": min(100, 35 + bonus_ata),
            "criacao": min(100, 35 + bonus_cri),
            "drible1x1": 40,
            "cruzamento": 30,
            "construcao": 65,
            "defesa": 78,
            "dueloAereo": 80,
        }
    if posicao == "MEI":
        return {
            "ataqueArea": min(100, 50 + bonus_ata),
            "criacao": min(100, 68 + bonus_cri),
            "drible1x1": 65,
            "cruzamento": 60,
            "construcao": 75,
            "defesa": 55,
            "dueloAereo": 45,
        }
    return {
        "ataqueArea": min(100, 65 + bonus_ata),
        "criacao": min(100, 52 + bonus_cri),
        "drible1x1": 70,
        "cruzamento": 50,
        "construcao": 48,
        "defesa": 30,
        "dueloAereo": 58,
    }


def main():
    if not API_KEY:
        raise SystemExit("Defina a variável de ambiente FOOTBALL_DATA_KEY.")

    mapa_por_id = {}
    if os.path.exists(OUTPUT_FILE):
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            try:
                antigo = json.load(f)
                for j in antigo.get("jogadores", []):
                    mapa_por_id[str(j["id"])] = j
            except Exception:
                pass

    for code, info in COMPETICOES.items():
        print(f"Buscando {info['nome']} ({code})...")

        scorers_data = get_json(f"/competitions/{code}/scorers?limit=50")
        gols_map = {}
        if scorers_data and "scorers" in scorers_data:
            for item in scorers_data["scorers"]:
                p = item.get("player", {})
                pid = str(p.get("id", ""))
                if pid:
                    gols_map[pid] = {
                        "gols": item.get("goals") or 0,
                        "assistencias": item.get("assists") or 0,
                        "partidas": item.get("playedMatches") or 0,
                    }
        time.sleep(6.5)

        teams_data = get_json(f"/competitions/{code}/teams")
        if teams_data and "teams" in teams_data:
            for team in teams_data["teams"]:
                clube = normalizar_clube(
                    team.get("shortName") or team.get("name") or "Sem Clube"
                )
                for p in team.get("squad", []):
                    pid = str(p.get("id", ""))
                    if not pid:
                        continue
                    pos_raw = p.get("position") or "Midfield"
                    pos = MAPA_POSICAO.get(pos_raw, "MEI")
                    stats = gols_map.get(
                        pid, {"gols": 0, "assistencias": 0, "partidas": 0}
                    )

                    registro = {
                        "id": f"fd_{pid}",
                        "nome": p.get("name", "Desconhecido"),
                        "clube": clube,
                        "liga": info["nome"],
                        "fatorLiga": info["fatorLiga"],
                        "idade": calcular_idade(p.get("dateOfBirth")),
                        "posicao": pos,
                        "minutos": stats["partidas"] * 75,
                        **estimar_metricas(pos, stats["gols"], stats["assistencias"]),
                    }
                    mapa_por_id[registro["id"]] = registro
        time.sleep(6.5)

    fator_por_liga = {v["nome"]: v["fatorLiga"] for v in COMPETICOES.values()}
    por_chave = {}

    for j in mapa_por_id.values():
        j["clube"] = normalizar_clube(j.get("clube", ""))
        liga = (j.get("liga") or "").strip()
        j["fatorLiga"] = fator_por_liga.get(liga, j.get("fatorLiga", 0.8))

        chave = chave_jogador(j)
        atual = por_chave.get(chave)
        if not atual:
            por_chave[chave] = j
            continue

        j_fd = str(j.get("id", "")).startswith("fd_")
        atual_fd = str(atual.get("id", "")).startswith("fd_")
        if (j_fd and not atual_fd) or (
            j_fd == atual_fd and (j.get("minutos", 0) >= atual.get("minutos", 0))
        ):
            por_chave[chave] = j

    jogadores = sorted(
        por_chave.values(), key=lambda x: (x["liga"], x["clube"], x["nome"])
    )

    saida = {
        "atualizado_em": datetime.now(timezone.utc).isoformat(),
        "fonte": "football-data.org (v4)",
        "total_jogadores": len(jogadores),
        "jogadores": jogadores,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, indent=2)

    print(f"Concluído! Total de jogadores salvos: {len(jogadores)}")


if __name__ == "__main__":
    main()
