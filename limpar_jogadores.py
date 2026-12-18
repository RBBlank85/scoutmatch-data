import json
import unicodedata

ARQUIVO = "jogadores.json"

FATOR_LIGA_POR_NOME = {
    "Brasileirão Série A": 0.78,
    "Premier League": 1.00,
    "La Liga": 0.96,
    "Serie A": 0.94,
    "Bundesliga": 0.93,
    "Ligue 1": 0.90,
}

ALIASES_CLUBE = {
    "gremio": "Grêmio",
    "gremio fbpa": "Grêmio",
    "atletico mg": "Atlético-MG",
    "atletico mineiro": "Atlético-MG",
    "sao paulo fc": "São Paulo",
}


def norm(texto: str) -> str:
    if not texto:
        return ""
    base = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(ch for ch in base if not unicodedata.combining(ch))
    return " ".join(sem_acento.lower().strip().split())


def norm_clube(clube: str) -> str:
    chave = norm(clube)
    return ALIASES_CLUBE.get(chave, (clube or "Sem Clube").strip())


def main():
    with open(ARQUIVO, "r", encoding="utf-8") as f:
        data = json.load(f)

    jogadores = data.get("jogadores", [])
    mapa = {}

    for j in jogadores:
        clube = norm_clube(j.get("clube", ""))
        liga = (j.get("liga") or "").strip()
        fator = FATOR_LIGA_POR_NOME.get(liga, j.get("fatorLiga", 0.8))

        item = {**j, "clube": clube, "fatorLiga": fator}
        chave = f"{norm(item.get('nome', ''))}|{norm(clube)}"

        atual = mapa.get(chave)
        if not atual:
            mapa[chave] = item
            continue

        item_fd = str(item.get("id", "")).startswith("fd_")
        atual_fd = str(atual.get("id", "")).startswith("fd_")
        if (item_fd and not atual_fd) or (
            item_fd == atual_fd and (item.get("minutos", 0) >= atual.get("minutos", 0))
        ):
            mapa[chave] = item

    limpos = sorted(
        mapa.values(),
        key=lambda x: (x.get("liga", ""), x.get("clube", ""), x.get("nome", "")),
    )
    data["jogadores"] = limpos
    data["total_jogadores"] = len(limpos)

    with open(ARQUIVO, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"Limpeza concluída: {len(jogadores)} -> {len(limpos)} jogadores.")


if __name__ == "__main__":
    main()
