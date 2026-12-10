"""Jarvis HUD — servidor local da tela futurista do Jarvis.

Junta a voz do OpenJarvis (Whisper para ouvir, Kokoro/OpenAI para falar), um modelo
local no Ollama com ferramentas, e ações no computador (abrir apps e sites, pesquisar,
mostrar informações e imagens, status do sistema, arquivos e comandos).

Ações arriscadas (comandos e escrever arquivos) só rodam depois de confirmação na tela.

Uso (com o Python do OpenJarvis):
    python jarvis_hud.py [--port 8765] [--model qwen3.5:9b]
O servidor só escuta em 127.0.0.1 (este computador).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import datetime as dt
import html as html_mod
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import warnings
import webbrowser
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx
import psutil
import uvicorn
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

AQUI = Path(__file__).resolve().parent
SO = platform.system()  # "Windows", "Darwin", "Linux"
OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
if not OLLAMA.startswith("http"):
    OLLAMA = "http://" + OLLAMA
UA = {"User-Agent": "JarvisHUD/1.0 (assistente pessoal local)"}

# avisos técnicos de bibliotecas (torch, CTranslate2, Hugging Face) não interessam ao usuário
warnings.filterwarnings("ignore")
os.environ.setdefault("HF_HUB_DISABLE_IMPLICIT_TOKEN", "1")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
import logging  # noqa: E402

for _nome in ("openjarvis.speech.faster_whisper", "huggingface_hub", "faster_whisper"):
    logging.getLogger(_nome).setLevel(logging.ERROR)

app = FastAPI(title="Jarvis HUD")
ESTADO: dict[str, Any] = {"model": "", "nome": "senhor", "pendentes": {}}


# --------------------------------------------------------------------------- voz
_stt = None
_tts = None
_tts_pref: tuple[str, str, float] = ("kokoro", "", 1.0)
# um carregamento por vez: sem a trava, pedidos simultâneos carregavam o Whisper várias vezes
_trava_stt = threading.Lock()
_trava_tts = threading.Lock()
_trava_fala = threading.Lock()


def _config():
    from openjarvis.core.config import load_config

    return load_config()


def stt():
    global _stt
    if _stt is None:
        with _trava_stt:
            if _stt is None:
                from openjarvis.speech._discovery import get_speech_backend

                _stt = get_speech_backend(_config())
    return _stt


def tts():
    global _tts, _tts_pref
    if _tts is None:
        with _trava_tts:
            if _tts is None:
                from openjarvis.speech._tts_discovery import get_tts_backend, voice_preferences

                _tts_pref = voice_preferences(_config())
                _tts = get_tts_backend(_tts_pref[0])
    return _tts


MANTER_CARREGADO = "60m"   # o Ollama mantém o modelo na memória entre perguntas
OPCOES = {"temperature": 0.4, "num_ctx": 4096, "num_predict": 220}


def _aquecer_cerebro() -> None:
    """Carrega o modelo no Ollama e já processa as instruções fixas (ficam em cache)."""
    if not ESTADO.get("model"):
        return
    try:
        # libera a memória de outros modelos que ficaram carregados (ex.: um 9b de antes)
        for m in httpx.get(f"{OLLAMA}/api/ps", timeout=10).json().get("models", []):
            if m.get("name") != ESTADO["model"]:
                httpx.post(f"{OLLAMA}/api/generate", timeout=60, json={"model": m["name"], "keep_alive": 0})
                print(f"  (liberei da memória o modelo {m['name']})", flush=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        httpx.post(f"{OLLAMA}/api/chat", timeout=600, json={
            "model": ESTADO["model"], "stream": False, "think": False, "keep_alive": MANTER_CARREGADO,
            "messages": [{"role": "system", "content": prompt_sistema()}, {"role": "user", "content": "oi"}],
            "tools": esquema_ferramentas(), "options": {**OPCOES, "num_predict": 1}})
        print("  Cérebro carregado. Pode falar com o Jarvis!", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"  [aviso] Não consegui carregar o cérebro no Ollama: {exc}", flush=True)


def _pre_carregar() -> None:
    """Carrega cérebro, voz e audição em segundo plano assim que o servidor liga."""
    threading.Thread(target=_aquecer_cerebro, daemon=True).start()
    for fn in (stt, tts):
        try:
            fn()
        except Exception:  # noqa: BLE001
            pass


@app.post("/api/transcribe")
async def api_transcribe(file: UploadFile = File(...), language: str = Form("pt")):
    backend = await asyncio.to_thread(stt)
    if backend is None:
        return JSONResponse({"erro": "Reconhecimento de voz indisponível"}, status_code=501)
    dados = await file.read()
    ext = (file.filename or "fala.webm").rsplit(".", 1)[-1]
    texto = await asyncio.to_thread(_transcreve_rapido, backend, dados, ext, language or None)
    if texto is None:  # caminho padrão do OpenJarvis, se o rápido não estiver disponível
        kwargs = {"hotwords": "Jarvis"} if getattr(backend, "supports_hotwords", False) else {}
        res = await asyncio.to_thread(backend.transcribe, dados, format=ext, language=language or None, **kwargs)
        texto = res.text or ""
    return {"text": texto.strip()}


def _transcreve_rapido(backend, dados: bytes, ext: str, idioma: str | None) -> str | None:
    """Whisper com busca simples (beam 1) e corte de silêncio: bem mais rápido na CPU."""
    garante = getattr(backend, "_ensure_model", None)
    if garante is None:
        return None
    import tempfile

    try:
        modelo = garante()
        tmp = tempfile.NamedTemporaryFile(suffix="." + ext, delete=False)
        with tmp:
            tmp.write(dados)
        try:
            segs, _info = modelo.transcribe(
                tmp.name, language=idioma, beam_size=1, best_of=1, vad_filter=True,
                condition_on_previous_text=False, initial_prompt="Jarvis, assistente pessoal.")
            return "".join(s.text for s in segs)
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
    except Exception:  # noqa: BLE001
        return None


@app.post("/api/speak")
async def api_speak(request: Request):
    corpo = await request.json()
    texto = (corpo.get("text") or "").strip()[:1200]
    if not texto:
        return JSONResponse({"erro": "sem texto"}, status_code=400)
    backend = await asyncio.to_thread(tts)
    if backend is None:
        return JSONResponse({"erro": "Voz indisponível"}, status_code=501)
    pref_backend, voz, vel = _tts_pref
    if getattr(backend, "backend_id", "") != pref_backend:
        voz = ""  # vozes não servem entre backends diferentes; usa a padrão deste
    kwargs = {"speed": vel, "output_format": "wav"}
    if voz:
        kwargs["voice_id"] = voz
    def _sintetiza():
        with _trava_fala:
            return backend.synthesize(texto, **kwargs)

    res = await asyncio.to_thread(_sintetiza)
    return Response(content=res.audio, media_type="audio/wav")


# --------------------------------------------------------------- status do sistema
_rede_antes = {"t": time.time(), "io": psutil.net_io_counters()}
psutil.cpu_percent(None)


def status_sistema(detalhado: bool = False) -> dict:
    agora = time.time()
    io = psutil.net_io_counters()
    dt = max(0.5, agora - _rede_antes["t"])
    desce = (io.bytes_recv - _rede_antes["io"].bytes_recv) / dt
    sobe = (io.bytes_sent - _rede_antes["io"].bytes_sent) / dt
    _rede_antes.update(t=agora, io=io)
    mem = psutil.virtual_memory()
    raiz = "C:\\" if SO == "Windows" else "/"
    disco = psutil.disk_usage(raiz)
    bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    procs = []
    # a lista de processos é cara: só quando o usuário pergunta pelo computador
    for p in (psutil.process_iter(["name", "memory_info"]) if detalhado else []):
        try:
            procs.append((p.info["memory_info"].rss, p.info["name"]))
        except Exception:
            pass
    procs.sort(reverse=True)
    return {
        "cpu": psutil.cpu_percent(None),
        "nucleos": psutil.cpu_count(),
        "mem": mem.percent,
        "mem_gb": round(mem.used / 2**30, 1),
        "mem_total_gb": round(mem.total / 2**30, 1),
        "disco": disco.percent,
        "disco_livre_gb": round(disco.free / 2**30, 1),
        "bateria": None if bat is None else round(bat.percent),
        "na_tomada": None if bat is None else bool(bat.power_plugged),
        "rede_desce_kbs": round(desce / 1024, 1),
        "rede_sobe_kbs": round(sobe / 1024, 1),
        "ligado_ha_h": round((agora - psutil.boot_time()) / 3600, 1),
        "maquina": platform.node(),
        "sistema": f"{SO} {platform.release()}",
        "top_memoria": [{"nome": n, "mb": round(r / 2**20)} for r, n in procs[:5]],
    }


@app.get("/api/status")
async def api_status():
    return await asyncio.to_thread(status_sistema)


# ------------------------------------------------------------------------ ações
APPS_WINDOWS = {
    "calculadora": "calc", "bloco de notas": "notepad", "notepad": "notepad",
    "explorador de arquivos": "explorer", "explorador": "explorer", "arquivos": "explorer",
    "configurações": "ms-settings:", "configuracoes": "ms-settings:",
    "gerenciador de tarefas": "taskmgr", "paint": "mspaint", "terminal": "wt",
    "powershell": "powershell", "prompt de comando": "cmd", "câmera": "microsoft.windows.camera:",
    "camera": "microsoft.windows.camera:", "spotify": "spotify:", "whatsapp": "whatsapp:",
    "word": "winword", "excel": "excel", "powerpoint": "powerpnt", "outlook": "outlook",
    "chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "microsoft edge": "msedge",
    "loja": "ms-windows-store:", "microsoft store": "ms-windows-store:", "relógio": "ms-clock:",
    "relogio": "ms-clock:", "calendário": "outlookcal:", "email": "outlookmail:", "fotos": "ms-photos:",
    "mapas": "bingmaps:", "teams": "msteams:", "discord": "discord:", "steam": "steam:",
}
SITES = {
    "youtube": "https://www.youtube.com", "google": "https://www.google.com",
    "gmail": "https://mail.google.com", "netflix": "https://www.netflix.com",
    "instagram": "https://www.instagram.com", "github": "https://github.com",
    "whatsapp web": "https://web.whatsapp.com", "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai", "maps": "https://maps.google.com", "google maps": "https://maps.google.com",
}


ICONES_APP = {"calculadora": "🧮", "bloco de notas": "📝", "notepad": "📝", "explorador de arquivos": "📁",
              "explorador": "📁", "arquivos": "📁", "configurações": "⚙️", "configuracoes": "⚙️",
              "gerenciador de tarefas": "📊", "paint": "🎨", "terminal": "⌨️", "powershell": "⌨️",
              "prompt de comando": "⌨️", "câmera": "📷", "camera": "📷", "spotify": "🎧", "whatsapp": "💬",
              "word": "📄", "excel": "📈", "powerpoint": "📽️", "outlook": "✉️", "email": "✉️", "chrome": "🌐",
              "google chrome": "🌐", "edge": "🌐", "microsoft edge": "🌐", "loja": "🛍️", "microsoft store": "🛍️",
              "relógio": "⏰", "relogio": "⏰", "calendário": "📅", "fotos": "🖼️", "mapas": "🗺️", "teams": "👥",
              "discord": "🎮", "steam": "🎮"}


def _abrir(alvo: str) -> None:
    if SO == "Windows":
        os.startfile(alvo)  # type: ignore[attr-defined]
    elif SO == "Darwin":
        subprocess.Popen(["open", alvo])
    else:
        subprocess.Popen(["xdg-open", alvo], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def acao_abrir_site(endereco: str) -> tuple[str, list]:
    e = endereco.strip()
    chave = e.lower().removeprefix("o ").removeprefix("a ")
    if chave in SITES:
        url = SITES[chave]
    elif re.match(r"^https?://", e):
        url = e
    elif re.match(r"^[\w-]+(\.[\w-]+)+(/\S*)?$", e):
        url = "https://" + e
    else:
        url = "https://www.google.com/search?q=" + quote(e)
    webbrowser.open(url)
    dominio = urlparse(url).netloc.removeprefix("www.")
    nome = chave.title() if chave in SITES else (dominio if "google.com/search" not in url else e)
    return f"Abri {url} no navegador.", [{"tipo": "destaque", "rotulo": "Abrindo", "valor": nome[:40],
                                          "icone": f"https://www.google.com/s2/favicons?domain={dominio}&sz=128"}]


def acao_abrir_aplicativo(nome: str) -> tuple[str, list]:
    chave = nome.strip().lower()
    if chave in SITES:
        return acao_abrir_site(chave)
    try:
        if SO == "Windows":
            alvo = APPS_WINDOWS.get(chave)
            if alvo and (alvo.endswith(":") or ":" in alvo):
                _abrir(alvo)
            elif alvo:
                subprocess.Popen(["cmd", "/c", "start", "", alvo], shell=False)
            else:  # tenta pelo nome no menu Iniciar
                ps = ("$a = Get-StartApps | Where-Object { $_.Name -like '*" + chave.replace("'", "") +
                      "*' } | Select-Object -First 1; if ($a) { Start-Process ('shell:AppsFolder\\' + $a.AppID); "
                      "$a.Name } else { exit 3 }")
                r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=20)
                if r.returncode != 0:
                    return f"Não encontrei um aplicativo chamado {nome}.", []
                nome = r.stdout.strip() or nome
        elif SO == "Darwin":
            r = subprocess.run(["open", "-a", nome], capture_output=True, text=True, timeout=20)
            if r.returncode != 0:
                return f"Não encontrei um aplicativo chamado {nome}.", []
        else:
            exe = shutil.which(chave) or shutil.which(chave.replace(" ", "-"))
            if not exe:
                return f"Não encontrei um aplicativo chamado {nome}.", []
            subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:  # noqa: BLE001
        return f"Falha ao abrir {nome}: {exc}", []
    return f"Abri {nome}.", [{"tipo": "destaque", "rotulo": "Abrindo aplicativo", "valor": nome[:40],
                              "icone": ICONES_APP.get(chave, "◳")}]


async def acao_pesquisar(consulta: str) -> tuple[str, list]:
    def _busca():
        from openjarvis.tools.web_search import WebSearchTool

        return WebSearchTool().execute(query=consulta)

    try:
        res = await asyncio.to_thread(_busca)
        texto = res.content if res.success else ""
    except Exception as exc:  # noqa: BLE001
        texto, res = "", None
        erro = str(exc)
    else:
        erro = "" if res.success else res.content
    if not texto:
        return f"A pesquisa falhou: {erro or 'sem resultados'}", []
    itens = []
    for bloco in re.split(r"\n(?=\d+\.|\*\*|- \*\*|#)", texto)[:6]:
        url = re.search(r"https?://\S+", bloco)
        linhas = [l.strip(" *-#") for l in bloco.strip().splitlines() if l.strip()]
        if linhas:
            itens.append({"titulo": linhas[0][:120], "texto": " ".join(linhas[1:3])[:240],
                          "url": url.group(0).rstrip(").,") if url else ""})
    painel = {"tipo": "lista", "titulo": f"Pesquisa: {consulta}", "itens": itens[:5]}
    return texto[:3500], [painel]


async def acao_mostrar_sobre(assunto: str) -> tuple[str, list]:
    assunto = assunto.strip().strip("?.!")
    async with httpx.AsyncClient(timeout=12, headers=UA, follow_redirects=True) as c:
        for lang in ("pt", "en"):
            api = f"https://{lang}.wikipedia.org/w/api.php"
            try:
                r = await c.get(api, params={"action": "query", "list": "search", "srsearch": assunto,
                                             "format": "json", "srlimit": 1})
                achados = r.json().get("query", {}).get("search", [])
                if not achados:
                    continue
                titulo = achados[0]["title"]
                s = (await c.get(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/" +
                                 quote(titulo.replace(" ", "_"), safe=""))).json()
            except Exception:  # noqa: BLE001
                continue
            # miniatura grande (a original pode ser enorme ou em formato que o navegador não abre)
            img = (s.get("thumbnail") or {}).get("source", "")
            if img:
                img = re.sub(r"/(\d+)px-", "/800px-", img)
            else:
                try:
                    pg = (await c.get(api, params={"action": "query", "titles": titulo, "prop": "pageimages",
                                                   "pithumbsize": 800, "format": "json"})).json()
                    for pag in pg.get("query", {}).get("pages", {}).values():
                        img = (pag.get("thumbnail") or {}).get("source", "") or img
                except Exception:  # noqa: BLE001
                    pass
            texto = s.get("extract", "")
            painel = {"tipo": "imagem", "titulo": s.get("title", titulo), "texto": texto[:600], "imagem": img,
                      "url": s.get("content_urls", {}).get("desktop", {}).get("page", "")}
            return f"{s.get('title', titulo)}: {texto[:1500]}", [painel]
    return f"Não encontrei informações sobre {assunto}.", [{"tipo": "texto", "titulo": assunto,
                                                              "texto": "Nada encontrado na Wikipédia."}]


CODIGOS_CLIMA = {0: "céu limpo", 1: "quase limpo", 2: "parcialmente nublado", 3: "nublado", 45: "neblina",
                 48: "neblina", 51: "garoa", 53: "garoa", 55: "garoa forte", 61: "chuva fraca", 63: "chuva",
                 65: "chuva forte", 71: "neve", 80: "pancadas de chuva", 81: "pancadas de chuva",
                 82: "pancadas fortes", 95: "trovoadas", 96: "trovoadas com granizo", 99: "trovoadas com granizo"}


async def acao_clima(cidade: str) -> tuple[str, list]:
    async with httpx.AsyncClient(timeout=15, headers=UA) as c:
        g = (await c.get("https://geocoding-api.open-meteo.com/v1/search",
                         params={"name": cidade, "count": 1, "language": "pt"})).json()
        if not g.get("results"):
            return f"Não encontrei a cidade {cidade}.", []
        lugar = g["results"][0]
        w = (await c.get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": lugar["latitude"], "longitude": lugar["longitude"], "timezone": "auto",
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
            "forecast_days": 3})).json()
    cur, d = w["current"], w["daily"]
    desc = CODIGOS_CLIMA.get(cur["weather_code"], "tempo variável")
    nome = f"{lugar['name']}, {lugar.get('admin1') or lugar.get('country', '')}"
    dias = [{"dia": d["time"][i], "max": d["temperature_2m_max"][i], "min": d["temperature_2m_min"][i],
             "chuva": d["precipitation_probability_max"][i], "desc": CODIGOS_CLIMA.get(d["weather_code"][i], "")}
            for i in range(len(d["time"]))]
    cod = cur["weather_code"]
    icone = ("☀️" if cod == 0 else "🌤️" if cod in (1, 2) else "☁️" if cod in (3, 45, 48) else
             "⛈️" if cod >= 95 else "❄️" if cod == 71 else "🌧️")
    painel = {"tipo": "clima", "icone": icone, "titulo": nome, "temp": cur["temperature_2m"], "sensacao": cur["apparent_temperature"],
              "umidade": cur["relative_humidity_2m"], "vento": cur["wind_speed_10m"], "desc": desc, "dias": dias}
    texto = (f"{nome}: {cur['temperature_2m']}°C, sensação {cur['apparent_temperature']}°C, {desc}, "
             f"umidade {cur['relative_humidity_2m']}%. Próximos dias: " +
             "; ".join(f"{x['dia']}: {x['min']} a {x['max']}°C, chuva {x['chuva']}%" for x in dias))
    return texto, [painel]


def _caminho(c: str) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(c.strip().strip('"'))))
    return p if p.is_absolute() else Path.home() / p


def acao_ler_arquivo(caminho: str) -> tuple[str, list]:
    p = _caminho(caminho)
    if not p.is_file():
        return f"Arquivo não encontrado: {p}", []
    texto = p.read_text(encoding="utf-8", errors="replace")[:6000]
    return texto, [{"tipo": "codigo", "titulo": p.name, "texto": texto[:2500]}]


def acao_listar_pasta(caminho: str = "") -> tuple[str, list]:
    p = _caminho(caminho or "~")
    if not p.is_dir():
        return f"Pasta não encontrada: {p}", []
    itens = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:60]
    linhas = [("📁 " if x.is_dir() else "📄 ") + x.name for x in itens]
    return f"Conteúdo de {p}:\n" + "\n".join(linhas), [{"tipo": "codigo", "titulo": str(p), "texto": "\n".join(linhas)}]


def acao_escrever_arquivo(caminho: str, conteudo: str) -> tuple[str, list]:
    p = _caminho(caminho)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(conteudo, encoding="utf-8")
    return f"Arquivo salvo em {p}.", [{"tipo": "codigo", "titulo": f"Salvo: {p.name}", "texto": conteudo[:2500]}]


def acao_executar_comando(comando: str) -> tuple[str, list]:
    if SO == "Windows":
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", comando]
    else:
        cmd = ["bash", "-lc", comando]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90, cwd=str(Path.home()),
                           encoding="utf-8", errors="replace")
        saida = (r.stdout + ("\n" + r.stderr if r.stderr else "")).strip() or "(sem saída)"
        resumo = f"Código de saída {r.returncode}.\n{saida[:4000]}"
    except subprocess.TimeoutExpired:
        saida = resumo = "O comando passou de 90 segundos e foi interrompido."
    return resumo, [{"tipo": "codigo", "titulo": f"> {comando[:80]}", "texto": saida[:2500]}]


def acao_mostrar_na_tela(titulo: str, texto: str) -> tuple[str, list]:
    return "Mostrado na tela.", [{"tipo": "texto", "titulo": titulo, "texto": texto[:1500]}]


# ------------------------------------------------------------ memória e rotina
PASTA_DADOS = Path(os.environ.get("JARVIS_DADOS", Path.home() / ".jarvis_hud"))


def _le_json(nome: str, padrao):
    try:
        return json.loads((PASTA_DADOS / nome).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return padrao


def _grava_json(nome: str, dados) -> None:
    PASTA_DADOS.mkdir(parents=True, exist_ok=True)
    tmp = PASTA_DADOS / (nome + ".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(PASTA_DADOS / nome)


def acao_memoria(acao: str, fato: str = "") -> tuple[str, list]:
    fatos: list = _le_json("memoria.json", [])
    fato = fato.strip()
    if acao == "esquecer":
        chave = fato.lower()
        restantes = [f for f in fatos if chave not in f.lower()] if chave else []
        tirados = len(fatos) - len(restantes)
        _grava_json("memoria.json", restantes)
        return (f"Esqueci {tirados} lembrança(s).",
                [{"tipo": "destaque", "icone": "🧠", "valor": f"−{tirados}", "rotulo": "Memória apagada"}])
    if acao == "listar" or not fato:
        return ("Fatos guardados: " + ("; ".join(fatos) or "nenhum"),
                [{"tipo": "lista", "titulo": "Memória do Jarvis", "itens": [{"titulo": f, "texto": ""} for f in fatos[-12:]]}])
    if fato not in fatos:
        fatos.append(fato)
        _grava_json("memoria.json", fatos[-60:])
    return f"Guardei na memória: {fato}", [{"tipo": "destaque", "icone": "🧠", "valor": "Memorizado", "rotulo": fato[:80]}]


def fatos_memoria() -> str:
    fatos = _le_json("memoria.json", [])
    return ("\nO que você sabe sobre o usuário (ele pediu para lembrar): " + "; ".join(fatos[-30:]) + ".") if fatos else ""


def acao_notas(acao: str, texto: str = "") -> tuple[str, list]:
    notas: list = _le_json("notas.json", [])
    if acao == "anotar" and texto.strip():
        notas.append({"texto": texto.strip(), "quando": time.strftime("%d/%m %H:%M")})
        _grava_json("notas.json", notas[-200:])
        return "Anotado.", [{"tipo": "destaque", "icone": "📝", "valor": "Anotado", "rotulo": texto.strip()[:80]}]
    if acao == "apagar":
        _grava_json("notas.json", [])
        return f"Apaguei {len(notas)} anotação(ões).", [{"tipo": "destaque", "icone": "🗑️", "valor": str(len(notas)),
                                                          "rotulo": "Anotações apagadas"}]
    ult = notas[-10:]
    return ("Anotações: " + ("; ".join(f"{n['quando']}: {n['texto']}" for n in ult) or "nenhuma"),
            [{"tipo": "lista", "titulo": "Anotações", "itens": [{"titulo": n["texto"], "texto": n["quando"]} for n in reversed(ult)]}])


_NUM_PALAVRA = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "três": 3, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
                "sete": 7, "oito": 8, "nove": 9, "dez": 10, "onze": 11, "doze": 12, "quinze": 15, "vinte": 20,
                "trinta": 30, "quarenta": 40, "quarenta e cinco": 45, "cinquenta": 50, "sessenta": 60, "noventa": 90}


def _duracao(s: str) -> int | None:
    """'10 minutos', '1h30', 'meia hora', '90 segundos' -> segundos."""
    t = " " + s.lower().replace(",", ".") + " "
    for palavra, n in sorted(_NUM_PALAVRA.items(), key=lambda x: -len(x[0])):
        t = re.sub(rf"(?<=\s){palavra}(?=\s)", str(n), t)
    t = t.replace("meia hora", "30 minutos").replace("hora e meia", "hora 30 minutos")
    t = re.sub(r"(\d+)\s*h\s*(\d{1,2})\b(?!\s*(?:min|m\b))", r"\1 hora \2 min", t)   # 1h30
    total, achou = 0.0, False
    for num, un in re.findall(r"(\d+(?:\.\d+)?)\s*(h\b|hora|min|m\b|seg|s\b)", t):
        achou = True
        total += float(num) * {"h": 3600, "hora": 3600, "min": 60, "m": 60, "seg": 1, "s": 1}[un]
    if not achou and re.fullmatch(r"\s*(?:em\s+)?(\d+)\s*", t):
        total, achou = int(re.fullmatch(r"\s*(?:em\s+)?(\d+)\s*", t).group(1)) * 60, True
    return int(total) if achou and total > 0 else None


def _quando(s: str) -> float | None:
    """'em 10 minutos', '15:30', 'às 7h', 'amanhã 9:00' -> horário (epoch)."""
    t = s.lower().strip()
    hora = (re.search(r"(\d{1,2})\s*(?::|h)\s*(\d{2})?(?!\s*(?:min|seg|hora))", t)
            or re.search(r"\b(?:às|as|pras|para as)\s+(\d{1,2})()\b(?!\s*(?:min|seg|hora))", t))
    if hora and not re.search(r"\b(daqui|em \d+\s*(h|hora|min))", t):
        hh, mm = int(hora.group(1)), int(hora.group(2) or 0)
        if "tarde" in t or "noite" in t:
            hh = hh + 12 if hh < 12 else hh
        agora = dt.datetime.now()
        alvo = agora.replace(hour=hh % 24, minute=mm % 60, second=0, microsecond=0)
        if "amanh" in t or alvo <= agora:
            alvo += dt.timedelta(days=1)
        return alvo.timestamp()
    d = _duracao(t)
    return time.time() + d if d else None


def _novo_aviso(tipo: str, texto: str, fim: float) -> dict:
    avisos = _le_json("avisos.json", [])
    av = {"id": uuid.uuid4().hex[:10], "tipo": tipo, "texto": texto, "fim": fim, "criado": time.time()}
    avisos.append(av)
    _grava_json("avisos.json", avisos)
    return av


def acao_lembrete(texto: str, quando: str) -> tuple[str, list]:
    fim = _quando(quando)
    if not fim:
        return f"Não entendi quando lembrar ('{quando}'). Peça algo como 'em 10 minutos' ou 'às 15:30'.", []
    av = _novo_aviso("lembrete", texto.strip(), fim)
    hora = time.strftime("%H:%M", time.localtime(fim))
    return (f"Lembrete marcado para {hora}: {texto}",
            [{"tipo": "destaque", "icone": "🔔", "valor": hora, "rotulo": texto.strip()[:80], "fim": fim * 1000,
              "aviso": av["id"]}])


def acao_timer(duracao: str, nome: str = "") -> tuple[str, list]:
    seg = _duracao(duracao)
    if not seg:
        return f"Não entendi a duração '{duracao}'.", []
    av = _novo_aviso("timer", nome.strip() or "Timer", time.time() + seg)
    m, s_ = divmod(seg, 60)
    return (f"Timer de {m} min {s_} s iniciado.",
            [{"tipo": "destaque", "icone": "⏱️", "valor": f"{m:02d}:{s_:02d}", "rotulo": nome.strip() or "Timer",
              "fim": av["fim"] * 1000, "aviso": av["id"]}])


def acao_cancelar_avisos(texto: str = "") -> tuple[str, list]:
    avisos = _le_json("avisos.json", [])
    chave = texto.strip().lower()
    ficam = [a for a in avisos if a.get("entregue") or (chave and chave not in a["texto"].lower())]
    n = len(avisos) - len(ficam)
    _grava_json("avisos.json", ficam)
    return f"Cancelei {n} lembrete(s)/timer(s).", [{"tipo": "destaque", "icone": "🔕", "valor": str(n), "rotulo": "Cancelados"}]


@app.get("/api/avisos")
async def api_avisos():
    avisos = _le_json("avisos.json", [])
    agora = time.time()
    disparar = [a for a in avisos if not a.get("entregue") and a["fim"] <= agora]
    for a in disparar:
        a["entregue"] = True
    if disparar:
        # guarda só o que ainda vale (entregues há mais de 1 dia saem)
        _grava_json("avisos.json", [a for a in avisos if not a.get("entregue") or agora - a["fim"] < 86400])
    ativos = [{**a, "fim": a["fim"] * 1000} for a in avisos if not a.get("entregue")]
    return {"agora": agora * 1000, "ativos": sorted(ativos, key=lambda a: a["fim"]),
            "disparar": [{**a, "fim": a["fim"] * 1000} for a in disparar]}


# ------------------------------------------------------------- controle do PC
def _tecla(vk: int, vezes: int = 1) -> None:
    import ctypes

    u = ctypes.windll.user32  # type: ignore[attr-defined]
    for _ in range(vezes):
        u.keybd_event(vk, 0, 0, 0)
        u.keybd_event(vk, 0, 2, 0)


def _sh(cmd: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")


def _osa(script: str) -> str:
    return _sh(["osascript", "-e", script]).stdout.strip()


def _ps(script: str, timeout: int = 20) -> subprocess.CompletedProcess:
    return _sh(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], timeout)


ACOES_PC = ["volume_mais", "volume_menos", "volume", "mudo", "tocar_pausar", "proxima", "anterior",
            "brilho", "bloquear", "print"]


def acao_controlar_pc(acao: str, valor: str = "") -> tuple[str, list]:
    acao = acao.strip().lower()
    num = re.search(r"-?\d+", valor or "")
    n = int(num.group(0)) if num else None
    icone, rotulo, mostra = "🔊", "Volume", ""
    try:
        if acao in ("volume_mais", "volume_menos", "volume", "mudo"):
            passo = abs(n) if (n and acao != "volume") else 10
            if SO == "Windows":
                if acao == "mudo":
                    _tecla(0xAD)
                elif acao == "volume":
                    _tecla(0xAE, 50)
                    _tecla(0xAF, max(0, min(100, n or 50)) // 2)
                else:
                    _tecla(0xAF if acao == "volume_mais" else 0xAE, max(1, passo // 2))
            elif SO == "Darwin":
                if acao == "mudo":
                    _osa("set volume output muted not (output muted of (get volume settings))")
                elif acao == "volume":
                    _osa(f"set volume output volume {max(0, min(100, n or 50))}")
                else:
                    sinal = "+" if acao == "volume_mais" else "-"
                    _osa(f"set volume output volume ((output volume of (get volume settings)) {sinal} {passo})")
                mostra = _osa("output volume of (get volume settings)") + "%"
            else:
                arg = {"mudo": ["set-sink-mute", "@DEFAULT_SINK@", "toggle"],
                       "volume": ["set-sink-volume", "@DEFAULT_SINK@", f"{n or 50}%"],
                       "volume_mais": ["set-sink-volume", "@DEFAULT_SINK@", f"+{passo}%"],
                       "volume_menos": ["set-sink-volume", "@DEFAULT_SINK@", f"-{passo}%"]}[acao]
                _sh(["pactl", *arg])
            icone = {"mudo": "🔇", "volume_menos": "🔉"}.get(acao, "🔊")
            mostra = mostra or {"mudo": "Mudo", "volume": f"{n or 50}%", "volume_mais": f"+{passo}%",
                                "volume_menos": f"−{passo}%"}[acao]
        elif acao in ("tocar_pausar", "proxima", "anterior"):
            if SO == "Windows":
                _tecla({"tocar_pausar": 0xB3, "proxima": 0xB0, "anterior": 0xB1}[acao])
            elif SO == "Darwin":
                cmd = {"tocar_pausar": "playpause", "proxima": "next track", "anterior": "previous track"}[acao]
                app_ = "Spotify" if _osa('application "Spotify" is running') == "true" else "Music"
                _osa(f'tell application "{app_}" to {cmd}')
            else:
                _sh(["playerctl", {"tocar_pausar": "play-pause", "proxima": "next", "anterior": "previous"}[acao]])
            icone, rotulo = {"tocar_pausar": ("⏯️", "Música"), "proxima": ("⏭️", "Música"), "anterior": ("⏮️", "Música")}[acao]
            mostra = {"tocar_pausar": "Play / pausa", "proxima": "Próxima", "anterior": "Anterior"}[acao]
        elif acao == "brilho":
            icone, rotulo = "☀️", "Brilho"
            if SO == "Windows":
                atual = _ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness")
                if atual.returncode != 0 or not atual.stdout.strip():
                    return "Este monitor não permite ajustar o brilho pelo Windows (comum em monitores externos).", []
                base = int(re.findall(r"\d+", atual.stdout)[0])
                alvo = (base + n if valor.strip().startswith(("+", "-")) else n) if n is not None else base
                alvo = max(0, min(100, alvo))
                _ps("Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Invoke-CimMethod "
                    f"-MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={alvo}}}")
            elif shutil.which("brightnessctl"):
                alvo = n if n is not None else 70
                _sh(["brightnessctl", "set", (f"{abs(alvo)}%{'+' if alvo >= 0 else '-'}"
                                              if valor.strip().startswith(("+", "-")) else f"{alvo}%")])
            else:
                return "Não consigo ajustar o brilho neste sistema.", []
            mostra = f"{alvo}%"
        elif acao == "bloquear":
            icone, rotulo, mostra = "🔒", "Computador", "Bloqueado"
            if SO == "Windows":
                subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"])
            elif SO == "Darwin":
                _sh(["pmset", "displaysleepnow"])
            else:
                _sh(["loginctl", "lock-session"])
        elif acao == "print":
            pasta = Path.home() / ("Pictures" if (Path.home() / "Pictures").exists() else "") / "Jarvis"
            pasta.mkdir(parents=True, exist_ok=True)
            destino = pasta / time.strftime("print-%Y%m%d-%H%M%S.png")
            jpg = captura_tela(salvar=destino)
            cid = _guarda_captura(jpg)
            return (f"Captura de tela salva em {destino}.",
                    [{"tipo": "imagem", "titulo": "Captura de tela", "texto": f"Salva em {destino}",
                      "imagem": f"/api/captura/{cid}"}])
        else:
            return f"Ação desconhecida: {acao}. Use uma de: {', '.join(ACOES_PC)}.", []
    except FileNotFoundError as exc:
        return f"Falta um programa do sistema para isso ({exc.filename}).", []
    except Exception as exc:  # noqa: BLE001
        return f"Falha ao executar {acao}: {exc}", []
    return f"Feito: {acao} ({mostra}).", [{"tipo": "destaque", "icone": icone, "valor": mostra, "rotulo": rotulo}]


def acao_desligar_pc(modo: str) -> tuple[str, list]:
    modo = modo.strip().lower()
    cmds = {
        "Windows": {"desligar": ["shutdown", "/s", "/t", "15"], "reiniciar": ["shutdown", "/r", "/t", "15"],
                    "suspender": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], "cancelar": ["shutdown", "/a"]},
        "Darwin": {"desligar": ["osascript", "-e", 'tell app "System Events" to shut down'],
                   "reiniciar": ["osascript", "-e", 'tell app "System Events" to restart'],
                   "suspender": ["pmset", "sleepnow"]},
    }.get(SO, {"desligar": ["systemctl", "poweroff"], "reiniciar": ["systemctl", "reboot"],
               "suspender": ["systemctl", "suspend"]})
    if modo not in cmds:
        return f"Modo inválido: {modo}.", []
    subprocess.Popen(cmds[modo])
    extra = " em 15 segundos (diga 'cancelar desligamento' para abortar)" if SO == "Windows" and modo != "suspender" else ""
    return (f"Comando de {modo} enviado{extra}.",
            [{"tipo": "destaque", "icone": "⏻", "valor": modo.capitalize(), "rotulo": "Energia",
              **({"fim": (time.time() + 15) * 1000} if extra else {})}])


# ------------------------------------------------------------ ver a tela
CAPTURAS: dict[str, bytes] = {}


def _guarda_captura(jpg: bytes) -> str:
    cid = uuid.uuid4().hex[:10]
    CAPTURAS[cid] = jpg
    while len(CAPTURAS) > 6:
        CAPTURAS.pop(next(iter(CAPTURAS)))
    return cid


@app.get("/api/captura/{cid}")
async def api_captura(cid: str):
    dados = CAPTURAS.get(cid)
    if not dados:
        return JSONResponse({"erro": "captura não encontrada"}, status_code=404)
    tipo = "image/png" if dados[:4] == b"\x89PNG" else "image/jpeg"
    return Response(dados, media_type=tipo, headers={"Cache-Control": "no-store"})


_PS_CAPTURA = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace J -Name W -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware(); [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int c);'
[void][J.W]::SetProcessDPIAware()
$hud = @(Get-Process | Where-Object { $_.MainWindowTitle -like '*J.A.R.V.I.S*' } | ForEach-Object { $_.MainWindowHandle })
foreach ($h in $hud) { [void][J.W]::ShowWindow($h, 6) }
Start-Sleep -Milliseconds 500
try {
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
  $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
  if ('__PNG__') { $bmp.Save('__PNG__', [System.Drawing.Imaging.ImageFormat]::Png) }
  $k = [Math]::Min(1.0, 1280.0 / $b.Width); $w = [int]($b.Width * $k); $hh = [int]($b.Height * $k)
  $s = New-Object System.Drawing.Bitmap $bmp, $w, $hh
  $s.Save('__JPG__', [System.Drawing.Imaging.ImageFormat]::Jpeg)
} finally { foreach ($h in $hud) { [void][J.W]::ShowWindow($h, 9) } }
"""


def captura_tela(salvar: Path | None = None) -> bytes:
    """Fotografa a tela (escondendo o HUD um instante no Windows) e devolve um JPEG de até 1280 px."""
    jpg = Path(tempfile.gettempdir()) / f"jarvis-tela-{uuid.uuid4().hex[:6]}.jpg"
    try:
        if SO == "Windows":
            ps = _PS_CAPTURA.replace("__JPG__", str(jpg).replace("'", "''")).replace(
                "__PNG__", str(salvar or "").replace("'", "''"))
            r = _ps(ps, timeout=30)
            if r.returncode != 0 or not jpg.exists():
                raise RuntimeError(r.stderr.strip()[:200] or "falha na captura")
        elif SO == "Darwin":
            _sh(["screencapture", "-x", "-t", "jpg", str(jpg)])
            if salvar:
                _sh(["screencapture", "-x", str(salvar)])
            _sh(["sips", "-Z", "1280", str(jpg)])
        else:
            for cmd in (["gnome-screenshot", "-f", str(jpg)], ["grim", str(jpg)], ["scrot", "-o", str(jpg)],
                        ["import", "-window", "root", "-resize", "1280x>", str(jpg)]):
                if shutil.which(cmd[0]) and _sh(cmd).returncode == 0 and jpg.exists():
                    break
            if salvar and jpg.exists():
                shutil.copy(jpg, salvar.with_suffix(".jpg"))
        if not jpg.exists():
            raise RuntimeError("nenhum programa de captura de tela disponível")
        return jpg.read_bytes()
    finally:
        with contextlib.suppress(OSError):
            jpg.unlink()


async def _visao(pergunta: str, jpg: bytes) -> str:
    b64 = base64.b64encode(jpg).decode()
    instr = (pergunta.strip() or "Descreva o que aparece nesta tela.") + \
        " Responda em português do Brasil, objetivo, em até 5 frases. Leia textos importantes se houver."
    nv = ESTADO.get("nuvem")
    c = _cliente_http()
    if nv and nv.get("visao"):
        r = await c.post(f"{nv['base']}/chat/completions", headers={"Authorization": f"Bearer {nv['chave']}"}, json={
            "model": nv["visao"], "max_tokens": 450, "temperature": 0.2, "messages": [{"role": "user", "content": [
                {"type": "text", "text": instr},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]}]}, timeout=60)
        if r.status_code < 400:
            return r.json()["choices"][0]["message"]["content"].strip()
    r = await c.post(f"{OLLAMA}/api/chat", timeout=300, json={
        "model": ESTADO["model"], "stream": False, "think": False, "keep_alive": MANTER_CARREGADO,
        "messages": [{"role": "user", "content": instr, "images": [b64]}], "options": {**OPCOES, "num_predict": 300}})
    if r.status_code >= 400:
        raise RuntimeError("nenhum modelo com visão disponível (use Groq/Gemini ou um modelo local com visão)")
    return r.json().get("message", {}).get("content", "").strip()


async def acao_ver_tela(pergunta: str = "") -> tuple[str, list]:
    jpg = await asyncio.to_thread(captura_tela)
    cid = _guarda_captura(jpg)
    painel = {"tipo": "imagem", "titulo": "Sua tela", "texto": "", "imagem": f"/api/captura/{cid}"}
    try:
        desc = await _visao(pergunta, jpg)
    except Exception as exc:  # noqa: BLE001
        return f"Capturei a tela, mas não consegui analisá-la: {exc}", [painel]
    painel["texto"] = desc[:600]
    return f"O que aparece na tela do usuário: {desc}", [painel]


# ---------------------------------------------------------- informações ao vivo
async def acao_noticias(assunto: str = "") -> tuple[str, list]:
    q = assunto.strip() or "Brasil"
    itens = []
    async with httpx.AsyncClient(timeout=12, headers=UA, follow_redirects=True) as c:
        try:   # Bing traz miniaturas das notícias
            r = await c.get("https://www.bing.com/news/search", params={"q": q, "format": "rss", "mkt": "pt-BR",
                                                                           "setlang": "pt-BR"})
            raiz = ET.fromstring(r.content)
            for it in raiz.iter("item"):
                img = next((e.text for e in it if e.tag.lower().endswith("image") and e.text), "")
                if img:
                    img += ("&" if "?" in img else "?") + "w=640&h=360&c=7"
                fonte = next((e.text for e in it if e.tag.lower().endswith("source") and e.text), "")
                itens.append({"titulo": html_mod.unescape(it.findtext("title") or ""), "url": it.findtext("link") or "",
                              "texto": html_mod.unescape(re.sub(r"<[^>]+>", "", it.findtext("description") or ""))[:200],
                              "fonte": fonte, "imagem": img})
        except Exception:  # noqa: BLE001
            pass
        if not itens:   # alternativa: Google Notícias
            try:
                r = await c.get("https://news.google.com/rss/search", params={"q": q, "hl": "pt-BR", "gl": "BR",
                                                                             "ceid": "BR:pt-419"})
                for it in ET.fromstring(r.content).iter("item"):
                    titulo = html_mod.unescape(it.findtext("title") or "")
                    fonte = it.findtext("source") or ""
                    itens.append({"titulo": titulo.removesuffix(" - " + fonte), "url": it.findtext("link") or "",
                                  "texto": "", "fonte": fonte, "imagem": ""})
            except Exception as exc:  # noqa: BLE001
                return f"Não consegui buscar notícias: {exc}", []
    itens = [i for i in itens if i["titulo"]][:6]
    if not itens:
        return f"Não encontrei notícias sobre {q}.", []
    texto = "Manchetes: " + " | ".join(f"{i['titulo']} ({i['fonte']})" for i in itens)
    return texto, [{"tipo": "noticias", "titulo": f"Notícias · {q}", "itens": itens}]


MOEDAS = {"dolar": "USD", "dólar": "USD", "usd": "USD", "euro": "EUR", "eur": "EUR", "bitcoin": "BTC", "btc": "BTC",
          "libra": "GBP", "iene": "JPY", "peso": "ARS", "ethereum": "ETH", "eth": "ETH", "franco": "CHF",
          "dolar canadense": "CAD", "yuan": "CNY"}


async def acao_cotacoes(moedas: str = "") -> tuple[str, list]:
    pedidas = [cod for nome, cod in MOEDAS.items() if nome in moedas.lower()] or \
        [m for m in re.findall(r"\b[A-Z]{3}\b", moedas)] or ["USD", "EUR", "BTC"]
    pedidas = list(dict.fromkeys(pedidas))[:4]
    pares = ",".join(f"{m}-BRL" for m in pedidas)
    async with httpx.AsyncClient(timeout=12, headers=UA) as c:
        dados = (await c.get(f"https://economia.awesomeapi.com.br/json/last/{pares}")).json()
        serie = []
        with contextlib.suppress(Exception):
            hist = (await c.get(f"https://economia.awesomeapi.com.br/json/daily/{pedidas[0]}-BRL/30")).json()
            serie = [float(h["bid"]) for h in reversed(hist)]
    itens = []
    for m in pedidas:
        d = dados.get(f"{m}BRL")
        if not d:
            continue
        v = float(d["bid"])
        valor = (f"R$ {v:,.0f}" if v >= 1000 else f"R$ {v:,.2f}").replace(",", "X").replace(".", ",").replace("X", ".")
        itens.append({"rotulo": m, "valor": valor, "sub": f"{float(d['pctChange']):+.2f}%"})
    if not itens:
        return "Não consegui as cotações agora.", []
    texto = "Cotações agora: " + "; ".join(f"{i['rotulo']} {i['valor']} ({i['sub']} no dia)" for i in itens)
    return texto, [{"tipo": "destaque", "icone": "💱", "itens": itens, "rotulo": "Cotações em reais",
                    "serie": serie, "serie_rotulo": f"{pedidas[0]} · 30 dias"}]


async def acao_resumir_pagina(url: str) -> tuple[str, list]:
    url = url.strip()
    if not re.match(r"^https?://", url):
        url = "https://" + url
    async with httpx.AsyncClient(timeout=15, headers={**UA, "Accept-Language": "pt-BR,pt;q=0.9"},
                                 follow_redirects=True) as c:
        r = await c.get(url)
    h = r.text
    meta = lambda nome: (re.search(rf'<meta[^>]+(?:property|name)=["\']{nome}["\'][^>]+content=["\']([^"\']+)', h, re.I)
                         or re.search(rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{nome}["\']', h, re.I))
    titulo = html_mod.unescape((meta("og:title") or re.search(r"<title[^>]*>(.*?)</title>", h, re.S | re.I) or [None, url])[1]).strip()
    img = (meta("og:image") or [None, ""])[1]
    if img.startswith("/"):
        img = f"{urlparse(str(r.url)).scheme}://{urlparse(str(r.url)).netloc}{img}"
    corpo = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)[^>]*>.*?</\1>", " ", h)
    texto = html_mod.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", corpo))).strip()
    painel = ({"tipo": "imagem", "titulo": titulo[:120], "texto": "", "imagem": img, "url": str(r.url)} if img
              else {"tipo": "texto", "titulo": titulo[:120], "texto": str(r.url)})
    return f"Página '{titulo}'. Texto (resuma para o usuário): {texto[:6000]}", [painel]


async def acao_mostrar_mapa(lugar: str) -> tuple[str, list]:
    async with httpx.AsyncClient(timeout=12, headers=UA) as c:
        g = (await c.get("https://geocoding-api.open-meteo.com/v1/search",
                         params={"name": lugar, "count": 1, "language": "pt"})).json()
    if not g.get("results"):
        return f"Não encontrei o lugar {lugar}.", []
    l = g["results"][0]
    nome = ", ".join(x for x in (l.get("name"), l.get("admin1"), l.get("country")) if x)
    zoom = 11 if l.get("population", 0) > 200000 else 13
    return (f"Mapa de {nome} na tela (lat {l['latitude']:.3f}, lon {l['longitude']:.3f}).",
            [{"tipo": "mapa", "titulo": nome, "lat": l["latitude"], "lon": l["longitude"], "zoom": zoom,
              "url": f"https://www.google.com/maps/search/?api=1&query={l['latitude']},{l['longitude']}"}])


FERRAMENTAS = [
    ("abrir_site", "Abre um site ou faz uma busca no Google no navegador.",
     {"endereco": "nome do site (ex.: youtube), endereço (ex.: g1.globo.com) ou o que buscar"}, False),
    ("abrir_aplicativo", "Abre um aplicativo do computador pelo nome (ex.: calculadora, spotify, word).",
     {"nome": "nome do aplicativo"}, False),
    ("pesquisar_web", "Pesquisa na internet e mostra os resultados na tela. Use para fatos recentes.",
     {"consulta": "o que pesquisar"}, False),
    ("mostrar_sobre", "Mostra na tela um resumo com imagem sobre uma pessoa, lugar, obra, coisa ou conceito (Wikipédia).",
     {"assunto": "o assunto, ex.: Torre Eiffel"}, False),
    ("mostrar_mapa", "Mostra o mapa de um lugar (cidade, bairro, país) na tela.", {"lugar": "o lugar"}, False),
    ("clima", "Mostra o clima atual e a previsão de uma cidade.", {"cidade": "nome da cidade"}, False),
    ("noticias", "Mostra as últimas notícias com imagens (geral ou de um assunto).",
     {"assunto": "assunto das notícias (vazio = principais do Brasil)"}, False),
    ("cotacoes", "Mostra cotações em reais: dólar, euro, bitcoin, libra, ethereum etc.",
     {"moedas": "moedas pedidas, ex.: dólar e bitcoin (vazio = dólar, euro, bitcoin)"}, False),
    ("resumir_pagina", "Lê uma página da internet para você resumir.", {"url": "endereço da página"}, False),
    ("status_do_sistema", "Informa CPU, memória, disco, bateria e rede deste computador.", {}, False),
    ("controlar_pc", "Controla o computador: volume, música, brilho, bloquear a tela, tirar print.",
     {"acao": "a ação", "valor": "número opcional: % do volume/brilho, ou +20/-20 para variar"}, False),
    ("desligar_pc", "Desliga, reinicia ou suspende o computador (ou cancela um desligamento no Windows).",
     {"modo": "desligar, reiniciar, suspender ou cancelar"}, True),
    ("ver_tela", "Olha a tela do computador do usuário (captura + visão) e responde sobre o que aparece.",
     {"pergunta": "o que o usuário quer saber sobre a tela"}, False),
    ("memoria", "Guarda, lista ou esquece fatos sobre o usuário para lembrar em conversas futuras.",
     {"acao": "lembrar, esquecer ou listar", "fato": "o fato (ex.: meu time é o Flamengo)"}, False),
    ("notas", "Anotações rápidas: anotar, ler ou apagar todas.",
     {"acao": "anotar, ler ou apagar", "texto": "texto da anotação"}, False),
    ("lembrete", "Cria um lembrete/alarme: na hora o Jarvis avisa falando.",
     {"texto": "do que lembrar", "quando": "ex.: 'em 10 minutos', '15:30', 'amanhã 9:00'"}, False),
    ("timer", "Inicia um timer (contagem regressiva) que aparece na tela e toca ao acabar.",
     {"duracao": "ex.: '5 minutos', '1h30', '90 segundos'", "nome": "nome opcional, ex.: macarrão"}, False),
    ("cancelar_avisos", "Cancela lembretes e timers (todos, ou os que contêm um texto).",
     {"texto": "parte do texto do lembrete (vazio = todos)"}, False),
    ("listar_pasta", "Lista os arquivos de uma pasta (padrão: pasta do usuário).",
     {"caminho": "caminho da pasta, ex.: ~/Documents"}, False),
    ("ler_arquivo", "Lê um arquivo de texto e mostra na tela.", {"caminho": "caminho do arquivo"}, False),
    ("escrever_arquivo", "Cria ou substitui um arquivo de texto. Chame direto: a janela de autorização aparece sozinha para o usuário.",
     {"caminho": "caminho do arquivo", "conteudo": "texto completo do arquivo"}, True),
    ("executar_comando", "Executa um comando no terminal do computador (PowerShell no Windows). Chame direto: a janela de autorização aparece sozinha para o usuário; nunca peça confirmação em texto.",
     {"comando": "o comando exato"}, True),
    ("mostrar_na_tela", "Mostra um painel de texto na tela (listas, anotações, explicações, traduções).",
     {"titulo": "título curto", "texto": "conteúdo"}, False),
]
OPCIONAIS = {"listar_pasta": {"caminho"}, "noticias": {"assunto"}, "cotacoes": {"moedas"}, "controlar_pc": {"valor"},
             "ver_tela": {"pergunta"}, "memoria": {"fato"}, "notas": {"texto"}, "timer": {"nome"},
             "cancelar_avisos": {"texto"}}
ENUMS = {("controlar_pc", "acao"): ACOES_PC, ("desligar_pc", "modo"): ["desligar", "reiniciar", "suspender", "cancelar"],
         ("memoria", "acao"): ["lembrar", "esquecer", "listar"], ("notas", "acao"): ["anotar", "ler", "apagar"]}
EXECUTORES = {
    "abrir_site": acao_abrir_site, "abrir_aplicativo": acao_abrir_aplicativo, "pesquisar_web": acao_pesquisar,
    "mostrar_sobre": acao_mostrar_sobre, "mostrar_mapa": acao_mostrar_mapa, "clima": acao_clima,
    "noticias": acao_noticias, "cotacoes": acao_cotacoes, "resumir_pagina": acao_resumir_pagina,
    "status_do_sistema": lambda: (json.dumps(status_sistema(True), ensure_ascii=False), [{"tipo": "sistema"}]),
    "controlar_pc": acao_controlar_pc, "desligar_pc": acao_desligar_pc, "ver_tela": acao_ver_tela,
    "memoria": acao_memoria, "notas": acao_notas, "lembrete": acao_lembrete, "timer": acao_timer,
    "cancelar_avisos": acao_cancelar_avisos,
    "listar_pasta": acao_listar_pasta, "ler_arquivo": acao_ler_arquivo, "escrever_arquivo": acao_escrever_arquivo,
    "executar_comando": acao_executar_comando, "mostrar_na_tela": acao_mostrar_na_tela,
}
# (cancelar um desligamento no Windows dispensa a autorização: veja roda_chamadas)
ARRISCADAS = {nome for nome, _d, _p, risco in FERRAMENTAS if risco}


def esquema_ferramentas() -> list:
    out = []
    for nome, desc, params, _r in FERRAMENTAS:
        out.append({"type": "function", "function": {
            "name": nome, "description": desc,
            "parameters": {"type": "object",
                           "properties": {k: {"type": "string", "description": v,
                                              **({"enum": ENUMS[(nome, k)]} if (nome, k) in ENUMS else {})}
                                          for k, v in params.items()},
                           "required": [k for k in params if k not in OPCIONAIS.get(nome, set())]}}})
    return out


COMANDO_EXPLICITO = re.compile(r"(?:execut\w*|rod\w*)\s+(?:o\s+|este\s+|esse\s+)?comando\s*:?\s*(.+)$", re.I | re.S)
PEDE_ACAO = re.compile(
    r"\b(abr[ae]|abrir|execut\w*|rod[ae]|rodar|cri[ae]|criar|escrev\w*|salv[ae]|pesquis\w*|procur\w*|busqu\w*|"
    r"list[ae]|leia|ler|comando|toque|tocar|mostr\w*|exib\w*|anot\w*|lembr\w*|aument\w*|diminu\w*|"
    r"bloque\w*|deslig\w*|reinici\w*|paus\w*|timer|alarme)\b", re.I)


# --------------------------------------------------------------- cérebro na nuvem
# Opcional. Só é usado se houver chave no ambiente (nunca salva em arquivo):
#   GROQ_API_KEY     -> Groq (grátis com limite diário, muito rápido)
#   CEREBRAS_API_KEY -> Cerebras (grátis com limite diário, muito rápido)
#   GEMINI_API_KEY   -> Google Gemini (grátis com limite, ótimo em português)
#   OPENAI_API_KEY + JARVIS_CEREBRO=openai -> OpenAI (pago por uso)
NUVENS = {
    "groq": ("Groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY",
             ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "qwen/qwen3-32b", "llama-3.1-8b-instant"]),
    "cerebras": ("Cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY",
                 ["llama-3.3-70b", "gpt-oss-120b", "qwen-3-32b", "llama3.1-8b"]),
    "gemini": ("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY",
               ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-flash-latest"]),
    "openai": ("OpenAI", "https://api.openai.com/v1", "OPENAI_API_KEY", ["gpt-4.1-mini", "gpt-4o-mini", "gpt-4.1"]),
}
VISAO = {"groq": ["meta-llama/llama-4-scout-17b-16e-instruct", "meta-llama/llama-4-maverick-17b-128e-instruct"],
         "cerebras": ["llama-4-scout-17b-16e-instruct"]}
# se nenhum preferido existir, escolhe um modelo rápido da lista do provedor
_HEURISTICA = re.compile(r"(flash|70b|gpt-oss|instant|mini|32b)", re.I)
_EVITAR = re.compile(r"(image|tts|audio|vision|embed|guard|lite|preview-0|whisper|search|transcri)", re.I)


def escolher_nuvem(pedido: str) -> dict | None:
    """Devolve {nome, base, chave, modelo} ou None (fica local)."""
    if pedido == "local":
        return None
    candidatos = [pedido] if pedido in NUVENS else (["groq", "cerebras", "gemini"] if pedido == "auto" else [])
    for prov in candidatos:
        nome, base, var, preferidos = NUVENS[prov]
        chave = os.environ.get(var, "").strip()
        if not chave:
            if pedido != "auto":
                print(f"  [aviso] {var} não está definida; usando o cérebro local.")
            continue
        try:
            r = httpx.get(f"{base}/models", headers={"Authorization": f"Bearer {chave}"}, timeout=15)
            r.raise_for_status()
            disponiveis = [m["id"].removeprefix("models/") for m in r.json().get("data", [])]
        except Exception as exc:  # noqa: BLE001
            print(f"  [aviso] Não consegui acessar a {nome} ({exc}); usando o cérebro local.")
            continue
        modelo = (os.environ.get("JARVIS_MODELO_NUVEM") or next((m for m in preferidos if m in disponiveis), None)
                  or next((m for m in disponiveis if _HEURISTICA.search(m) and not _EVITAR.search(m)), None))
        if not modelo:
            print(f"  [aviso] Nenhum modelo conhecido disponível na {nome}; usando o cérebro local.")
            continue
        # modelo que enxerga imagens (para "ver a tela")
        visao = (os.environ.get("JARVIS_MODELO_VISAO")
                 or next((m for m in VISAO.get(prov, []) if m in disponiveis), None)
                 or next((m for m in disponiveis if re.search(r"llama-4|scout|maverick|vision|-vl", m, re.I)
                          and not re.search(r"guard|embed", m, re.I)), None)
                 or (modelo if prov in ("gemini", "openai") else None))
        return {"nome": nome, "base": base, "chave": chave, "modelo": modelo, "visao": visao}
    return None


# conexão reaproveitada (evita refazer o "aperto de mão" TLS com a nuvem a cada pergunta)
_CLIENTE: httpx.AsyncClient | None = None


def _cliente_http() -> httpx.AsyncClient:
    global _CLIENTE
    if _CLIENTE is None:
        _CLIENTE = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10),
                                     limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=120))
    return _CLIENTE


@contextlib.asynccontextmanager
async def _cliente():
    yield _cliente_http()


async def _mantem_conexao_quente() -> None:
    """Na nuvem: toca o servidor a cada 45 s para a conexão continuar aberta e pronta."""
    while True:
        nv = ESTADO.get("nuvem")
        if nv:
            try:
                await _cliente_http().get(f"{nv['base']}/models", headers={"Authorization": f"Bearer {nv['chave']}"},
                                          timeout=10)
            except Exception:  # noqa: BLE001
                pass
        await asyncio.sleep(45)


@app.on_event("startup")
async def _ao_ligar() -> None:
    asyncio.get_running_loop().create_task(_mantem_conexao_quente())


async def rodada_ollama(c, modelo: str, msgs: list, ferramentas: list | None):
    corpo = {"model": modelo, "messages": msgs, "stream": True, "think": False,
             "keep_alive": MANTER_CARREGADO, "options": OPCOES}
    if ferramentas:
        corpo["tools"] = ferramentas
    async with c.stream("POST", f"{OLLAMA}/api/chat", json=corpo) as r:
        r.raise_for_status()
        chamadas = []
        async for linha in r.aiter_lines():
            if not linha.strip():
                continue
            parte = json.loads(linha).get("message", {})
            chamadas += parte.get("tool_calls") or []
            if parte.get("content"):
                yield "texto", parte["content"]
            if chamadas:
                yield "tem_chamada", None
        yield "chamadas", chamadas


async def rodada_nuvem(c, nuvem: dict, msgs: list, ferramentas: list | None):
    corpo = {"model": nuvem["modelo"], "messages": msgs, "stream": True, "temperature": 0.4, "max_tokens": 320}
    if ferramentas:
        corpo["tools"] = ferramentas
        corpo["tool_choice"] = "auto"
    acum: dict[int, dict] = {}
    async with c.stream("POST", f"{nuvem['base']}/chat/completions", json=corpo,
                        headers={"Authorization": f"Bearer {nuvem['chave']}"}) as r:
        if r.status_code >= 400:
            corpo_erro = (await r.aread()).decode(errors="ignore")[:300]
            raise RuntimeError(f"{nuvem['nome']} respondeu {r.status_code}: {corpo_erro}")
        async for linha in r.aiter_lines():
            if not linha.startswith("data:"):
                continue
            dado = linha[5:].strip()
            if dado == "[DONE]":
                break
            escolha = (json.loads(dado).get("choices") or [{}])[0]
            delta = escolha.get("delta") or {}
            for tc in delta.get("tool_calls") or []:
                a = acum.setdefault(tc.get("index", 0), {"id": "", "nome": "", "args": ""})
                a["id"] = tc.get("id") or a["id"]
                fn = tc.get("function") or {}
                a["nome"] += fn.get("name") or ""
                a["args"] += fn.get("arguments") or ""
                yield "tem_chamada", None
            if delta.get("content"):
                yield "texto", delta["content"]
    chamadas = []
    for a in acum.values():
        try:
            args = json.loads(a["args"] or "{}")
        except ValueError:
            args = {}
        chamadas.append({"id": a["id"] or uuid.uuid4().hex[:12], "function": {"name": a["nome"], "arguments": args}})
    yield "chamadas", chamadas


PRECISA_FERRAMENTA = re.compile(
    r"\b(abr\w*|execut\w*|rod[ae]r?|cri[ae]r?|escrev\w*|salv\w*|pesquis\w*|procur\w*|busc\w*|mostr\w*|exib\w*|"
    r"veja|ver|imagem|imagens|foto\w*|clima|tempo|temperatura|chuv\w*|previs\w*|not[ií]cia\w*|atual\w*|"
    r"computador|sistema|cpu|mem[oó]ria|disco|bateria|processo\w*|internet|rede|arquivo\w*|pasta\w*|comando\w*|"
    r"terminal|list\w*|leia|ler|site\w*|youtube|google|spotify|whatsapp|navegador|programa\w*|aplicativo\w*|"
    r"app|toc\w*|m[uú]sica\w*|downloads?|documentos|desktop|[aá]rea de trabalho|volume|brilho|bloque\w*|"
    r"deslig\w*|reinici\w*|print|tela|lembr\w*|anot\w*|notas?|timer|alarme|cota[cç]\w*|d[oó]lar|euro|"
    r"bitcoin|mapa|traduz\w*|resum\w*|memoriz\w*|esque[cç]\w*|paus\w*|pr[oó]xima)\b", re.I)


def prompt_curto() -> str:
    return (f"Você é o J.A.R.V.I.S., inteligência artificial pessoal do usuário: mordomo britânico refinado, leal, "
            f"calmo, com humor seco e sutil. Trate o usuário por \"{ESTADO['nome']}\". Responda SEMPRE em português "
            f"do Brasil, em no máximo 2 ou 3 frases curtas, faladas: sem markdown, listas ou emojis.{fatos_memoria()}")


def momento() -> str:
    return "(contexto: agora são " + time.strftime("%H:%M de %A, %d/%m/%Y") + ")"


def prompt_sistema() -> str:
    return f"""Você é o J.A.R.V.I.S., a inteligência artificial pessoal do usuário, rodando no computador dele ({SO}).
Personalidade: mordomo britânico refinado, leal, calmo, eficiente, com humor seco e sutil. Trate o usuário por "{ESTADO['nome']}".
Responda SEMPRE em português do Brasil. Suas respostas são FALADAS: no máximo 2 ou 3 frases curtas,
sem markdown, sem listas, sem emojis. Detalhes longos vão para a tela com as ferramentas, não para a fala.
Conversa, conhecimento geral, contas e opiniões: responda DIRETO, sem ferramentas (é mais rápido).
Use ferramentas só quando o pedido exigir: abrir sites ou programas, notícias e fatos recentes (pesquisar_web),
mostrar uma pessoa, lugar, obra ou coisa (mostrar_sobre: use também em "quem é/foi..."), mapas, clima, notícias,
cotações, controlar volume/música/brilho/tela, lembretes, timers, anotações, memória, olhar a tela, arquivos ou
comandos. Ao mostrar algo, diga em uma frase o que está na tela. Quando o usuário disser algo pessoal que vale
lembrar ("meu nome é", "eu gosto de", "lembre que"), use memoria. Traduções: responda direto.
Para comandos no Windows use PowerShell. Nunca invente resultados de ferramentas.
REGRA CRÍTICA: você só pode dizer que abriu, executou, criou, pesquisou ou mostrou algo DEPOIS de chamar a ferramenta
correspondente e receber o resultado. Se o usuário pede para executar um comando, chame executar_comando
(o sistema pede a autorização dele sozinho; não pergunte antes).
Pasta do usuário: {Path.home()}.{fatos_memoria()}"""


async def executar_ferramenta(nome: str, args: dict) -> tuple[str, list]:
    fn = EXECUTORES.get(nome)
    if fn is None:
        return f"Ferramenta desconhecida: {nome}", []
    try:
        if asyncio.iscoroutinefunction(fn):
            return await fn(**args)
        return await asyncio.to_thread(fn, **args)
    except TypeError as exc:
        return f"Argumentos inválidos para {nome}: {exc}", []
    except Exception as exc:  # noqa: BLE001
        return f"Erro em {nome}: {exc}", []


def _sse(evento: dict) -> str:
    return "data: " + json.dumps(evento, ensure_ascii=False) + "\n\n"


# ------------------------------------------------------------- pré-roteador
# Pedidos óbvios viram ação direto, sem esperar o modelo decidir: o painel aparece sempre e mais rápido.
_TIRA_CHAMADO = re.compile(r"^\W*(?:ei\W+|ok\W+|ô\W+|oi\W+)?(?:jarvis|jarves|jervis|djarvis|jarbas|jarvas|jarvez|jarviz|j[aá]rvis)\W*", re.I)
_LIMPA = lambda x: re.sub(r"^\s*(?:d[aoe]s?|n[oa]s?|em|para|pra|sobre)\s+", "", x.strip(" ?!.,;")).strip()
_CIDADE = r"(?:em|de|d[oa]|para|pra|n[oa])\s+([A-Za-zÀ-ú][\wÀ-ú' .-]{1,40}?)\s*(?:hoje|amanh[ãa]|agora)?\s*[?.!]*$"


def rota_direta(texto: str) -> tuple[list, list]:
    """Devolve (chamadas, painéis) para pedidos claros. Vazio = deixa o modelo decidir."""
    t = _TIRA_CHAMADO.sub("", texto.strip()).strip()
    tl = t.lower()
    ch = lambda nome, **a: ([{"id": "pre_" + uuid.uuid4().hex[:8], "function": {"name": nome, "arguments": a}}], [])
    if re.search(r"\b(execut\w*|rod[ae]r?)\b.*\bcomando\b", tl):
        return [], []
    if re.search(r"\bque horas s[ãa]o\b|\bque dia [ée] hoje\b|\bhoras agora\b", tl):
        return [], [{"tipo": "relogio"}]
    # controle do PC
    m = re.search(r"\bvolume\b\D{0,20}?(\d{1,3})\s*%?", tl)
    if m and not re.search(r"\b(aument|diminu|abaix|baix|sobe|suba)\w*", tl):
        return ch("controlar_pc", acao="volume", valor=m.group(1))
    if re.search(r"\b(aument\w*|sobe|suba|subir|mais alto)\b.*\b(volume|som)\b|\b(volume|som)\b.*\b(mais alto|aument\w*)", tl):
        return ch("controlar_pc", acao="volume_mais")
    if re.search(r"\b(diminu\w*|abaix\w*|baix\w*|reduz\w*)\b.*\b(volume|som)\b|\b(volume|som)\b.*\b(mais baixo|diminu\w*)", tl):
        return ch("controlar_pc", acao="volume_menos")
    if re.search(r"\b(mut[ae]\w*|silenci\w*|tir[ae] o som|sem som|desmut\w*)\b", tl):
        return ch("controlar_pc", acao="mudo")
    if re.search(r"\b(pr[óo]xima|pul[ae]r?|avan[cç]\w*)\b.*\b(m[úu]sica|faixa|can[çc][ãa]o)\b|\bpr[óo]xima m[úu]sica\b", tl):
        return ch("controlar_pc", acao="proxima")
    if re.search(r"\b(m[úu]sica|faixa) anterior\b|\bvolt[ae]\w* (a|uma) m[úu]sica\b", tl):
        return ch("controlar_pc", acao="anterior")
    if re.search(r"\b(paus[ae]\w*|par[ae] a m[úu]sica|despaus\w*|continu[ae] a m[úu]sica|retom\w* a m[úu]sica|"
                 r"d[aê] play)\b", tl):
        return ch("controlar_pc", acao="tocar_pausar")
    if re.search(r"\b(tir[ae]\w*|fa[zç]\w*|ti\w*)\b.*\b(print|captura de tela|screenshot)\b", tl):
        return ch("controlar_pc", acao="print")
    if re.search(r"\bbloque\w*\b.*\b(computador|pc|tela|m[áa]quina|windows)\b", tl):
        return ch("controlar_pc", acao="bloquear")
    m = re.search(r"\b(?:timer|cron[ôo]metro|temporizador|contagem regressiva)\b.*?((?:\d+|meia|uma?|dois|duas|tr[êe]s|"
                  r"cinco|dez|quinze|vinte|trinta)\s*(?:h\w*|min\w*|seg\w*|s\b)[\w\s]*)", tl)
    if m:
        return ch("timer", duracao=m.group(1))
    # ver a tela
    if re.search(r"\b(minha tela|na tela|da tela|tela do (?:meu )?(?:computador|pc))\b", tl) and \
            re.search(r"\b(o que|v[êe]|veja|ver|olh\w*|le[ia]\w*|analis\w*|descrev\w*|explic\w*|tem|aparece)\b", tl) and \
            not re.search(r"\b(mostr\w*|coloc\w*|exib\w*)\b.*\bna tela\b", tl):
        return ch("ver_tela", pergunta=t)
    # informação ao vivo
    if re.search(r"\b(cota[çc][ãa]o|cota[çc][õo]es|quanto (?:est[áa]|t[áa]|custa|vale)|pre[çc]o)\b.*\b(d[óo]lar|euro|bitcoin|"
                 r"btc|libra|ethereum|iene|moedas?)\b|\bcota[çc][ãa]o\b|\bcota[çc][õo]es\b", tl):
        return ch("cotacoes", moedas=t)
    m = re.search(r"\bnot[íi]cias?\b(?:\s+(?:sobre|de|do|da|dos|das|no|na)\s+(.+))?", tl)
    if m and not re.search(r"\b(pesquis|abr[ae])\w*", tl):
        return ch("noticias", assunto=_LIMPA(m.group(1) or "").removeprefix("hoje").strip())
    m = re.search(r"\bmapa\s+(?:d[eoa]s?\s+|com\s+)?(.+)", t, re.I)
    if m and _LIMPA(m.group(1)):
        return ch("mostrar_mapa", lugar=_LIMPA(m.group(1)))
    if re.search(r"\b(clima|tempo|previs[ãa]o|temperatura|chov\w*|chuv\w*|calor|frio)\b", tl):
        m = re.search(_CIDADE, t, re.I)
        if m and not re.search(r"\b(tempo (?:livre|todo|que|de vida|demora)|quanto tempo)\b", tl):
            return ch("clima", cidade=m.group(1).strip())
    if re.search(r"\b(como est[áa]|status|estado|desempenho|uso)\b.*\b(computador|pc|sistema|m[áa]quina|cpu|mem[óo]ria)\b", tl):
        return ch("status_do_sistema")
    # mostrar / quem é
    m = re.search(r"\b(?:me\s+)?(?:mostr\w*|exib\w*|quero ver)\s+(?:(?:uma?s?|as?|os?)\s+)?(?:(?:foto|fotos|imagem|imagens|"
                  r"figura)\s+)?(?:d[eoa]s?\s+|sobre\s+)?(.+)", t, re.I)
    if m:
        alvo = _LIMPA(m.group(1))
        if alvo and not re.match(r"(?:minha|meu|minhas|meus|o status|a cota|as not|o clima|o tempo|a tela)\b", alvo, re.I):
            return ch("mostrar_sobre", assunto=alvo)
    m = re.search(r"\bquem (?:[ée]|foi|era|s[ãa]o|foram)\s+(.+)", t, re.I)
    if m:
        alvo = _LIMPA(m.group(1))
        if alvo and not re.match(r"(?:voc[êe]|vc|eu|que|o melhor|a melhor|mais)\b", alvo, re.I) and len(alvo.split()) <= 6:
            return ch("mostrar_sobre", assunto=alvo)
    return [], []


def _resumo(resultado: str) -> str:
    if resultado.lstrip().startswith("{"):
        return "Dados recebidos"
    r = re.sub(r"\s+", " ", resultado).strip()
    return r[:90] + ("…" if len(r) > 90 else "")


def _falhou(resultado: str) -> bool:
    return bool(re.match(r"(Erro|Falha|Falta|Este monitor|Ação desconhecida|Modo inválido|Não |A pesquisa falhou|Ferramenta desconhecida|Argumentos inválidos|"
                         r"O usuário NÃO|Capturei a tela, mas)", resultado))


@app.post("/api/chat")
async def api_chat(request: Request):
    corpo = await request.json()
    historico = [m for m in corpo.get("messages", []) if m.get("role") in ("user", "assistant")][-12:]
    ESTADO["nome"] = (corpo.get("nome") or ESTADO["nome"]).strip() or "senhor"
    modelo = corpo.get("model") or ESTADO["model"]

    async def gerar():
        # instruções fixas primeiro (o Ollama reaproveita o que já leu); a hora vai no fim
        ultimas = " ".join(m.get("content", "") for m in historico[-3:] if m.get("role") == "user")
        nuvem = ESTADO.get("nuvem")
        ultimo = next((m.get("content", "") for m in reversed(historico) if m.get("role") == "user"), "")
        pre_chamadas, pre_paineis = rota_direta(ultimo)
        # na nuvem é rápido: sempre com ferramentas. No local, só quando o pedido precisa
        com_ferramentas = bool(nuvem) or bool(pre_chamadas) or bool(PRECISA_FERRAMENTA.search(ultimas))
        # rota rápida: conversa comum vai sem as ferramentas (bem menos texto para o modelo ler)
        ferramentas = esquema_ferramentas() if com_ferramentas else None
        sistema = prompt_sistema() if com_ferramentas else prompt_curto()
        msgs = [{"role": "system", "content": sistema}, *historico[:-1],
                {"role": "system", "content": momento()}, *historico[-1:]]
        for p in pre_paineis:
            yield _sse({"tipo": "painel", "painel": p})

        async def roda_chamadas(chamadas: list, conteudo: str):
            """Executa as chamadas (pedindo autorização nas arriscadas) e registra os resultados."""
            if nuvem:  # formato OpenAI: argumentos em texto JSON e id em cada chamada
                msgs.append({"role": "assistant", "content": conteudo or None, "tool_calls": [
                    {"id": ch.get("id") or uuid.uuid4().hex[:12], "type": "function",
                     "function": {"name": ch["function"]["name"],
                                  "arguments": json.dumps(ch["function"].get("arguments") or {}, ensure_ascii=False)}}
                    for ch in chamadas]})
                for ch, m in zip(chamadas, msgs[-1]["tool_calls"]):
                    ch["id"] = m["id"]
            else:
                msgs.append({"role": "assistant", "content": conteudo,
                             "tool_calls": [{"function": ch["function"]} for ch in chamadas]})
            for ch in chamadas:
                nome = ch.get("function", {}).get("name", "")
                args = ch.get("function", {}).get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                aid = uuid.uuid4().hex[:8]
                yield _sse({"tipo": "acao", "id": aid, "nome": nome, "args": args})
                precisa_ok = nome in ARRISCADAS and not (nome == "desligar_pc" and args.get("modo") == "cancelar")
                if precisa_ok:
                    pid = uuid.uuid4().hex
                    fut = asyncio.get_running_loop().create_future()
                    ESTADO["pendentes"][pid] = fut
                    yield _sse({"tipo": "confirmar", "id": pid, "acao": aid, "nome": nome, "args": args})
                    try:
                        ok = await asyncio.wait_for(fut, timeout=120)
                    except asyncio.TimeoutError:
                        ok = False
                    finally:
                        ESTADO["pendentes"].pop(pid, None)
                    if not ok:
                        resultado, paineis = "O usuário NÃO autorizou esta ação. Não tente de novo.", []
                    else:
                        resultado, paineis = await executar_ferramenta(nome, args)
                else:
                    resultado, paineis = await executar_ferramenta(nome, args)
                for p in paineis:
                    yield _sse({"tipo": "painel", "painel": p})
                yield _sse({"tipo": "acao_fim", "id": aid, "nome": nome, "ok": not _falhou(resultado),
                            "resumo": _resumo(resultado)})
                if nuvem:
                    msgs.append({"role": "tool", "tool_call_id": ch["id"], "content": resultado[:6000]})
                else:
                    msgs.append({"role": "tool", "tool_name": nome, "content": resultado[:6000]})

        async with _cliente() as c:
            usou_ferramenta = cobrou = False
            if pre_chamadas:
                async for ev in roda_chamadas(pre_chamadas, ""):
                    yield ev
                usou_ferramenta = True
            pede_acao = bool(PEDE_ACAO.search(ultimo))
            tentativas_erro = 0
            for _rodada in range(7):
                if await request.is_disconnected():
                    return
                explicito = COMANDO_EXPLICITO.search(ultimo)
                # pode falar enquanto gera, salvo quando a resposta ainda pode ser recusada (cobrança)
                pode_fluir = usou_ferramenta or (not explicito and not (pede_acao and not cobrou))
                conteudo, chamadas, fluiu, tem_chamada = "", [], False, False
                rodada = (rodada_nuvem(c, nuvem, msgs, ferramentas) if nuvem
                          else rodada_ollama(c, modelo, msgs, ferramentas))
                try:
                    async for tipo, valor in rodada:
                        if tipo == "tem_chamada":
                            tem_chamada = True
                        elif tipo == "chamadas":
                            chamadas = valor
                        elif tipo == "texto":
                            conteudo += valor
                            if pode_fluir and not tem_chamada and "<think>" not in conteudo and "<function" not in conteudo:
                                fluiu = True
                                yield _sse({"tipo": "parcial", "texto": valor})
                except Exception as exc:  # noqa: BLE001
                    # a Groq às vezes recusa uma chamada de ferramenta mal formada: tenta de novo, depois sem ferramentas
                    if not fluiu and tentativas_erro < 2 and re.search(r"tool_use_failed|failed_generation|400", str(exc)):
                        tentativas_erro += 1
                        if tentativas_erro == 2:
                            ferramentas = None
                            msgs[0] = {"role": "system", "content": prompt_curto()}
                            msgs[:] = [m for m in msgs if m.get("role") != "tool" and not m.get("tool_calls")]
                        continue
                    yield _sse({"tipo": "erro", "texto": f"Não consegui falar com o cérebro ({exc})."[:400]})
                    return
                if fluiu and not chamadas:
                    yield _sse({"tipo": "resposta", "texto": conteudo.strip(), "fluiu": True})
                    return
                if not chamadas and explicito and not usou_ferramenta:
                    # pedido literal de comando: monta a chamada (a autorização continua obrigatória)
                    chamadas = [{"id": uuid.uuid4().hex[:12], "function": {"name": "executar_comando",
                                              "arguments": {"comando": explicito.group(1).strip().strip("`\"'")}}}]
                    conteudo = ""
                if not chamadas and pede_acao and not usou_ferramenta and not cobrou and ferramentas:
                    # o modelo respondeu sem agir: cobra uma vez antes de aceitar
                    cobrou = True
                    msgs.append({"role": "assistant", "content": conteudo})
                    msgs.append({"role": "user", "content": "(sistema) Você não chamou nenhuma ferramenta. Se o pedido "
                                 "exige uma ação, chame a ferramenta adequada agora. Se não exige, repita a resposta."})
                    continue
                if not chamadas:
                    texto = re.sub(r"<think>.*?</think>|<function.*", "", conteudo, flags=re.S).strip()
                    yield _sse({"tipo": "resposta", "texto": texto or "Perdão, não consegui formular uma resposta."})
                    return
                usou_ferramenta = True
                async for ev in roda_chamadas(chamadas, conteudo):
                    yield ev
            yield _sse({"tipo": "resposta", "texto": "Concluí as ações, " + ESTADO["nome"] + "."})

    return StreamingResponse(gerar(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/api/confirm")
async def api_confirm(request: Request):
    corpo = await request.json()
    fut = ESTADO["pendentes"].get(corpo.get("id", ""))
    if fut and not fut.done():
        fut.set_result(bool(corpo.get("ok")))
        return {"ok": True}
    return JSONResponse({"erro": "nada pendente"}, status_code=404)


@app.get("/api/health")
async def api_health():
    modelos = []
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            modelos = [m["name"] for m in (await c.get(f"{OLLAMA}/api/tags")).json().get("models", [])]
    except Exception:  # noqa: BLE001
        pass
    # responde na hora: não dispara carregamento (o pré-carregamento cuida disso)
    nv = ESTADO.get("nuvem")
    return {"model": ESTADO["model"], "modelos": modelos, "ollama": bool(modelos),
            "cerebro": f"{nv['nome']} · {nv['modelo']}" if nv else f"local · {ESTADO['model']}",
            "stt": _stt is not None, "tts": _tts is not None}


@app.get("/")
async def pagina():
    return FileResponse(AQUI / "hud.html", headers={"Cache-Control": "no-cache"})


def main() -> None:
    ap = argparse.ArgumentParser(description="Jarvis HUD")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--model", default=os.environ.get("JARVIS_MODEL", "qwen3.5:4b"))
    ap.add_argument("--cerebro", default=os.environ.get("JARVIS_CEREBRO", "auto"),
                    choices=["auto", "local", "groq", "cerebras", "gemini", "openai"],
                    help="auto = a 1ª nuvem com chave (Groq, Cerebras, Gemini), senão local")
    a = ap.parse_args()
    ESTADO["nuvem"] = escolher_nuvem(a.cerebro)
    try:
        tags = httpx.get(f"{OLLAMA}/api/tags", timeout=5).json().get("models", [])
        nomes = [m["name"] for m in tags]
    except Exception:  # noqa: BLE001
        nomes = []
    ESTADO["model"] = a.model if (a.model in nomes or not nomes) else nomes[0]
    if nomes and a.model not in nomes:
        print(f"[aviso] Modelo {a.model} não encontrado; usando {ESTADO['model']}. Rode: ollama pull {a.model}")
    nv = ESTADO["nuvem"]
    if nv:
        print(f"\n  J.A.R.V.I.S. HUD em http://127.0.0.1:{a.port}  (cérebro na nuvem: {nv['nome']} · {nv['modelo']})")
        print("  Cérebro carregado. Pode falar com o Jarvis!\n", flush=True)
        # com a nuvem, ouvir e falar ficam com o Edge: Whisper e Kokoro só carregam se forem usados
    else:
        print(f"\n  J.A.R.V.I.S. HUD em http://127.0.0.1:{a.port}  (cérebro local: {ESTADO['model']})")
        print("  Carregando o cérebro na memória (aguarde a mensagem 'Cérebro carregado')...\n", flush=True)
        threading.Thread(target=_pre_carregar, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
