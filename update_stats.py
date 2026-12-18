import csv
import hashlib
import io
import json
import os
import re
import unicodedata
import urllib.request
from datetime import datetime, timezone

OUTPUT_FILE = "jogadores.json"
MANIFEST_FILE = "manifest_base.json"
LOCAL_FM_CSV = "fm_players.csv"
LOCAL_EXTRAS_JSON = "extras_br.json"
LOCAL_ALIASES_JSON = "aliases.json"

SNAPSHOT_CSV_URL = os.environ.get("SNAPSHOT_CSV_URL", "").strip()
EXTRA_SOURCES_JSON = os.environ.get("EXTRA_SOURCES_JSON", "[]").strip()
API_FOOTBALL_KEY = os.environ.get("API_FOOTBALL_KEY", "").strip()
API_FOOTBALL_URL = os.environ.get("API_FOOTBALL_URL", "").strip()
FOOTBALL_DATA_TOKEN = os.environ.get("FOOTBALL_DATA_TOKEN", "").strip()
FOOTBALL_DATA_URL = os.environ.get("FOOTBALL_DATA_URL", "").strip()

MAX_JOGADORES = int(os.environ.get("MAX_JOGADORES", "80000"))

FATOR_LIGA = {
    "premier league": 1.00,
    "english premier league": 1.00,
    "english premier division": 1.00,
    "la liga": 0.96,
    "spain primera division": 0.96,
    "serie a": 0.94,
    "italian serie a": 0.94,
    "bundesliga": 0.93,
    "german 1 bundesliga": 0.93,
    "ligue 1": 0.90,
    "french ligue 1": 0.90,
    "liga portugal": 0.85,
    "eredivisie": 0.83,
    "brasileirao serie a": 0.78,
    "campeonato brasileiro serie a": 0.78,
    "brazilian serie a": 0.78,
}

COLUNAS_META = {
    "uid", "id", "player_id", "infoid", "sofifa_id", "api_id",
    "name", "player", "short_name", "common_name", "first_name", "last_name", "full_name",
    "club", "club_name", "team", "team_name", "squad",
    "division", "league", "league_name", "comp", "nationality", "country", "gender",
    "age", "dob", "birth_date", "date_of_birth",
    "position", "pos", "player_positions", "best_pos", "preferred_foot",
    "wage", "salary", "value", "market_value_in_eur",
}


def normalizar_texto(txt: str) -> str:
    txt = unicodedata.normalize("NFKD", txt or "")
    txt = "".join(c for c in txt if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", txt.lower()).strip()


def normalizar_chave(chave: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (chave or "").strip().lower()).strip("_")


def ler_txt(row: dict, *chaves, padrao="") -> str:
    for k in chaves:
        v = row.get(k)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return padrao


def tentar_numero(valor) -> tuple[bool, float, float]:
    if valor is None:
        return (False, 0.0, 0.0)
    txt = str(valor).strip().replace(",", ".")
    if not txt or txt in {"-", "N/A", "na", "null", "none"}:
        return (False, 0.0, 0.0)
    if "-" in txt and not txt.startswith("-"):
        partes = txt.split("-")
        if len(partes) == 2:
            try:
                orig = (float(partes[0]) + float(partes[1])) / 2.0
                norm = max(0.0, min(100.0, orig * 5.0 if orig <= 20.0 else orig))
                return (True, round(norm, 2), round(orig, 2))
            except ValueError:
                return (False, 0.0, 0.0)
    try:
        orig = float(txt)
    except ValueError:
        return (False, 0.0, 0.0)
    if orig >= 1900.0 or (100.0 < orig < 1900.0):
        return (False, 0.0, 0.0)
    if 0.0 <= orig <= 1.0:
        norm = orig * 100.0
    elif orig <= 20.0:
        norm = orig * 5.0
    else:
        norm = orig
    return (True, round(max(0.0, min(100.0, norm)), 2), round(orig, 2))


def mapear_posicao(pos_raw: str) -> str:
    p = (pos_raw or "").split(",")[0].strip().upper()
    if p in {"GK", "GOL", "G", "GOLEIRO"}:
        return "GOL"
    if any(t in p for t in ("DC", "CB", "DL", "DR", "WB", "D C", "D L", "D R", "ZAG")):
        return "ZAG"
    if any(t in p for t in ("DM", "MC", "CM", "AM", "CAM", "CDM", "MEI", "VOL")):
        return "MEI"
    return "ATA"


def fetch_bytes(url: str, headers: dict | None = None) -> bytes:
    hdrs = {"User-Agent": "scoutmatch-mega-etl/1.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def carregar_aliases() -> dict:
    if not os.path.exists(LOCAL_ALIASES_JSON):
        return {}
    try:
        with open(LOCAL_ALIASES_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {normalizar_texto(k): normalizar_texto(v) for k, v in data.items()}
    except Exception as e:
        print(f"[WARN] aliases.json inválido: {e}")
        return {}


def chave_canonica(nome: str, clube: str, idade: int, aliases: dict) -> str:
    n = normalizar_texto(nome)
    n = aliases.get(n, n)
    c = normalizar_texto(clube)
    base = f"{n}|{idade // 2 if idade else 0}"
    if c and c not in {"sem clube", "free agent", "outras ligas"}:
        return hashlib.sha1(f"{base}|{c}".encode("utf-8")).hexdigest()[:16]
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def parse_csv_registros(conteudo: str, prefixo_fonte: str, rotulo_fonte: str) -> list[dict]:
    linhas = conteudo.splitlines()
    primeira = linhas[0] if linhas else ""
    if "\t" in primeira and primeira.count("\t") >= max(primeira.count(";"), primeira.count(",")):
        delim = "\t"
    elif primeira.count(";") >= primeira.count(","):
        delim = ";"
    else:
        delim = ","

    reader = csv.DictReader(io.StringIO(conteudo), delimiter=delim)
    out = []
    for idx, raw in enumerate(reader, start=1):
        row = {normalizar_chave(k): v for k, v in raw.items() if k and normalizar_chave(k)}
        nome = ler_txt(row, "common_name", "short_name", "name", "player", "full_name")
        if not nome:
            nome = f"{ler_txt(row, 'first_name')} {ler_txt(row, 'last_name')}".strip()
        if not nome:
            continue

        clube = ler_txt(row, "club", "club_name", "team", "team_name", padrao="Sem Clube")
        liga = ler_txt(row, "league", "division", "league_name", "comp", padrao="Outras Ligas")
        pos_raw = ler_txt(row, "position", "pos", "player_positions", "best_pos", padrao="MC")
        uid = ler_txt(row, "uid", "player_id", "sofifa_id", "id", padrao=str(idx))

        try:
            idade = int(float(ler_txt(row, "age", padrao="25").replace(",", ".")))
        except ValueError:
            idade = 25

        atributos = {}
        atributos_raw = {}
        for chave, valor in row.items():
            if chave in COLUNAS_META:
                continue
            ok, norm, orig = tentar_numero(valor)
            if ok:
                chave_ns = chave if chave.startswith(f"{prefixo_fonte}_") else f"{prefixo_fonte}_{chave}"
                atributos[chave_ns] = norm
                atributos_raw[chave_ns] = orig

        out.append({
            "id": f"{prefixo_fonte}_{uid}",
            "nome": nome,
            "clube": clube,
            "liga": liga,
            "idade": idade,
            "posicao": mapear_posicao(pos_raw),
            "posicaoDetalhada": pos_raw,
            "fonte": rotulo_fonte,
            "atributos": atributos,
            "atributosRaw": atributos_raw,
        })
    return out


def parse_api_football_json(payload: dict) -> list[dict]:
    registros = []
    for item in payload.get("response", []):
        p = item.get("player") or {}
        stats_list = item.get("statistics") or []
        st = stats_list[0] if stats_list else {}
        nome = p.get("name") or ""
        if not nome:
            continue
        clube = (st.get("team") or {}).get("name") or "Sem Clube"
        liga = (st.get("league") or {}).get("name") or "Outras Ligas"
        pos_raw = (st.get("games") or {}).get("position") or "MC"
        idade = int(p.get("age") or 25)
        uid = str(p.get("id") or len(registros) + 1)

        games = st.get("games") or {}
        mins = max(1.0, float(games.get("minutes") or 0))
        goals = float((st.get("goals") or {}).get("total") or 0)
        assists = float((st.get("goals") or {}).get("assists") or 0)
        passes_tot = float((st.get("passes") or {}).get("total") or 0)
        passes_acc = float((st.get("passes") or {}).get("accuracy") or 0)
        rating = float(games.get("rating") or 0)

        atributos = {}
        atributos_raw = {}
        for k, (norm, orig) in {
            "api_rating": (rating * 10.0, rating),
            "api_goals_p90": (min(100.0, (goals / mins) * 90.0 * 120.0), round((goals / mins) * 90.0, 2)),
            "api_assists_p90": (min(100.0, (assists / mins) * 90.0 * 150.0), round((assists / mins) * 90.0, 2)),
            "api_passes_tot": (min(100.0, passes_tot / 25.0), passes_tot),
            "api_pass_acc": (min(100.0, passes_acc), passes_acc),
        }.items():
            if orig > 0:
                atributos[k] = round(norm, 2)
                atributos_raw[k] = orig

        registros.append({
            "id": f"api_{uid}",
            "nome": nome,
            "clube": clube,
            "liga": liga,
            "idade": idade,
            "posicao": mapear_posicao(pos_raw),
            "posicaoDetalhada": pos_raw,
            "fonte": "API-Football",
            "atributos": atributos,
            "atributosRaw": atributos_raw,
        })
    return registros


def parse_football_data_json(payload: dict) -> list[dict]:
    registros = []
    comp = (payload.get("competition") or {}).get("name") or "Outras Ligas"
    for idx, p in enumerate(payload.get("squad") or payload.get("players") or [], start=1):
        nome = p.get("name") or ""
        if not nome:
            continue
        clube = payload.get("name") or p.get("club") or "Sem Clube"
        pos_raw = p.get("position") or "MC"
        dob = str(p.get("dateOfBirth") or "")
        idade = 2026 - int(dob[:4]) if len(dob) >= 4 and dob[:4].isdigit() else 25
        uid = str(p.get("id") or idx)
        registros.append({
            "id": f"fd_{uid}",
            "nome": nome,
            "clube": clube,
            "liga": comp,
            "idade": idade,
            "posicao": mapear_posicao(pos_raw),
            "posicaoDetalhada": pos_raw,
            "fonte": "football-data.org",
            "atributos": {},
            "atributosRaw": {},
        })
    return registros


def mesclar_registro(base: dict, novo: dict) -> dict:
    if base["clube"] in {"Sem Clube", "Outras Ligas"} and novo["clube"] not in {"Sem Clube", "Outras Ligas"}:
        base["clube"] = novo["clube"]
    if base["liga"] in {"Outras Ligas"} and novo["liga"] not in {"Outras Ligas"}:
        base["liga"] = novo["liga"]

    fontes = set(base.get("_fontes", []))
    fontes.add(novo["fonte"])
    base["_fontes"] = sorted(fontes)

    for k, v in novo["atributos"].items():
        if k not in base["atributos"]:
            base["atributos"][k] = v
            base["atributosRaw"][k] = novo["atributosRaw"].get(k, v)
            base["_fontesPorChave"][k] = novo["fonte"]
    return base


def main():
    aliases = carregar_aliases()
    fontes_status = []
    todos_registros = []

    if os.path.exists(LOCAL_FM_CSV):
        try:
            with open(LOCAL_FM_CSV, "r", encoding="utf-8-sig", errors="replace") as f:
                regs = parse_csv_registros(f.read(), "fm", "FM Local CSV")
            todos_registros.extend(regs)
            fontes_status.append({"fonte": "FM Local CSV", "registros": len(regs), "status": "ok"})
        except Exception as e:
            fontes_status.append({"fonte": "FM Local CSV", "registros": 0, "status": f"erro: {e}"})

    if SNAPSHOT_CSV_URL:
        try:
            txt = fetch_bytes(SNAPSHOT_CSV_URL).decode("utf-8-sig", errors="replace")
            if txt.lstrip().startswith("<!DOCTYPE html") or "<html" in txt[:300].lower():
                raise RuntimeError("retornou HTML")
            regs = parse_csv_registros(txt, "ea", "EA FC Snapshot")
            todos_registros.extend(regs)
            fontes_status.append({"fonte": "EA FC Snapshot", "registros": len(regs), "status": "ok"})
        except Exception as e:
            fontes_status.append({"fonte": "EA FC Snapshot", "registros": 0, "status": f"erro: {e}"})

    try:
        extras_cfg = json.loads(EXTRA_SOURCES_JSON) if EXTRA_SOURCES_JSON else []
    except Exception:
        extras_cfg = []
    for cfg in extras_cfg:
        url = (cfg.get("url") or "").strip()
        if not url:
            continue
        nome_f = cfg.get("nome") or "Extra CSV"
        pref = normalizar_chave(cfg.get("prefixo") or "ext")
        try:
            txt = fetch_bytes(url).decode("utf-8-sig", errors="replace")
            regs = parse_csv_registros(txt, pref, nome_f)
            todos_registros.extend(regs)
            fontes_status.append({"fonte": nome_f, "registros": len(regs), "status": "ok"})
        except Exception as e:
            fontes_status.append({"fonte": nome_f, "registros": 0, "status": f"erro: {e}"})

    if API_FOOTBALL_KEY and API_FOOTBALL_URL:
        try:
            raw = fetch_bytes(API_FOOTBALL_URL, {"x-apisports-key": API_FOOTBALL_KEY})
            regs = parse_api_football_json(json.loads(raw.decode("utf-8", errors="replace")))
            todos_registros.extend(regs)
            fontes_status.append({"fonte": "API-Football", "registros": len(regs), "status": "ok"})
        except Exception as e:
            fontes_status.append({"fonte": "API-Football", "registros": 0, "status": f"erro: {e}"})

    if FOOTBALL_DATA_TOKEN and FOOTBALL_DATA_URL:
        try:
            raw = fetch_bytes(FOOTBALL_DATA_URL, {"X-Auth-Token": FOOTBALL_DATA_TOKEN})
            regs = parse_football_data_json(json.loads(raw.decode("utf-8", errors="replace")))
            todos_registros.extend(regs)
            fontes_status.append({"fonte": "football-data.org", "registros": len(regs), "status": "ok"})
        except Exception as e:
            fontes_status.append({"fonte": "football-data.org", "registros": 0, "status": f"erro: {e}"})

    if os.path.exists(LOCAL_EXTRAS_JSON):
        try:
            with open(LOCAL_EXTRAS_JSON, "r", encoding="utf-8") as f:
                extras_br = json.load(f)
            regs = []
            for idx, item in enumerate(extras_br, start=1):
                attrs, attrs_raw = {}, {}
                for k, v in (item.get("atributos") or {}).items():
                    ok, norm, orig = tentar_numero(v)
                    if ok:
                        chave = normalizar_chave(k)
                        attrs[chave] = norm
                        attrs_raw[chave] = orig
                regs.append({
                    "id": item.get("id") or f"br_{idx}",
                    "nome": item["nome"],
                    "clube": item.get("clube") or "Sem Clube",
                    "liga": item.get("liga") or "Brasileirão Série A",
                    "idade": int(item.get("idade") or 25),
                    "posicao": mapear_posicao(item.get("posicao") or "MEI"),
                    "posicaoDetalhada": item.get("posicaoDetalhada") or item.get("posicao") or "MEI",
                    "fonte": "Extras BR",
                    "atributos": attrs,
                    "atributosRaw": attrs_raw,
                })
            todos_registros.extend(regs)
            fontes_status.append({"fonte": "Extras BR", "registros": len(regs), "status": "ok"})
        except Exception as e:
            fontes_status.append({"fonte": "Extras BR", "registros": 0, "status": f"erro: {e}"})

    if not todos_registros:
        raise SystemExit("Nenhuma fonte carregou registros.")

    banco = {}
    for r in todos_registros:
        chave = chave_canonica(r["nome"], r["clube"], r["idade"], aliases)
        if chave not in banco:
            liga_norm = normalizar_texto(r["liga"])
            banco[chave] = {
                "id": r["id"],
                "nome": r["nome"],
                "clube": r["clube"],
                "liga": r["liga"],
                "fatorLiga": FATOR_LIGA.get(liga_norm, 0.72),
                "idade": r["idade"],
                "posicao": r["posicao"],
                "posicaoDetalhada": r["posicaoDetalhada"],
                "atributos": dict(r["atributos"]),
                "atributosRaw": dict(r["atributosRaw"]),
                "_fontes": [r["fonte"]],
                "_fontesPorChave": {k: r["fonte"] for k in r["atributos"]},
            }
        else:
            mesclar_registro(banco[chave], r)

    schema_set = set()
    jogadores = []
    for item in banco.values():
        schema_set.update(item["atributos"].keys())
        item["fontesPresentes"] = item.pop("_fontes")
        item["fontesPorChave"] = item.pop("_fontesPorChave")
        item["completudeMetricas"] = len(item["atributos"])
        jogadores.append(item)

    jogadores.sort(key=lambda x: (-x["completudeMetricas"], x["liga"], x["clube"], x["nome"]))
    jogadores = jogadores[:MAX_JOGADORES]
    schema_metricas = sorted(schema_set)

    agora = datetime.now(timezone.utc).isoformat()
    saida = {
        "atualizado_em": agora,
        "fonte": "Mega Base Unificada (ETL Multi-Fonte)",
        "modoMetricas": "mega_unificado",
        "total_jogadores": len(jogadores),
        "total_metricas": len(schema_metricas),
        "schemaMetricas": schema_metricas,
        "fontesStatus": fontes_status,
        "jogadores": jogadores,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, separators=(",", ":"))

    with open(MANIFEST_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "atualizado_em": agora,
            "total_jogadores": len(jogadores),
            "total_metricas": len(schema_metricas),
            "fontesStatus": fontes_status,
        }, f, ensure_ascii=False, indent=2)

    print(f"OK: {len(jogadores)} jogadores, {len(schema_metricas)} métricas.")


if __name__ == "__main__":
    main()
