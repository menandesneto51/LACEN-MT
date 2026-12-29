# -*- coding: utf-8 -*-
"""Procura no computador arquivos com dados do GAL.

Só lê: não altera, copia nem envia nada. Reconhece o arquivo pelos nomes das colunas,
mesmo que o nome do arquivo não diga "GAL", e mostra apenas caminho, tamanho e período.
Nenhum dado de paciente é exibido. Usa só a biblioteca padrão do Python (3.9+).

    python buscar_arquivos_gal.py                 # todos os discos locais
    python buscar_arquivos_gal.py --pasta D:\\Dados
    python buscar_arquivos_gal.py --rede          # inclui unidades de rede
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import os
import re
import sqlite3
import stat
import sys
import time
import unicodedata
import zipfile
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

TEXTO = {".csv", ".txt", ".tsv", ".sql"}
PLANILHA = {".xlsx", ".xlsm"}
BANCO = {".db", ".sqlite", ".sqlite3"}
EXTENSOES = TEXTO | PLANILHA | BANCO | {".xls", ".parquet", ".zip", ".gz"}
SO_NOME = {".bak", ".mdb", ".accdb", ".7z", ".rar", ".dbf", ".xlsb", ".pbix", ".feather", ".pkl", ".duckdb"}
PULAR = {
    "windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "$windows.~bt",
    "system volume information", "recovery", "node_modules", "site-packages", ".git", "__pycache__",
    "proc", "sys", "dev",
}
BLOCO = 256 * 1024
NOME_GAL = re.compile(r"(?<![a-z])(vw_?)?(gal|lacen)(?![a-z])", re.I)

# Colunas da VW_GAL, já sem acento, espaço ou sublinhado.
EXAME = {"exame", "metodologia", "statusexame", "agravorequisicao", "agravogal"}
RESULTADO = {f"camporesultado{i}" for i in range(1, 7)} | {"observacaoresultado", "resultado", "resultado1"}
DATAS = ["datasolicitacaodt", "datasolicitacao", "datacoletadt", "datacoleta", "dataliberacaodt", "dataliberacao"]
LUGAR = {"municipioresidenciapaciente", "municipiosolicitante", "ibgemunicipioresidenciapaciente"}
PROPRIAS = LUGAR | {"camporesultado1", "agravorequisicao", "agravogal", "statusexame", "metodologia"}

COMPLETO, PARCIAL, NOME = "COMPLETO", "PARCIAL", "SÓ O NOME"
SIGNIFICADO = {
    COMPLETO: "tem exame, resultado, data e município: serve para recalcular a positividade",
    PARCIAL: "tem parte das colunas do GAL: precisa ser conferido",
    NOME: "o nome lembra GAL/LACEN, mas as colunas não foram reconhecidas",
}


def chave(texto: object) -> str:
    sem = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", sem.lower())


def classificar(colunas) -> str | None:
    c = {chave(x) for x in colunas}
    if not c & PROPRIAS:
        return None
    if "exame" in c and c & RESULTADO and c & set(DATAS) and c & LUGAR:
        return COMPLETO
    return PARCIAL if len(c & (EXAME | RESULTADO | set(DATAS) | LUGAR)) >= 4 else None


def melhor(classes) -> str | None:
    achadas = set(classes)
    return next((c for c in (COMPLETO, PARCIAL) if c in achadas), None)


def _decodificar(b: bytes) -> str:
    if b[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b.decode("utf-16", "ignore")
    try:
        # O corte do bloco pode partir o último caractere: por isso "ignore" no fim.
        b[:-4].decode("utf-8")
        return b.decode("utf-8-sig", "ignore")
    except UnicodeDecodeError:
        return b.decode("latin-1")


def _data(texto: str) -> date | None:
    m = re.match(r"\s*(\d{4})-(\d{2})-(\d{2})|\s*(\d{2})/(\d{2})/(\d{4})", texto or "")
    if not m:
        return None
    g = m.groups()
    try:
        d = date(int(g[0]), int(g[1]), int(g[2])) if g[0] else date(int(g[5]), int(g[4]), int(g[3]))
    except ValueError:
        return None
    return d if date(2000, 1, 1) <= d <= date.today() else None


def ler_texto(inicio: bytes, fim: bytes = b"") -> tuple[str | None, str]:
    """(classe, período). O período vem só do começo e do fim do arquivo."""
    texto = _decodificar(inicio)
    linhas = texto.splitlines()
    for i, linha in enumerate(linhas[:15]):
        for sep in ";,\t|":
            if linha.count(sep) < 3:
                continue
            colunas = [chave(x) for x in next(csv.reader([linha], delimiter=sep), [])]
            classe = classificar(colunas)
            if not classe:
                continue
            col = next((colunas.index(d) for d in DATAS if d in colunas), None)
            if col is None:
                return classe, ""
            corpo = linhas[i + 1:-1] if len(inicio) >= BLOCO else linhas[i + 1:]
            corpo += _decodificar(fim).splitlines()[1:]
            datas = []
            for reg in csv.reader(corpo, delimiter=sep):
                if len(reg) == len(colunas) and (d := _data(reg[col])):
                    datas.append(d)
            return classe, f"{min(datas):%d/%m/%Y} a {max(datas):%d/%m/%Y}" if datas else ""
    return None, ""


def _identificadores(b: bytes) -> list[str]:
    """Nomes de coluna soltos em formato binário (parquet, xls) ou XML."""
    texto = b.decode("latin-1") + "\n" + b.replace(b"\x00", b"").decode("latin-1")
    return re.findall(r"[A-Za-zÀ-ÿ][\wÀ-ÿ ]{3,60}", texto)


def ler_planilha(f) -> str | None:
    classes = []
    with zipfile.ZipFile(f) as z:
        for nome in z.namelist():
            if nome == "xl/sharedStrings.xml" or nome.startswith("xl/worksheets/sheet"):
                with z.open(nome) as p:
                    xml = p.read(BLOCO).decode("utf-8", "ignore")
                classes.append(classificar(re.findall(r"<t[^>]*>([^<]+)</t>", xml)))
    return melhor(classes)


def ler_banco(caminho: Path) -> str | None:
    con = sqlite3.connect(f"file:{quote(caminho.as_posix())}?mode=ro&immutable=1", uri=True)
    try:
        tabelas = [t for (t,) in con.execute("select name from sqlite_master where type in ('table','view')")]
        return melhor(
            classificar(r[1] for r in con.execute('pragma table_info("{}")'.format(t.replace('"', '""'))))
            for t in tabelas
        )
    finally:
        con.close()


def ler_zip(caminho: Path) -> tuple[str | None, str]:
    achados = []
    with zipfile.ZipFile(caminho) as z:
        for info in z.infolist()[:2000]:
            ext = Path(info.filename).suffix.lower()
            if info.flag_bits & 1:  # com senha
                continue
            if ext in TEXTO:
                with z.open(info) as p:
                    achados.append(ler_texto(p.read(BLOCO)))
            elif ext in PLANILHA and info.file_size < 200 * 1024 * 1024:
                achados.append((ler_planilha(io.BytesIO(z.read(info))), ""))
    classe = melhor(c for c, _ in achados)
    return classe, next((p for c, p in achados if c == classe and p), "")


def examinar(caminho: Path, tamanho: int) -> tuple[str | None, str]:
    ext = caminho.suffix.lower()
    if ext in PLANILHA:
        return ler_planilha(caminho), ""
    if ext in BANCO:
        return ler_banco(caminho), ""
    if ext == ".zip":
        return ler_zip(caminho)
    if ext == ".gz":
        with gzip.open(caminho) as f:
            return ler_texto(f.read(BLOCO))
    with caminho.open("rb") as f:
        inicio = f.read(BLOCO)
        fim = b""
        if tamanho > 2 * BLOCO:
            f.seek(-BLOCO, os.SEEK_END)
            fim = f.read()
    if ext in TEXTO:
        return ler_texto(inicio, fim)
    return classificar(_identificadores(inicio + fim)), ""  # .parquet guarda as colunas no fim


def so_na_nuvem(st: os.stat_result) -> bool:
    """Arquivo do OneDrive ainda não baixado: abrir faria o download."""
    return bool(getattr(st, "st_file_attributes", 0) & (0x400000 | 0x1000))


def _atalho(e: os.DirEntry) -> bool:
    if e.is_symlink():
        return True
    tag = getattr(e.stat(follow_symlinks=False), "st_reparse_tag", 0)
    return tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)


def percorrer(raizes: list[Path], tudo: bool, contagem: dict):
    pilha = [str(r) for r in raizes]
    while pilha:
        pasta = pilha.pop()
        try:
            with os.scandir(pasta) as it:
                entradas = list(it)
        except OSError:
            contagem["sem_acesso"] += 1
            continue
        for e in entradas:
            try:
                if e.is_dir(follow_symlinks=False):
                    nome = e.name.lower()
                    appdata = nome == "local" and Path(pasta).name.lower() == "appdata"
                    if not _atalho(e) and (tudo or not (nome in PULAR or appdata)):
                        pilha.append(e.path)
                elif e.is_file(follow_symlinks=False):
                    contagem["vistos"] += 1
                    ext = os.path.splitext(e.name)[1].lower()
                    if ext in EXTENSOES or (ext in SO_NOME and NOME_GAL.search(e.name)):
                        yield Path(e.path), e.stat(follow_symlinks=False)
            except OSError:
                contagem["sem_acesso"] += 1


def buscar(raizes: list[Path], tudo: bool = False, avisar=lambda _: None) -> tuple[list[dict], dict]:
    achados, contagem, ultimo = [], {"vistos": 0, "sem_acesso": 0, "ilegiveis": 0}, time.monotonic()
    for caminho, st in percorrer(raizes, tudo, contagem):
        classe, periodo, obs = None, "", ""
        if st.st_size == 0 or caminho.name.startswith("~$"):
            continue
        if so_na_nuvem(st):
            obs = "só na nuvem, não aberto"
        elif caminho.suffix.lower() in EXTENSOES:
            try:
                classe, periodo = examinar(caminho, st.st_size)
            except Exception as exc:  # arquivo corrompido, aberto por outro programa, com senha…
                contagem["ilegiveis"] += 1
                obs = f"não foi possível ler ({type(exc).__name__})"
        if classe is None and NOME_GAL.search(caminho.stem):
            classe = NOME
        if classe:
            achados.append({
                "classe": classe, "modificado": datetime.fromtimestamp(st.st_mtime), "mb": st.st_size / 1024 ** 2,
                "periodo": periodo, "obs": obs, "caminho": str(caminho),
            })
        if time.monotonic() - ultimo > 5:
            ultimo = time.monotonic()
            avisar(f"  {contagem['vistos']} arquivos vistos, {len(achados)} achados… {str(caminho.parent)[:70]}")
    ordem = [COMPLETO, PARCIAL, NOME]
    achados.sort(key=lambda a: (ordem.index(a["classe"]), -a["modificado"].timestamp()))
    return achados, contagem


def discos(rede: bool) -> list[Path]:
    if os.name != "nt":
        return [Path("/")]
    import ctypes
    import string
    tipos = {2, 3} | ({4} if rede else set())  # removível, fixo, rede
    return [Path(f"{x}:\\") for x in string.ascii_uppercase
            if ctypes.windll.kernel32.GetDriveTypeW(f"{x}:\\") in tipos]


def main() -> int:
    ap = argparse.ArgumentParser(description="Procura arquivos com dados do GAL no computador (somente leitura).")
    ap.add_argument("--pasta", nargs="+", type=Path, help="Procura só nestas pastas.")
    ap.add_argument("--rede", action="store_true", help="Inclui unidades de rede.")
    ap.add_argument("--tudo", action="store_true", help="Inclui pastas do sistema e de programas (bem mais lento).")
    ap.add_argument("--saida", type=Path, default=Path.home() / "arquivos_gal_encontrados.csv")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    raizes = args.pasta or discos(args.rede)
    faltam = [str(p) for p in raizes if not p.is_dir()]
    if faltam:
        print("Pasta não encontrada:", ", ".join(faltam))
        return 2
    print("Procurando em:", ", ".join(map(str, raizes)), "\nPode demorar. Ctrl+C cancela.")
    try:
        achados, n = buscar(raizes, args.tudo, lambda m: print(m, flush=True))
    except KeyboardInterrupt:
        print("Busca cancelada.")
        return 1

    for classe, texto in SIGNIFICADO.items():
        grupo = [a for a in achados if a["classe"] == classe]
        print(f"\n{classe}: {len(grupo)} arquivo(s), {texto}")
        for a in grupo[:25]:
            extra = " | ".join(x for x in (a["periodo"] and f"datas da amostra: {a['periodo']}", a["obs"]) if x)
            print(f"  {a['modificado']:%d/%m/%Y}  {a['mb']:8.1f} MB  {a['caminho']}" + (f"\n      {extra}" if extra else ""))
        if len(grupo) > 25:
            print(f"  … e mais {len(grupo) - 25} na lista completa")

    with args.saida.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["classe", "modificado", "mb", "datas_da_amostra", "observacao", "caminho"])
        for a in achados:
            w.writerow([a["classe"], f"{a['modificado']:%Y-%m-%d %H:%M}", f"{a['mb']:.1f}".replace(".", ","),
                        a["periodo"], a["obs"], a["caminho"]])
    print(f"\n{n['vistos']} arquivos vistos; {n['sem_acesso']} itens sem acesso; {n['ilegiveis']} não puderam ser lidos.")
    print("Lista completa:", args.saida)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
