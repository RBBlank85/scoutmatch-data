import csv
import io
import json
import os
import re
import urllib.request
from datetime import datetime, timezone

OUTPUT_FILE = "jogadores.json"
LOCAL_FM_CSV = "fm_players.csv"
SNAPSHOT_CSV_URL = os.environ.get("SNAPSHOT_CSV_URL", "").strip()
MAX_JOGADORES = 100000

FATOR_LIGA = {
    "Premier League": 1.00,
    "English Premier Division": 1.00,
    "La Liga": 0.96,
    "Spanish First Division": 0.96,
    "Serie A": 0.94,
    "Italian Serie A": 0.94,
    "Bundesliga": 0.93,
    "German First Division": 0.93,
    "Ligue 1": 0.90,
    "French Ligue 1": 0.90,
    "Liga Portugal": 0.85,
    "Eredivisie": 0.83,
    "Brasileirão Série A": 0.78,
    "Campeonato Brasileiro Série A": 0.78,
    "Brazilian First Division": 0.78,
}

COLUNAS_META = {
    "uid", "id", "player_id", "infoid",
    "name", "player", "short_name", "common_name",
    "club", "team", "squad",
    "division", "league", "comp", "based", "nat", "nationality",
    "age", "dob", "birth_date",
    "position", "pos", "best_pos", "atp",
    "wage", "salary", "value", "transfer_value",
}


def normalizar_chave(chave: str) -> str:
    chave = chave.strip().lower()
    chave = re.sub(r"[^a-z0-9]+", "_", chave).strip("_")
    return chave


def ler_txt(row: dict, *chaves, padrao="") -> str:
    for k in chaves:
        v = row.get(k)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return padrao


def tentar_numero_fm(valor) -> tuple[bool, float, int]:
    """Retorna (eh_metrica, valor_normalizado_0_100, valor_original_arred)."""
    if valor is None:
        return (False, 0.0, 0)
    txt = str(valor).strip().replace(",", ".")
    if not txt or txt in {"-", "N/A", "na"}:
        return (False, 0.0, 0)
    # Faixas do FM tipo "15-18"
    if "-" in txt and not txt.startswith("-"):
        partes = txt.split("-")
        if len(partes) == 2:
            try:
                a = float(partes[0])
                b = float(partes[1])
                media_faixa = (a + b) / 2.0
                norm = max(0.0, min(100.0, media_faixa * 5.0 if media_faixa <= 20.0 else media_faixa))
                return (True, round(norm, 2), int(round(media_faixa)))
            except ValueError:
                return (False, 0.0, 0)
    try:
        num = float(txt)
    except ValueError:
        return (False, 0.0, 0)
    # Ignora anos/valores claramente fora de escala de atributo (ex.: 1998)
    if num > 100.0 and num < 1900.0:
        return (False, 0.0, 0)
    if num >= 1900.0:
        return (False, 0.0, 0)
    norm = max(0.0, min(100.0, num * 5.0 if num <= 20.0 else num))
    return (True, round(norm, 2), int(round(num)))


def mapear_posicao(pos_raw: str) -> str:
    p = (pos_raw or "").split(",")[0].strip().upper()
    if p in {"GK", "GOL", "G"}:
        return "GOL"
    if any(tag in p for tag in ("D C", "DC", "CB", "D L", "D R", "DL", "DR", "WB", "ZAG")):
        return "ZAG"
    if any(tag in p for tag in ("DM", "M C", "MC", "CM", "AM", "CAM", "MEI")):
        return "MEI"
    return "ATA"


def converter_fm_csv_completo(conteudo: str) -> tuple[list, list]:
    linhas = conteudo.splitlines()
    primeira = linhas[0] if linhas else ""
    if "\t" in primeira and primeira.count("\t") >= max(primeira.count(";"), primeira.count(",")):
        delim = "\t"
    elif primeira.count(";") >= primeira.count(","):
        delim = ";"
    else:
        delim = ","

    reader = csv.DictReader(io.StringIO(conteudo), delimiter=delim)
    chaves_metricas_vistas = set()
    jogadores = []

    for idx, raw in enumerate(reader, start=1):
        row = {}
        for k, v in raw.items():
            if k is None:
                continue
            nk = normalizar_chave(k)
            if nk:
                row[nk] = v

        nome = ler_txt(row, "name", "player", "short_name", "common_name", padrao=f"Jogador {idx}")
        clube = ler_txt(row, "club", "team", "squad", padrao="Sem Clube")
        liga = ler_txt(row, "division", "league", "comp", padrao="Outras Ligas")
        pos_raw = ler_txt(row, "position", "pos", "best_pos", padrao="MC")
        pos = mapear_posicao(pos_raw)
        uid = ler_txt(row, "uid", "id", "player_id", "infoid", padrao=str(idx))

        idade_txt = ler_txt(row, "age", padrao="25")
        try:
            idade = int(float(idade_txt.replace(",", ".")))
        except ValueError:
            idade = 25

        atributos = {}
        atributos_raw = {}

        for chave, valor in row.items():
            if chave in COLUNAS_META:
                continue
            eh_metrica, norm, orig = tentar_numero_fm(valor)
            if eh_metrica:
                atributos[chave] = norm
                atributos_raw[chave] = orig
                chaves_metricas_vistas.add(chave)

        jogadores.append({
            "id": f"fm_{uid}",
            "nome": nome,
            "clube": clube,
            "liga": liga,
            "fatorLiga": FATOR_LIGA.get(liga, 0.72),
            "idade": idade,
            "posicao": pos,
            "posicaoDetalhada": pos_raw,
            "atributos": atributos,
            "atributosRaw": atributos_raw,
        })

    schema_metricas = sorted(chaves_metricas_vistas)
    return jogadores[:MAX_JOGADORES], schema_metricas


def main():
    conteudo = ""
    fonte = "Football Manager (local)"

    if os.path.exists(LOCAL_FM_CSV):
        with open(LOCAL_FM_CSV, "r", encoding="utf-8-sig", errors="replace") as f:
            conteudo = f.read()
    elif SNAPSHOT_CSV_URL:
        req = urllib.request.Request(SNAPSHOT_CSV_URL, headers={"User-Agent": "scoutmatch-fm/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            conteudo = resp.read().decode("utf-8-sig", errors="replace")
        fonte = "Football Manager (CSV URL)"
    else:
        raise SystemExit("Coloque fm_players.csv no repo ou configure SNAPSHOT_CSV_URL.")

    jogadores, schema_metricas = converter_fm_csv_completo(conteudo)
    jogadores = sorted(jogadores, key=lambda x: (x["liga"], x["clube"], x["nome"]))

    saida = {
        "atualizado_em": datetime.now(timezone.utc).isoformat(),
        "fonte": fonte,
        "modoMetricas": "fm_completo",
        "total_jogadores": len(jogadores),
        "total_metricas": len(schema_metricas),
        "schemaMetricas": schema_metricas,
        "jogadores": jogadores,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, separators=(",", ":"))

    print(
        f"Salvo {OUTPUT_FILE} com {len(jogadores)} jogadores "
        f"e {len(schema_metricas)} métricas FM."
    )


if __name__ == "__main__":
    main()
