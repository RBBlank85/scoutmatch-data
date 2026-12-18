import csv
import io
import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone

OUTPUT_FILE = "jogadores.json"
MAX_JOGADORES = 100000

FCRADAR_API_KEY = os.environ.get("FCRADAR_API_KEY", "").strip()
FCRADAR_BASE_URL = os.environ.get("FCRADAR_BASE_URL", "https://api.fcradar.com/v1").rstrip("/")
SNAPSHOT_CSV_URL = os.environ.get("SNAPSHOT_CSV_URL", "").strip()
LOCAL_CSV = "eafc_players.csv"

FATOR_LIGA = {
    "English Premier League": 1.00,
    "Premier League": 1.00,
    "Spain Primera Division": 0.96,
    "La Liga": 0.96,
    "Italian Serie A": 0.94,
    "Serie A": 0.94,
    "German 1. Bundesliga": 0.93,
    "Bundesliga": 0.93,
    "French Ligue 1": 0.90,
    "Ligue 1": 0.90,
    "Campeonato Brasileiro Série A": 0.78,
    "Brasileirão Série A": 0.78,
    "Liga Portugal": 0.85,
    "Liga Portugal Betclic": 0.85,
    "Holland Eredivisie": 0.83,
}


def ler_num(row: dict, *chaves, padrao=50) -> int:
    for k in chaves:
        val = row.get(k)
        if val is not None and str(val).strip() != "":
            try:
                return max(0, min(100, int(round(float(str(val).strip().replace(",", "."))))))
            except ValueError:
                pass
    return padrao


def ler_txt(row: dict, *chaves, padrao="") -> str:
    for k in chaves:
        val = row.get(k)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
    return padrao


def resolver_nome(row: dict, idx: int) -> str:
    common = ler_txt(row, "common_name", "short_name", "name", "long_name", "player_name", "full_name")
    if common:
        return common

    first = ler_txt(row, "first_name")
    last = ler_txt(row, "last_name")
    montado = f"{first} {last}".strip()
    if montado:
        return montado

    pid = ler_txt(row, "player_id", "sofifa_id", "id", padrao=str(idx))
    return f"Jogador {pid}"


def calcular_idade(row: dict) -> int:
    idade_direta = ler_num(row, "age", padrao=-1)
    if idade_direta > 0:
        return idade_direta

    nasc_str = ler_txt(row, "birth_date", "dob", "date_of_birth")
    if not nasc_str:
        return 25
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            nasc = datetime.strptime(nasc_str[:10], fmt)
            hoje = datetime.now()
            return hoje.year - nasc.year - ((hoje.month, hoje.day) < (nasc.month, nasc.day))
        except ValueError:
            pass
    return 25


def mapear_posicao(pos_raw: str) -> str:
    p = (pos_raw or "").split(",")[0].strip().upper()
    if p in {"GK", "GOL"}:
        return "GOL"
    if p in {"CB", "LB", "RB", "LWB", "RWB", "ZAG"}:
        return "ZAG"
    if p in {"CDM", "CM", "CAM", "LM", "RM", "MEI"}:
        return "MEI"
    return "ATA"


def carregar_json_existente() -> dict:
    if not os.path.exists(OUTPUT_FILE):
        return {"jogadores": [], "ultima_sync_delta": None}
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"jogadores": [], "ultima_sync_delta": None}


def normalizar_chaves_row(row: dict) -> dict:
    return {
        (k.strip().lower() if isinstance(k, str) else k): v
        for k, v in row.items()
        if k is not None
    }


def converter_csv_para_jogadores(conteudo_csv: str) -> list:
    linhas = conteudo_csv.splitlines()
    primeira = linhas[0] if linhas else ""
    delim = ";" if primeira.count(";") > primeira.count(",") else ","
    reader = csv.DictReader(io.StringIO(conteudo_csv), delimiter=delim)

    if reader.fieldnames:
        cols = [c.strip().lower() for c in reader.fieldnames if c]
        print(f"[CSV] Total de colunas: {len(cols)} | Primeiras: {cols[:12]}")

    jogadores = []
    montados_por_nome = 0
    fallback_id = 0
    total_linhas = 0

    for idx, raw_row in enumerate(reader, start=1):
        total_linhas += 1
        row = normalizar_chaves_row(raw_row)

        common = ler_txt(row, "common_name", "short_name", "name", "long_name", "player_name", "full_name")
        first = ler_txt(row, "first_name")
        last = ler_txt(row, "last_name")
        if common:
            nome = common
        elif f"{first} {last}".strip():
            nome = f"{first} {last}".strip()
            montados_por_nome += 1
        else:
            pid = ler_txt(row, "player_id", "sofifa_id", "id", padrao=str(idx))
            nome = f"Jogador {pid}"
            fallback_id += 1

        clube = ler_txt(row, "club", "club_name", "team", "team_name", padrao="Sem Clube")
        liga = ler_txt(row, "league", "league_name", padrao="Outras Ligas")
        pos = mapear_posicao(
            ler_txt(row, "position", "player_positions", "positions", "pos", padrao="CM")
        )
        idade = calcular_idade(row)
        overall = ler_num(row, "overall_rating", "overall", "ovr", "rating", padrao=65)
        pid = ler_txt(row, "player_id", "sofifa_id", "id", padrao=str(idx))

        shooting = ler_num(row, "shooting", "sho", "attacking_finishing", "finishing", padrao=overall)
        positioning = ler_num(row, "mentality_positioning", "positioning", padrao=shooting)
        passing = ler_num(row, "passing", "pas", "attacking_short_passing", "short_passing", padrao=overall)
        vision = ler_num(row, "mentality_vision", "vision", padrao=passing)
        dribbling = ler_num(row, "dribbling", "dri", "skill_dribbling", padrao=overall)
        crossing = ler_num(row, "attacking_crossing", "crossing", padrao=passing)
        defending = ler_num(row, "defending", "def", "defending_standing_tackle", "interceptions", padrao=50)
        physicality = ler_num(row, "physicality", "physic", "phy", "power_jumping", padrao=55)
        heading = ler_num(row, "attacking_heading_accuracy", "heading_accuracy", padrao=physicality)

        jogadores.append({
            "id": f"ea_{pid}",
            "nome": nome,
            "clube": clube,
            "liga": liga,
            "fatorLiga": FATOR_LIGA.get(liga, 0.72),
            "idade": idade,
            "posicao": pos,
            "minutos": 1800,
            "ataqueArea": int(round((shooting + positioning) / 2)),
            "criacao": int(round((vision + passing) / 2)),
            "drible1x1": dribbling,
            "cruzamento": crossing,
            "construcao": passing,
            "defesa": defending,
            "dueloAereo": int(round((heading + physicality) / 2)),
            "_overall": overall,
        })

    print(
        f"[CSV] Linhas lidas: {total_linhas} | Montados first+last: {montados_por_nome} "
        f"| Fallback ID: {fallback_id} | Válidos: {len(jogadores)}"
    )

    jogadores.sort(key=lambda x: x["_overall"], reverse=True)
    jogadores = jogadores[:MAX_JOGADORES]
    for j in jogadores:
        j.pop("_overall", None)
    return jogadores


def aplicar_delta_fcradar(base_atual: dict) -> dict:
    mapa = {str(j["id"]): j for j in base_atual.get("jogadores", [])}
    since = base_atual.get("ultima_sync_delta")
    query = f"?since={since}" if since else ""
    url = f"{FCRADAR_BASE_URL}/changes{query}"

    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {FCRADAR_API_KEY}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"[FCRadar HTTP {e.code}] Mantendo base atual.")
        return base_atual

    alteracoes = payload.get("changes") or payload.get("players") or []
    for item in alteracoes:
        pid = f"ea_{item.get('id')}"
        if not pid or pid == "ea_None":
            continue
        atual = mapa.get(pid, {})
        liga = item.get("league") or atual.get("liga", "Outras Ligas")
        mapa[pid] = {
            **atual,
            "id": pid,
            "nome": item.get("name") or atual.get("nome", "Desconhecido"),
            "clube": item.get("club") or atual.get("clube", "Sem Clube"),
            "liga": liga,
            "fatorLiga": FATOR_LIGA.get(liga, atual.get("fatorLiga", 0.72)),
            "idade": item.get("age") or atual.get("idade", 25),
            "posicao": mapear_posicao(item.get("position") or atual.get("posicao", "MEI")),
            "minutos": atual.get("minutos", 1800),
            "ataqueArea": item.get("ataqueArea", atual.get("ataqueArea", 60)),
            "criacao": item.get("criacao", atual.get("criacao", 60)),
            "drible1x1": item.get("drible1x1", atual.get("drible1x1", 60)),
            "cruzamento": item.get("cruzamento", atual.get("cruzamento", 60)),
            "construcao": item.get("construcao", atual.get("construcao", 60)),
            "defesa": item.get("defesa", atual.get("defesa", 60)),
            "dueloAereo": item.get("dueloAereo", atual.get("dueloAereo", 60)),
        }

    jogadores = sorted(mapa.values(), key=lambda x: (x["liga"], x["clube"], x["nome"]))
    return {
        "atualizado_em": datetime.now(timezone.utc).isoformat(),
        "fonte": "EA FC Snapshot + FCRadar Delta",
        "ultima_sync_delta": payload.get("next_since") or datetime.now(timezone.utc).isoformat(),
        "total_jogadores": len(jogadores),
        "jogadores": jogadores,
    }


def main():
    base_atual = carregar_json_existente()

    if FCRADAR_API_KEY and base_atual.get("jogadores"):
        print("Sincronizando delta via FCRadar /changes...")
        saida = aplicar_delta_fcradar(base_atual)
    elif SNAPSHOT_CSV_URL:
        print(f"Baixando CSV de {SNAPSHOT_CSV_URL}...")
        req = urllib.request.Request(SNAPSHOT_CSV_URL, headers={"User-Agent": "scoutmatch-sync/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw_bytes = resp.read()
        print(f"[HTTP] Bytes baixados: {len(raw_bytes)}")
        csv_texto = raw_bytes.decode("utf-8-sig", errors="replace")
        jogadores = sorted(
            converter_csv_para_jogadores(csv_texto),
            key=lambda x: (x["liga"], x["clube"], x["nome"]),
        )
        saida = {
            "atualizado_em": datetime.now(timezone.utc).isoformat(),
            "fonte": "EA FC Snapshot (CSV)",
            "ultima_sync_delta": None,
            "total_jogadores": len(jogadores),
            "jogadores": jogadores,
        }
    elif os.path.exists(LOCAL_CSV):
        print(f"Convertendo {LOCAL_CSV}...")
        with open(LOCAL_CSV, "r", encoding="utf-8-sig") as f:
            csv_texto = f.read()
        jogadores = sorted(
            converter_csv_para_jogadores(csv_texto),
            key=lambda x: (x["liga"], x["clube"], x["nome"]),
        )
        saida = {
            "atualizado_em": datetime.now(timezone.utc).isoformat(),
            "fonte": "EA FC Snapshot (local)",
            "ultima_sync_delta": None,
            "total_jogadores": len(jogadores),
            "jogadores": jogadores,
        }
    else:
        raise SystemExit("Nenhuma fonte encontrada.")

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, separators=(",", ":"))

    print(f"Salvo {OUTPUT_FILE} com {saida['total_jogadores']} jogadores.")


if __name__ == "__main__":
    main()
