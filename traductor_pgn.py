"""
Traductor de comentarios PGN con IA (Google Gemini) — v3.0

Solo se envía a la IA el TEXTO de los comentarios { ... }. Las jugadas, variantes,
encabezados y comandos especiales ([%mdl ...], [%cal ...], etc.) nunca salen del
programa, así que es imposible que la IA los modifique.

Pensado para personas sin conocimientos de informática:
  * La primera vez, un asistente guía paso a paso para conseguir y probar la clave.
  * El modelo de Gemini se elige solo. Si uno no responde, está saturado o se le
    acabó el cupo del día, el programa pasa automáticamente al siguiente.
  * Si se cae internet, espera a que vuelva. Si se acaba el cupo gratuito del día
    en todos los modelos, espera a que Google lo renueve y sigue solo.
  * El avance se guarda después de cada bloque: nada se pierde si se corta.
"""
import os
import re
import sys
import html
import json
import time
import queue
import socket
import logging
import logging.handlers
import threading
import traceback
import warnings
import subprocess
import webbrowser
from datetime import datetime, timedelta, timezone

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from google import genai
from google.genai import types, errors

warnings.filterwarnings("ignore")
logging.getLogger("google.genai").setLevel(logging.ERROR)
logging.getLogger("httpx").setLevel(logging.WARNING)

APP_NOMBRE = "TraductorPGN"
VERSION = "3.0"
URL_CLAVE = "https://aistudio.google.com/apikey"

IDIOMAS = [
    ("Español", "es"), ("Inglés", "en"), ("Francés", "fr"), ("Alemán", "de"),
    ("Italiano", "it"), ("Portugués", "pt"), ("Catalán", "ca"), ("Neerlandés", "nl"),
    ("Polaco", "pl"), ("Ruso", "ru"), ("Ucraniano", "uk"), ("Turco", "tr"),
    ("Chino (simplificado)", "zh"), ("Japonés", "ja"),
]

MODELO_AUTO = "Automático (recomendado)"
# Se usan solo si no se puede pedir a Google la lista de modelos de la cuenta.
# Los alias «-latest» los mantiene Google apuntando siempre a un modelo vigente.
MODELOS_RESPALDO = [
    "gemini-flash-latest", "gemini-flash-lite-latest",
    "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite",
    "gemini-2.5-flash", "gemini-2.5-flash-lite",
]
MAX_MODELOS_AUTO = 8          # cuántos modelos distintos se prueban, como máximo

MAX_CARACTERES_LOTE = 30000   # texto por pedido (menos pedidos = rinde más el cupo diario)
MAX_COMENTARIOS_LOTE = 400
MAX_TOKENS_SALIDA = 65536
TIEMPO_LIMITE_PEDIDO = 300    # s: si Gemini no contesta en este tiempo, se reintenta
PEDIDOS_SIMULTANEOS = 3
FALLOS_ANTES_DE_CAMBIAR = 3   # errores seguidos del servidor antes de probar otro modelo
ESPERAS_MINUTO_ANTES_DE_CAMBIAR = 4   # esperas por límite por minuto antes de probar otro
ENFRIAMIENTO = 300            # s que un modelo con problemas queda en pausa
RECHAZOS_PARA_DESCARTAR = 3   # errores 400 seguidos para dar por inservible un modelo


class ErrorFatal(Exception):
    """Error que no se puede resolver solo (por ejemplo, ninguna clave válida)."""


class Cancelado(Exception):
    """El usuario canceló la traducción."""


class PedidoRechazado(Exception):
    """Gemini rechazó este pedido en particular (no el modelo ni la clave)."""


# ======================================================================
#  Rutas, configuración y registro
# ======================================================================
def carpeta_app():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def recurso(nombre):
    return os.path.join(getattr(sys, "_MEIPASS", carpeta_app()), nombre)


def carpeta_datos():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    carpeta = os.path.join(base, APP_NOMBRE)
    try:
        os.makedirs(carpeta, exist_ok=True)
    except OSError:
        carpeta = carpeta_app()
    return carpeta


def ruta_config():
    return os.path.join(carpeta_datos(), "config.json")


def ruta_registro():
    return os.path.join(carpeta_datos(), "registro.txt")


log = logging.getLogger(APP_NOMBRE)


def iniciar_registro():
    log.setLevel(logging.INFO)
    try:
        h = logging.handlers.RotatingFileHandler(ruta_registro(), maxBytes=1_000_000,
                                                 backupCount=1, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
    except Exception:
        pass
    log.info("=== %s v%s iniciado ===", APP_NOMBRE, VERSION)


def ocultar(clave):
    return (clave[:4] + "…" + clave[-4:]) if len(clave) > 10 else "…"


def limpiar_clave(texto):
    """Quita espacios, saltos de línea y comillas que suelen colarse al copiar."""
    return re.sub(r"[\s\"'`]", "", texto or "")


def cargar_config():
    config = {}
    try:
        with open(ruta_config(), "r", encoding="utf-8") as f:
            config = json.load(f)
    except Exception:
        pass
    if not config.get("api_key"):
        viejo = os.path.join(carpeta_app(), "api_key.txt")   # versiones muy viejas
        try:
            with open(viejo, "r", encoding="utf-8") as f:
                config["api_key"] = limpiar_clave(f.read())
        except Exception:
            pass
    config.setdefault("claves_extra", [])
    config.setdefault("esperar_cupo", True)
    config.setdefault("sin_suspension", True)
    if config.get("modelo") in (None, "", "gemini-2.5-flash"):
        config["modelo"] = MODELO_AUTO      # las versiones anteriores fijaban este modelo
    return config


def guardar_config(config):
    try:
        tmp = ruta_config() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
        os.replace(tmp, ruta_config())
    except Exception:
        log.exception("No se pudo guardar la configuración")


# ======================================================================
#  Lectura y análisis del PGN
# ======================================================================
def leer_pgn(ruta):
    with open(ruta, "rb") as f:
        datos = f.read()
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return datos.decode(cod), cod
        except UnicodeDecodeError:
            continue
    return datos.decode("latin-1", errors="replace"), "latin-1"


def encontrar_comentarios(texto):
    """Devuelve las posiciones (inicio, fin) del contenido de cada comentario { ... }."""
    rangos = []
    i, n = 0, len(texto)
    while i < n:
        c = texto[i]
        if c == "{":
            fin = texto.find("}", i + 1)
            if fin == -1:
                break
            rangos.append((i + 1, fin))
            i = fin + 1
        elif c == "[":
            j, en_comillas = i + 1, False
            while j < n:
                ch = texto[j]
                if en_comillas:
                    if ch == "\\":
                        j += 2
                        continue
                    if ch == '"':
                        en_comillas = False
                elif ch == '"':
                    en_comillas = True
                elif ch in "]\n":
                    break
                j += 1
            i = j + 1
        elif c == ";":
            fin = texto.find("\n", i)
            i = n if fin == -1 else fin + 1
        else:
            i += 1
    return rangos


RE_COMANDO = re.compile(r"\[%[^\]]*\]")
RE_TIENE_LETRAS = re.compile(r"[^\W\d_]")


def separar_comandos(contenido):
    return RE_COMANDO.findall(contenido), RE_COMANDO.sub("", contenido)


def reconstruir(contenido, traduccion):
    comandos, _ = separar_comandos(contenido)
    inicio = contenido[: len(contenido) - len(contenido.lstrip())]
    final = contenido[len(contenido.rstrip()):]
    trad = traduccion.strip().replace("{", "(").replace("}", ")")
    if not comandos:
        return inicio + trad + final
    cmd = " ".join(comandos)
    if contenido.lstrip().startswith("[%"):
        return f"{inicio}{cmd} {trad}{final}"
    return f"{inicio}{trad} {cmd}{final}"


def armar_lotes(items):
    lotes, actual, tam = [], [], 0
    for item in items:
        largo = len(item[1])
        if actual and (tam + largo > MAX_CARACTERES_LOTE or len(actual) >= MAX_COMENTARIOS_LOTE):
            lotes.append(actual)
            actual, tam = [], 0
        actual.append(item)
        tam += largo
    if actual:
        lotes.append(actual)
    return lotes


# ======================================================================
#  Utilidades de tiempo, red y energía
# ======================================================================
def formato_tiempo(segundos):
    segundos = int(max(0, segundos))
    h, resto = divmod(segundos, 3600)
    m, s = divmod(resto, 60)
    if h:
        return f"{h} h {m:02d} min"
    if m:
        return f"{m} min {s:02d} s"
    return f"{s} s"


def proximo_reinicio_cupo():
    """El cupo diario de Gemini se renueva a la medianoche de California.
    Devuelve ese momento (con 5 minutos de margen) como marca de tiempo."""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("America/Los_Angeles")
    except Exception:
        tz = timezone(timedelta(hours=-8))
    ahora = datetime.now(tz)
    siguiente = (ahora + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return siguiente.timestamp()


def hay_internet():
    for destino in ("generativelanguage.googleapis.com", "www.google.com"):
        try:
            socket.create_connection((destino, 443), timeout=6).close()
            return True
        except OSError:
            continue
    return False


def esperar(segundos, mensaje, avisar, cancelado):
    """Espera mostrando una cuenta regresiva; se puede cancelar en cualquier momento."""
    fin = time.time() + segundos
    while True:
        restante = fin - time.time()
        if restante <= 0:
            return
        if cancelado():
            raise Cancelado()
        avisar(mensaje.format(s=formato_tiempo(restante)))
        time.sleep(min(1, restante))


def evitar_suspension(activar):
    """En Windows, impide que la PC se suspenda mientras se traduce."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        estado = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if activar else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(estado)
    except Exception:
        pass


def abrir_carpeta(ruta_archivo):
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(ruta_archivo)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", ruta_archivo])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(ruta_archivo)])
    except Exception:
        log.exception("No se pudo abrir la carpeta")


def crear_acceso_directo():
    """Crea un acceso directo «Traductor PGN» en el escritorio (solo en el .exe de Windows)."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    exe = sys.executable.replace("'", "''")
    carpeta = os.path.dirname(sys.executable).replace("'", "''")
    ps = ("$d=[Environment]::GetFolderPath('Desktop');"
          "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($d+'\\Traductor PGN.lnk');"
          f"$s.TargetPath='{exe}';$s.WorkingDirectory='{carpeta}';$s.IconLocation='{exe}';$s.Save()")
    try:
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                       creationflags=0x08000000, timeout=30, check=True)
        return True
    except Exception:
        log.exception("No se pudo crear el acceso directo")
        return False


# ======================================================================
#  Gemini: clasificación de errores
# ======================================================================
def codigo_de(e):
    return getattr(e, "code", None)


def es_clave_invalida(e):
    t = str(e)
    return ("API_KEY_INVALID" in t or "API key not valid" in t or "API key expired" in t
            or codigo_de(e) == 401)


def es_limite_diario(e):
    t = str(e)
    return "PerDay" in t or "per day" in t.lower() or "RequestsPerDay" in t


def segundos_sugeridos(e, por_defecto=60):
    m = re.search(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", str(e))
    return min(int(float(m.group(1))) + 2, 300) if m else por_defecto


def es_error_de_red(e):
    if isinstance(e, (OSError, socket.timeout, TimeoutError)):
        return True
    nombre = type(e).__name__.lower()
    return any(x in nombre for x in ("connect", "timeout", "network", "protocol", "read", "remote"))


# ======================================================================
#  Gemini: elección y rotación de modelos y claves
# ======================================================================
def puntaje_modelo(nombre):
    """Ordena los modelos: primero «flash» estables más nuevos, después «flash-lite», al final «pro»."""
    n = nombre.lower()
    if n.endswith("-latest"):
        version, preliminar = 99.0, 0.5
    else:
        m = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
        version = float(m.group(1)) if m else 0.0
        preliminar = 1 if ("preview" in n or "exp" in n) else 0
    if "flash-lite" in n or "flash-8b" in n:
        familia = 1
    elif "flash" in n:
        familia = 0
    elif "pro" in n:
        familia = 2
    else:
        familia = 3
    return (familia, preliminar, -version, n)


EXCLUIR_MODELOS = ("embedding", "tts", "image", "audio", "live", "native", "transcribe",
                   "vision", "omni", "computer", "robotics", "nano", "banana", "veo",
                   "imagen", "learnlm", "aqa", "thinking", "deep-research", "agent")


def modelos_de_texto(client):
    nombres = set()
    for m in client.models.list():
        nombre = (m.name or "").replace("models/", "")
        acciones = getattr(m, "supported_actions", None) or []
        if (nombre.startswith("gemini") and "generateContent" in acciones
                and not any(x in nombre.lower() for x in EXCLUIR_MODELOS)):
            nombres.add(nombre)
    return sorted(nombres, key=puntaje_modelo)


class Proveedor:
    """Reparte los pedidos entre las claves y modelos disponibles y salta al siguiente
    cuando uno falla, se satura o se queda sin cupo diario."""

    def __init__(self, claves, modelo_elegido, esperar_cupo=True):
        self.claves = [c for c in dict.fromkeys(claves) if c]
        self.modelo_elegido = modelo_elegido
        self.esperar_cupo = esperar_cupo
        self.lock = threading.Lock()
        self.clientes = {}
        self.combos = []              # (clave, modelo) en orden de preferencia
        self.agotado = set()          # sin cupo diario
        self.muerto = set()           # no existe / clave inválida / inservible
        self.pausa = {}               # combo -> hasta cuándo descansa
        self.rechazos = {}            # combo -> errores 400 seguidos
        self.sin_razonamiento = set() # modelos que no aceptan la config de razonamiento
        self.sin_temperatura = set()
        self.reinicio = None          # cuándo se renueva el cupo diario
        self.ultimo = None

    # --- preparación -------------------------------------------------
    def cliente(self, clave):
        if clave not in self.clientes:
            self.clientes[clave] = genai.Client(
                api_key=clave,
                http_options=types.HttpOptions(timeout=TIEMPO_LIMITE_PEDIDO * 1000))
        return self.clientes[clave]

    def preparar(self, avisar, cancelado):
        """Comprueba las claves y arma la lista de modelos a usar."""
        validas = []
        for n, clave in enumerate(self.claves, 1):
            sufijo = f" ({n} de {len(self.claves)})" if len(self.claves) > 1 else ""
            while True:
                if cancelado():
                    raise Cancelado()
                avisar(f"Conectando con Gemini{sufijo}…")
                try:
                    lista = modelos_de_texto(self.cliente(clave))
                    break
                except errors.APIError as e:
                    if es_clave_invalida(e) or codigo_de(e) in (400, 401, 403):
                        log.warning("Clave %s descartada: %s", ocultar(clave), e)
                        lista = None
                        break
                    log.warning("Error al listar modelos con %s: %s", ocultar(clave), e)
                    lista = []           # se usan los modelos de respaldo
                    break
                except Exception as e:
                    if es_error_de_red(e) and not hay_internet():
                        esperar(30, "No hay conexión a internet.\n"
                                    "Revisá el wifi o el cable; se reintenta en {s}…",
                                avisar, cancelado)
                        continue
                    log.warning("No se pudo listar modelos con %s: %s", ocultar(clave), e)
                    lista = []
                    break
            if lista is None:
                continue
            if self.modelo_elegido and self.modelo_elegido != MODELO_AUTO:
                modelos = [self.modelo_elegido] + [m for m in (lista or MODELOS_RESPALDO)
                                                   if m != self.modelo_elegido]
            else:
                modelos = lista or MODELOS_RESPALDO
            validas.append((clave, modelos[:MAX_MODELOS_AUTO]))

        if not validas:
            raise ErrorFatal("La clave de Gemini no es válida (o fue borrada).\n\n"
                             "Tocá «Cambiar clave» y seguí los pasos para crear una nueva.")
        # Primero todos los modelos de la primera clave, después los de la segunda, etc.
        self.combos = [(clave, m) for clave, modelos in validas for m in modelos]
        log.info("Modelos a usar: %s", ", ".join(f"{m}@{ocultar(c)}" for c, m in self.combos))

    # --- estado ------------------------------------------------------
    def _disponibles(self):
        ahora = time.time()
        return [c for c in self.combos
                if c not in self.muerto and c not in self.agotado
                and self.pausa.get(c, 0) <= ahora]

    def elegir(self, evitar=None):
        """Devuelve el mejor (clave, modelo) utilizable, o un motivo de espera."""
        with self.lock:
            if self.reinicio and time.time() >= self.reinicio:
                log.info("Se renovó el cupo diario: se vuelven a probar todos los modelos")
                self.agotado.clear()
                self.reinicio = None
            vivos = [c for c in self.combos if c not in self.muerto]
            if not vivos:
                return None, ("fatal", None)
            disponibles = self._disponibles()
            if evitar:
                otros = [c for c in disponibles if c[1] not in evitar]
                disponibles = otros or disponibles
            if disponibles:
                self.ultimo = disponibles[0]
                return disponibles[0], None
            en_pausa = [self.pausa[c] for c in vivos if c not in self.agotado and c in self.pausa]
            if en_pausa:
                return None, ("pausa", min(en_pausa))
            if self.reinicio is None:
                self.reinicio = proximo_reinicio_cupo()
            return None, ("cupo", self.reinicio)

    def marcar(self, combo, estado, segundos=ENFRIAMIENTO):
        with self.lock:
            if estado == "agotado":
                self.agotado.add(combo)
                log.info("Sin cupo diario: %s", combo[1])
            elif estado == "muerto":
                self.muerto.add(combo)
                log.info("Modelo descartado: %s", combo[1])
            elif estado == "clave_invalida":
                for c in self.combos:
                    if c[0] == combo[0]:
                        self.muerto.add(c)
                log.info("Clave descartada: %s", ocultar(combo[0]))
            elif estado == "pausa":
                self.pausa[combo] = time.time() + segundos
                log.info("Modelo en pausa %d s: %s", segundos, combo[1])

    def rechazo(self, combo, hubo):
        """Cuenta errores 400 seguidos; si son muchos, el modelo no sirve para esto."""
        with self.lock:
            if not hubo:
                self.rechazos.pop(combo, None)
                return False
            self.rechazos[combo] = self.rechazos.get(combo, 0) + 1
            return self.rechazos[combo] >= RECHAZOS_PARA_DESCARTAR

    def config_pedido(self, modelo):
        m = modelo.lower()
        razonamiento = None
        if modelo not in self.sin_razonamiento:
            if "gemini-2.5" in m:
                razonamiento = types.ThinkingConfig(thinking_budget=128 if "pro" in m else 0)
            elif not ("gemini-1" in m or "gemini-2.0" in m):
                razonamiento = types.ThinkingConfig(thinking_level="low")
        antiguo = bool(re.search(r"gemini-(1|2)\.", m))
        temperatura = 0.2 if (antiguo and modelo not in self.sin_temperatura) else None
        return types.GenerateContentConfig(
            temperature=temperatura,
            max_output_tokens=MAX_TOKENS_SALIDA,
            response_mime_type="application/json",
            response_schema=list[str],
            thinking_config=razonamiento,
        )

    def describir_ultimo(self):
        return self.ultimo[1] if self.ultimo else ""


def llamar_ia(prov, prompt, avisar, cancelado, evitar=None):
    """Envía el pedido y no se rinde: reintenta, cambia de modelo o de clave, espera a que
    vuelva internet o a que se renueve el cupo. Devuelve (texto, motivo_fin, modelo)."""
    fallos = {}
    esperas_minuto = {}
    while True:
        if cancelado():
            raise Cancelado()
        combo, espera = prov.elegir(evitar)
        if combo is None:
            tipo, hasta = espera
            if tipo == "fatal":
                raise ErrorFatal("Ninguna clave ni modelo de Gemini funciona.\n\n"
                                 "Revisá la clave con «Cambiar clave».")
            if tipo == "pausa":
                esperar(max(1, hasta - time.time()),
                        "Gemini está saturado en este momento.\nSe vuelve a intentar en {s}…",
                        avisar, cancelado)
                continue
            # Se acabó el cupo del día en todo
            if not prov.esperar_cupo:
                raise ErrorFatal("Se usó todo el cupo gratuito de hoy en todos los modelos de Gemini.\n\n"
                                 "Se renueva cada día: volvé a elegir el mismo archivo mañana\n"
                                 "y el programa sigue desde donde quedó.")
            hora = datetime.fromtimestamp(hasta).strftime("%H:%M")
            esperar(max(1, hasta - time.time()),
                    "Se usó todo el cupo gratuito de hoy en todos los modelos.\n"
                    f"Lo traducido ya está guardado. Sigue solo a las {hora} (falta {{s}}).\n"
                    "Dejá la computadora encendida, o cancelá y seguí otro día.",
                    avisar, cancelado)
            continue

        clave, modelo = combo
        try:
            resp = prov.cliente(clave).models.generate_content(
                model=modelo, contents=prompt, config=prov.config_pedido(modelo))
            prov.rechazo(combo, False)
            fallos.pop(combo, None)
            esperas_minuto.pop(combo, None)
            motivo = ""
            try:
                motivo = str(resp.candidates[0].finish_reason or "")
            except Exception:
                pass
            texto = None
            try:
                texto = resp.text
            except Exception:
                pass
            return (texto or ""), motivo, modelo

        except errors.APIError as e:
            codigo = codigo_de(e)
            texto_e = str(e)
            log.warning("%s → %s %s", modelo, codigo, texto_e[:300])
            if codigo == 429:
                if es_limite_diario(e) or "spend" in texto_e.lower():
                    prov.marcar(combo, "agotado")
                    continue
                n = esperas_minuto.get(combo, 0) + 1
                esperas_minuto[combo] = n
                if n > ESPERAS_MINUTO_ANTES_DE_CAMBIAR:
                    prov.marcar(combo, "pausa", 120)
                    esperas_minuto.pop(combo, None)
                    continue
                esperar(segundos_sugeridos(e, 30),
                        "Límite de pedidos por minuto de Gemini.\nSigue en {s}…", avisar, cancelado)
                continue
            if es_clave_invalida(e) or codigo == 403:
                prov.marcar(combo, "clave_invalida")
                continue
            if codigo == 404:
                prov.marcar(combo, "muerto")
                continue
            if codigo == 400:
                bajo = texto_e.lower()
                if "think" in bajo and modelo not in prov.sin_razonamiento:
                    prov.sin_razonamiento.add(modelo)
                    continue
                if "temperature" in bajo and modelo not in prov.sin_temperatura:
                    prov.sin_temperatura.add(modelo)
                    continue
                if prov.rechazo(combo, True):
                    prov.marcar(combo, "muerto")
                    continue
                raise PedidoRechazado(texto_e)
            if codigo is not None and 400 <= codigo < 500:
                prov.marcar(combo, "pausa")
                continue
            error = e                     # 500, 503, 504…
        except (Cancelado, ErrorFatal):
            raise
        except Exception as e:
            log.warning("%s → %s: %s", modelo, type(e).__name__, str(e)[:300])
            if es_error_de_red(e) and not hay_internet():
                esperar(30, "Se cortó la conexión a internet.\n"
                            "Cuando vuelva, el programa sigue solo (reintento en {s}).",
                        avisar, cancelado)
                continue
            error = e

        # Servidor ocupado, error interno o respuesta que tardó demasiado
        n = fallos.get(combo, 0) + 1
        fallos[combo] = n
        if n >= FALLOS_ANTES_DE_CAMBIAR:
            prov.marcar(combo, "pausa")
            fallos.pop(combo, None)
            continue
        esperar(5 * 2 ** (n - 1),
                "Gemini no respondió (servidor ocupado).\nReintentando en {s}…",
                avisar, cancelado)


PROMPT = """Eres un traductor experto en literatura ajedrecística.
Traduce al {idioma} cada uno de los textos de la lista JSON de abajo. Son comentarios de un curso de ajedrez.

Reglas:
- Devuelve SOLO una lista JSON con exactamente {n} textos, en el mismo orden.
- Conserva sin cambios la notación de jugadas (ej.: 12.Nf3, Bxe5+, O-O, 1-0), las casillas, los símbolos (!, ?, +, #, =) y los nombres propios.
- La notación va SIEMPRE con las letras originales en inglés (K, Q, R, B, N): nunca las conviertas a otro idioma (por ejemplo, Nf3 no pasa a ser Cf3).
- Los títulos entre corchetes, como [Pawn Structure], se traducen pero conservan los corchetes.
- Traduce siempre igual los términos que se repiten (nombres de planes, de variantes y de conceptos), usando la terminología ajedrecística habitual en {idioma}.
- Conserva el formato: saltos de línea, viñetas y marcas Markdown.
- Si un texto ya está en {idioma}, devuélvelo igual.

Textos:
{textos}"""


def traducir_lote(prov, idioma, lote, avisar, cancelado, profundidad=0):
    """Traduce una lista de (indice, texto). Devuelve una traducción o None por cada texto."""
    textos = [t for _, t in lote]
    prompt = PROMPT.format(idioma=idioma, n=len(textos),
                           textos=json.dumps(textos, ensure_ascii=False, indent=1))
    usados = set()
    for intento in range(2):
        if cancelado():
            raise Cancelado()
        try:
            # En el segundo intento se prefiere OTRO modelo (por si este se niega o se confunde)
            bruto, motivo, modelo = llamar_ia(prov, prompt, avisar, cancelado,
                                              evitar=usados if intento else None)
        except PedidoRechazado:
            break
        usados.add(modelo)
        if "MAX_TOKENS" in motivo:
            avisar("La respuesta fue demasiado larga; dividiendo el bloque…")
            break
        try:
            datos = json.loads(bruto)
        except (json.JSONDecodeError, TypeError):
            continue
        if (isinstance(datos, list) and len(datos) == len(textos)
                and all(isinstance(x, str) for x in datos)):
            return [d if d.strip() else None for d in datos]

    if len(lote) == 1:
        log.warning("No se pudo traducir un comentario: %r", textos[0][:120])
        return [None]
    mitad = len(lote) // 2
    return (traducir_lote(prov, idioma, lote[:mitad], avisar, cancelado, profundidad + 1)
            + traducir_lote(prov, idioma, lote[mitad:], avisar, cancelado, profundidad + 1))


# ======================================================================
#  Progreso guardado (para poder seguir si se corta)
# ======================================================================
def ruta_progreso(path_out):
    return path_out + ".progreso.json"


def cargar_progreso(path_out, idioma):
    try:
        with open(ruta_progreso(path_out), "r", encoding="utf-8") as f:
            datos = json.load(f)
        if datos.get("idioma") == idioma and isinstance(datos.get("traducciones"), dict):
            return {k: v for k, v in datos["traducciones"].items() if isinstance(v, str)}
    except Exception:
        pass
    return {}


def guardar_progreso(path_out, idioma, hechas):
    ruta = ruta_progreso(path_out)
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"version": VERSION, "idioma": idioma, "traducciones": hechas},
                  f, ensure_ascii=False)
    os.replace(tmp, ruta)


def borrar_progreso(path_out):
    try:
        os.remove(ruta_progreso(path_out))
    except OSError:
        pass


def escribir_pgn(path_out, texto, rangos, traduccion_de):
    partes, pos = [], 0
    for k, (a, b) in enumerate(rangos):
        partes.append(texto[pos:a])
        original = texto[a:b]
        trad = traduccion_de(k)
        partes.append(reconstruir(original, trad) if trad is not None else original)
        pos = b
    partes.append(texto[pos:])
    tmp = path_out + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write("".join(partes))
    os.replace(tmp, path_out)


# ======================================================================
#  Traducción del archivo completo
# ======================================================================
class Interrumpido(Exception):
    def __init__(self, causa, hechos, total, path_out):
        super().__init__(str(causa))
        self.causa = causa
        self.hechos = hechos
        self.total = total
        self.path_out = path_out


def traducir_pgn(path_in, path_out, idioma, claves, modelo,
                 avisar=lambda m, v=None: None, cancelado=lambda: False,
                 esperar_cupo=True):
    claves = [limpiar_clave(c) for c in (claves if isinstance(claves, list) else [claves])]
    claves = [c for c in claves if c]
    if not claves:
        raise ErrorFatal("Falta la clave de Gemini.")

    avisar("Leyendo el archivo…", 2)
    texto, codificacion = leer_pgn(path_in)
    rangos = encontrar_comentarios(texto)

    textos_por_k = {}
    for k, (a, b) in enumerate(rangos):
        _, t = separar_comandos(texto[a:b])
        t = html.unescape(t).strip()
        if RE_TIENE_LETRAS.search(t):
            textos_por_k[k] = t
    if not textos_por_k:
        raise ErrorFatal("El archivo no tiene comentarios { … } con texto para traducir.")

    unicos = list(dict.fromkeys(textos_por_k.values()))
    hechas = cargar_progreso(path_out, idioma)
    conjunto = set(unicos)
    hechas = {t: v for t, v in hechas.items() if t in conjunto}
    pendientes = [t for t in unicos if t not in hechas]
    continuado = len(pendientes) < len(unicos)
    total_chars = sum(len(t) for t in unicos) or 1
    log.info("Archivo %s: %d comentarios, %d únicos, %d pendientes",
             os.path.basename(path_in), len(textos_por_k), len(unicos), len(pendientes))

    def traduccion_de(k):
        t = textos_por_k.get(k)
        return hechas.get(t) if t is not None else None

    def contar_hechos():
        return sum(1 for t in textos_por_k.values() if t in hechas)

    lotes = armar_lotes([(i, t) for i, t in enumerate(pendientes)])
    total_lotes = len(lotes)
    fallidos_unicos = set()

    if lotes:
        prov = Proveedor(claves, modelo, esperar_cupo)
        try:
            prov.preparar(lambda m, v=None: avisar(m, 3), cancelado)
        except (Cancelado, ErrorFatal) as e:
            raise Interrumpido(e, contar_hechos(), len(textos_por_k), path_out)

        detener = threading.Event()

        def parar():
            return detener.is_set() or cancelado()

        cola_lotes = queue.Queue()
        for n, lote in enumerate(lotes, 1):
            cola_lotes.put((n, lote))
        resultados = queue.Queue()
        detalle = {"texto": ""}

        def trabajador():
            while not parar():
                try:
                    n, lote = cola_lotes.get_nowait()
                except queue.Empty:
                    return
                aviso = lambda m, v=None: detalle.__setitem__("texto", m)
                try:
                    res = traducir_lote(prov, idioma, lote, aviso, parar)
                    resultados.put((lote, res, None))
                except Exception as e:
                    if not isinstance(e, (Cancelado, ErrorFatal)):
                        log.exception("Error inesperado en un bloque")
                    resultados.put((lote, None, e))
                    return

        hilos = [threading.Thread(target=trabajador, daemon=True)
                 for _ in range(min(PEDIDOS_SIMULTANEOS, total_lotes))]
        for h in hilos:
            h.start()

        inicio = time.time()
        chars_previos = total_chars - sum(len(t) for t in pendientes)
        chars_nuevos = 0
        terminados = 0
        error = None

        while terminados < total_lotes:
            if cancelado() and error is None:
                error = Cancelado()
            if error is not None:
                break
            transcurrido = time.time() - inicio
            hecho = (chars_previos + chars_nuevos) / total_chars
            linea = f"Avance: {int(hecho * 100)} %  ·  bloques {terminados} de {total_lotes}"
            if chars_previos:
                linea += " (continuando)"
            tiempos = f"Transcurrido: {formato_tiempo(transcurrido)}"
            if chars_nuevos:
                velocidad = chars_nuevos / max(transcurrido, 1)
                falta = (total_chars - chars_previos - chars_nuevos) / velocidad
                tiempos += f"  ·  falta aprox.: {formato_tiempo(falta)}"
            modelo_actual = prov.describir_ultimo()
            msg = f"{linea}\n{tiempos}"
            if modelo_actual:
                msg += f"\nModelo: {modelo_actual}"
            if detalle["texto"]:
                msg += "\n" + detalle["texto"]
            avisar(msg, 5 + hecho * 90)

            try:
                lote, res, exc = resultados.get(timeout=0.5)
            except queue.Empty:
                if not any(h.is_alive() for h in hilos) and resultados.empty():
                    break
                continue

            if exc is not None:
                error = exc
                continue
            terminados += 1
            detalle["texto"] = ""
            for (_, t), trad in zip(lote, res):
                if trad is None:
                    fallidos_unicos.add(t)
                else:
                    hechas[t] = trad
                    chars_nuevos += len(t)
            guardar_progreso(path_out, idioma, hechas)

        detener.set()
        # Los bloques que llegaron a terminar justo antes de cortar también se guardan
        while True:
            try:
                lote, res, exc = resultados.get_nowait()
            except queue.Empty:
                break
            if exc is None and res is not None:
                for (_, t), trad in zip(lote, res):
                    if trad is not None:
                        hechas[t] = trad

        if error is not None or terminados < total_lotes:
            hechos = contar_hechos()
            if hechos:
                guardar_progreso(path_out, idioma, hechas)
                escribir_pgn(path_out, texto, rangos, traduccion_de)
            if isinstance(error, (Cancelado, ErrorFatal)):
                causa = error
            elif error is None:
                causa = ErrorFatal("La traducción se detuvo sin terminar todos los bloques.")
            else:
                causa = ErrorFatal(f"Ocurrió un error inesperado:\n{error}")
            raise Interrumpido(causa, hechos, len(textos_por_k), path_out)

    avisar("Guardando el archivo…", 97)
    escribir_pgn(path_out, texto, rangos, traduccion_de)
    fallidos = sum(1 for t in textos_por_k.values() if t in fallidos_unicos)
    if fallidos:
        guardar_progreso(path_out, idioma, hechas)
    else:
        borrar_progreso(path_out)
    log.info("Terminado: %d comentarios, %d sin traducir", len(textos_por_k), fallidos)
    avisar("Listo", 100)
    return {"comentarios": len(textos_por_k), "fallidos": fallidos,
            "codificacion": codificacion, "continuado": continuado}


# ======================================================================
#  Interfaz gráfica
# ======================================================================
FUENTE = "Segoe UI" if sys.platform == "win32" else "Helvetica"
VERDE = "#2e7d32"


def poner_icono(ventana):
    try:
        ventana.iconbitmap(recurso("icono.ico"))
    except Exception:
        pass


def centrar(ventana, padre=None):
    ventana.update_idletasks()
    w, h = ventana.winfo_width(), ventana.winfo_height()
    if padre is not None and padre.winfo_viewable():
        x = padre.winfo_rootx() + (padre.winfo_width() - w) // 2
        y = padre.winfo_rooty() + (padre.winfo_height() - h) // 3
    else:
        x = (ventana.winfo_screenwidth() - w) // 2
        y = (ventana.winfo_screenheight() - h) // 3
    ventana.geometry(f"+{max(x, 0)}+{max(y, 0)}")


def probar_clave(clave):
    """Devuelve (ok, mensaje). Pide la lista de modelos, que no gasta cupo."""
    try:
        lista = modelos_de_texto(genai.Client(api_key=clave,
                                              http_options=types.HttpOptions(timeout=30000)))
        if not lista:
            return False, "La clave funciona, pero no tiene modelos de texto habilitados."
        return True, f"¡La clave funciona! ({len(lista)} modelos disponibles)"
    except errors.APIError as e:
        if es_clave_invalida(e) or codigo_de(e) in (400, 401, 403):
            return False, ("Google dice que la clave no es válida.\n"
                           "Fijate de haberla copiado completa (empieza con «AIza»).")
        return False, f"Google respondió con un error ({codigo_de(e)}). Probá de nuevo en un rato."
    except Exception as e:
        if not hay_internet():
            return False, "No hay conexión a internet. Revisá el wifi o el cable."
        return False, f"No se pudo comprobar la clave:\n{e}"


class AsistenteClave(tk.Toplevel):
    """Guía paso a paso para conseguir, pegar y probar la clave de Gemini."""

    def __init__(self, app, primera_vez):
        super().__init__(app.root)
        self.app = app
        self.resultado = None
        self.title("Configurar la clave de Gemini")
        self.resizable(False, False)
        poner_icono(self)
        self.transient(app.root)

        cuerpo = tk.Frame(self, padx=22, pady=16)
        cuerpo.pack(fill="both")
        titulo = "¡Bienvenido!" if primera_vez else "Clave de Gemini"
        tk.Label(cuerpo, text=titulo, font=(FUENTE, 14, "bold")).pack(anchor="w")
        tk.Label(cuerpo, justify="left", wraplength=440, font=(FUENTE, 10),
                 text="Para traducir, el programa usa la inteligencia artificial de Google "
                      "(Gemini). Necesita una «clave» gratuita, que se saca una sola vez "
                      "con tu cuenta de Google (la misma de Gmail).").pack(anchor="w", pady=(4, 12))

        tk.Label(cuerpo, text="Paso 1", font=(FUENTE, 10, "bold")).pack(anchor="w")
        tk.Label(cuerpo, justify="left", wraplength=440, font=(FUENTE, 10),
                 text="Tocá el botón. Se abre la página de Google: iniciá sesión si te lo pide, "
                      "aceptá las condiciones y tocá «Create API key» (Crear clave de API).").pack(anchor="w")
        tk.Button(cuerpo, text="🌐  Abrir la página de Google", font=(FUENTE, 10),
                  command=lambda: webbrowser.open(URL_CLAVE)).pack(anchor="w", pady=(4, 12))

        tk.Label(cuerpo, text="Paso 2", font=(FUENTE, 10, "bold")).pack(anchor="w")
        tk.Label(cuerpo, justify="left", wraplength=440, font=(FUENTE, 10),
                 text="Copiá la clave que muestra Google (un texto largo que empieza con «AIza») "
                      "y tocá «Pegar».").pack(anchor="w")
        fila = tk.Frame(cuerpo)
        fila.pack(anchor="w", pady=(4, 12), fill="x")
        self.entrada = tk.Entry(fila, width=44, font=(FUENTE, 10))
        self.entrada.pack(side="left", ipady=3)
        self.entrada.insert(0, app.config.get("api_key", ""))
        tk.Button(fila, text="📋 Pegar", command=self.pegar).pack(side="left", padx=6)

        tk.Label(cuerpo, text="Paso 3", font=(FUENTE, 10, "bold")).pack(anchor="w")
        self.var_acceso = tk.BooleanVar(value=primera_vez and getattr(sys, "frozen", False)
                                        and sys.platform == "win32")
        if getattr(sys, "frozen", False) and sys.platform == "win32":
            tk.Checkbutton(cuerpo, text="Crear un acceso directo en el escritorio",
                           variable=self.var_acceso, font=(FUENTE, 10)).pack(anchor="w")
        self.boton = tk.Button(cuerpo, text="✔  Probar y guardar", font=(FUENTE, 11, "bold"),
                               bg=VERDE, fg="white", padx=12, pady=4, command=self.probar)
        self.boton.pack(anchor="w", pady=(6, 4))
        self.estado = tk.Label(cuerpo, text="", justify="left", wraplength=440, font=(FUENTE, 10))
        self.estado.pack(anchor="w")
        tk.Label(cuerpo, justify="left", wraplength=440, fg="gray", font=(FUENTE, 8),
                 text="La clave queda guardada solo en esta computadora. "
                      "No la compartas: es como una contraseña.").pack(anchor="w", pady=(10, 0))

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        centrar(self, app.root)
        self.grab_set()
        self.entrada.focus_set()

    def pegar(self):
        try:
            texto = self.clipboard_get()
        except tk.TclError:
            texto = ""
        if texto:
            self.entrada.delete(0, "end")
            self.entrada.insert(0, limpiar_clave(texto))

    def probar(self):
        clave = limpiar_clave(self.entrada.get())
        self.entrada.delete(0, "end")
        self.entrada.insert(0, clave)
        if not clave:
            self.estado.config(text="Primero pegá la clave (Paso 2).", fg="#c62828")
            return
        if not clave.startswith("AIza"):
            if not messagebox.askyesno("¿Seguro?", "Las claves de Gemini suelen empezar con «AIza».\n"
                                                    "¿Querés probarla igual?", parent=self):
                return
        self.boton.config(state="disabled", text="Probando…")
        self.estado.config(text="Comprobando la clave con Google…", fg="black")
        res = {}
        threading.Thread(target=lambda: res.update(r=probar_clave(clave)), daemon=True).start()

        def revisar():
            if "r" not in res:
                self.after(200, revisar)
                return
            ok, mensaje = res["r"]
            self.boton.config(state="normal", text="✔  Probar y guardar")
            if ok:
                self.estado.config(text="✔ " + mensaje, fg=VERDE)
                self.app.config["api_key"] = clave
                guardar_config(self.app.config)
                if self.var_acceso.get():
                    crear_acceso_directo()
                self.resultado = clave
                self.after(900, self.destroy)
            else:
                self.estado.config(text="✖ " + mensaje, fg="#c62828")
        revisar()


class OpcionesAvanzadas(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title("Opciones avanzadas")
        self.resizable(False, False)
        poner_icono(self)
        self.transient(app.root)
        c = tk.Frame(self, padx=20, pady=14)
        c.pack(fill="both")

        tk.Label(c, text="Modelo de IA", font=(FUENTE, 10, "bold")).pack(anchor="w")
        tk.Label(c, wraplength=420, justify="left", font=(FUENTE, 9), fg="gray",
                 text="Con «Automático» el programa elige el mejor modelo disponible y, si uno "
                      "falla o se queda sin cupo, pasa solo al siguiente.").pack(anchor="w")
        fila = tk.Frame(c)
        fila.pack(anchor="w", pady=(4, 12))
        valores = [MODELO_AUTO] + (app.config.get("modelos") or [])
        self.combo = ttk.Combobox(fila, values=valores, width=34)
        self.combo.set(app.config.get("modelo") or MODELO_AUTO)
        self.combo.pack(side="left")
        tk.Button(fila, text="↻ Actualizar lista", command=self.actualizar).pack(side="left", padx=6)

        tk.Label(c, text="Claves adicionales (opcional)", font=(FUENTE, 10, "bold")).pack(anchor="w")
        tk.Label(c, wraplength=420, justify="left", font=(FUENTE, 9), fg="gray",
                 text="Una por línea. Sirven solo si son de OTRA cuenta de Google (o de otro "
                      "proyecto): cada una suma su propio cupo gratuito diario. Se usan cuando "
                      "la principal se queda sin cupo.").pack(anchor="w")
        self.extras = tk.Text(c, width=50, height=4, font=(FUENTE, 9))
        self.extras.pack(anchor="w", pady=(4, 12))
        self.extras.insert("1.0", "\n".join(app.config.get("claves_extra", [])))

        self.var_cupo = tk.BooleanVar(value=app.config.get("esperar_cupo", True))
        tk.Checkbutton(c, variable=self.var_cupo, font=(FUENTE, 10), justify="left",
                       text="Si se acaba el cupo gratuito del día, esperar a que se\n"
                            "renueve y seguir solo (en lugar de detenerse)").pack(anchor="w")
        self.var_susp = tk.BooleanVar(value=app.config.get("sin_suspension", True))
        tk.Checkbutton(c, variable=self.var_susp, font=(FUENTE, 10),
                       text="No dejar que la computadora se suspenda mientras traduce").pack(anchor="w")

        abajo = tk.Frame(c)
        abajo.pack(fill="x", pady=(14, 0))
        tk.Button(abajo, text="Ver registro de errores",
                  command=lambda: abrir_carpeta(ruta_registro())).pack(side="left")
        tk.Button(abajo, text="Guardar", bg=VERDE, fg="white", font=(FUENTE, 10, "bold"),
                  padx=14, command=self.guardar).pack(side="right")
        centrar(self, app.root)
        self.grab_set()

    def actualizar(self):
        clave = self.app.config.get("api_key", "")
        if not clave:
            messagebox.showinfo("Falta la clave", "Primero configurá la clave de Gemini.", parent=self)
            return
        self.config(cursor="watch")
        self.update()
        try:
            lista = modelos_de_texto(genai.Client(api_key=clave))
            self.app.config["modelos"] = lista
            self.combo["values"] = [MODELO_AUTO] + lista
            messagebox.showinfo("Modelos", f"Se encontraron {len(lista)} modelos.", parent=self)
        except Exception as e:
            messagebox.showerror("Error", f"No se pudo obtener la lista:\n{e}", parent=self)
        finally:
            self.config(cursor="")

    def guardar(self):
        extras = [limpiar_clave(x) for x in self.extras.get("1.0", "end").splitlines()]
        self.app.config.update({
            "modelo": self.combo.get().strip() or MODELO_AUTO,
            "claves_extra": [x for x in extras if x],
            "esperar_cupo": self.var_cupo.get(),
            "sin_suspension": self.var_susp.get(),
        })
        guardar_config(self.app.config)
        self.destroy()


class App:
    def __init__(self, root):
        self.root = root
        self.config = cargar_config()
        root.title(f"Traductor de PGN con IA  ·  v{VERSION}")
        root.resizable(False, False)
        poner_icono(root)

        c = tk.Frame(root, padx=26, pady=18)
        c.pack(fill="both")
        tk.Label(c, text="♞ Traductor de comentarios PGN", font=(FUENTE, 15, "bold")).pack()
        tk.Label(c, text="Traduce el texto de los cursos de ajedrez. Las jugadas no se tocan.",
                 font=(FUENTE, 9), fg="gray").pack(pady=(0, 14))

        marco = tk.LabelFrame(c, text=" Clave de Gemini ", font=(FUENTE, 9), padx=10, pady=6)
        marco.pack(fill="x")
        self.lbl_clave = tk.Label(marco, font=(FUENTE, 10))
        self.lbl_clave.pack(side="left")
        tk.Button(marco, text="Cambiar clave", command=lambda: self.abrir_asistente(False)).pack(side="right")

        fila = tk.Frame(c)
        fila.pack(fill="x", pady=(14, 4))
        tk.Label(fila, text="Traducir al:", font=(FUENTE, 10)).pack(side="left")
        nombres = [n for n, _ in IDIOMAS]
        self.combo_idioma = ttk.Combobox(fila, values=nombres, state="readonly", width=22)
        guardado = self.config.get("idioma", "Español")
        self.combo_idioma.set(guardado if guardado in nombres else "Español")
        self.combo_idioma.pack(side="left", padx=8)

        self.boton = tk.Button(c, text="📂  Elegir archivo PGN y traducir", command=self.iniciar,
                               bg=VERDE, fg="white", activebackground="#1b5e20",
                               activeforeground="white", font=(FUENTE, 12, "bold"),
                               padx=18, pady=8, cursor="hand2")
        self.boton.pack(pady=18)

        abajo = tk.Frame(c)
        abajo.pack(fill="x")
        tk.Button(abajo, text="Opciones avanzadas", relief="flat", fg="#1565c0", cursor="hand2",
                  command=lambda: OpcionesAvanzadas(self)).pack(side="left")
        tk.Button(abajo, text="¿Cómo se usa?", relief="flat", fg="#1565c0", cursor="hand2",
                  command=self.ayuda).pack(side="right")
        self.refrescar_clave()
        centrar(root)
        if not self.config.get("api_key"):
            root.after(300, lambda: self.abrir_asistente(True))

    def refrescar_clave(self):
        if self.config.get("api_key"):
            self.lbl_clave.config(text="✔ Configurada", fg=VERDE)
        else:
            self.lbl_clave.config(text="✖ Falta configurarla", fg="#c62828")

    def abrir_asistente(self, primera_vez):
        a = AsistenteClave(self, primera_vez)
        self.root.wait_window(a)
        self.refrescar_clave()
        return a.resultado

    def ayuda(self):
        messagebox.showinfo("Cómo se usa", (
            "1. Elegí el idioma al que querés traducir.\n"
            "2. Tocá «Elegir archivo PGN y traducir» y buscá tu archivo.\n"
            "3. Esperá: una ventana muestra el avance y el tiempo que falta.\n\n"
            "El resultado queda en la MISMA carpeta que el original, con el nombre\n"
            "terminado en «_traducido_es.pgn». El original no se modifica.\n\n"
            "Si se corta (internet, cupo del día, cerraste la ventana), no se pierde nada:\n"
            "volvé a elegir el mismo archivo y sigue desde donde quedó."), parent=self.root)

    def iniciar(self):
        if not self.config.get("api_key"):
            if not self.abrir_asistente(True):
                return
        self.config["idioma"] = self.combo_idioma.get()
        guardar_config(self.config)

        archivo = filedialog.askopenfilename(
            parent=self.root, title="Elegí el archivo PGN que querés traducir",
            filetypes=[("Archivos PGN", "*.pgn"), ("Archivos de texto", "*.txt"), ("Todos", "*.*")])
        if not archivo:
            return
        idioma = self.combo_idioma.get() or "Español"
        codigo = dict(IDIOMAS).get(idioma, "xx")
        base, _ = os.path.splitext(archivo)
        if re.search(r"_traducido_[a-z]{2}$", base):
            if not messagebox.askyesno(
                    "¿Es el archivo correcto?",
                    "Elegiste un archivo que ya parece traducido.\n\n"
                    "Para continuar una traducción cortada hay que elegir el archivo ORIGINAL.\n"
                    "¿Querés usar este de todos modos?", parent=self.root):
                return
        base = re.sub(r"(_traducido.*|_ia.*)$", "", base)
        salida = f"{base}_traducido_{codigo}.pgn"
        claves = [self.config.get("api_key", "")] + list(self.config.get("claves_extra", []))
        self.abrir_progreso(archivo, salida, idioma, claves, self.config.get("modelo") or MODELO_AUTO)

    def abrir_progreso(self, archivo, salida, idioma, claves, modelo):
        win = tk.Toplevel(self.root)
        win.title("Traduciendo…")
        win.resizable(False, False)
        win.transient(self.root)
        poner_icono(win)
        tk.Label(win, text=os.path.basename(archivo), font=(FUENTE, 10, "bold"),
                 wraplength=460).pack(padx=20, pady=(14, 4))
        etiqueta = tk.Label(win, text="Preparando…", width=62, height=6, justify="center",
                            font=(FUENTE, 9))
        etiqueta.pack(padx=20)
        barra = ttk.Progressbar(win, orient="horizontal", length=420, mode="determinate")
        barra.pack(padx=20, pady=8)
        tk.Label(win, text="Podés cancelar cuando quieras: lo traducido no se pierde.",
                 fg="gray", font=(FUENTE, 8)).pack()
        btn_cancelar = tk.Button(win, text="Cancelar", width=14)
        btn_cancelar.pack(pady=(6, 14))
        centrar(win, self.root)
        win.grab_set()
        self.boton.config(state="disabled")

        estado = {"mensaje": "Preparando…", "valor": 0, "resultado": None,
                  "error": None, "terminado": False, "cancelar": False}

        def cancelar():
            estado["cancelar"] = True
            btn_cancelar.config(state="disabled", text="Cancelando…")

        btn_cancelar.config(command=cancelar)
        win.protocol("WM_DELETE_WINDOW", cancelar)

        def avisar(mensaje, valor=None):
            estado["mensaje"] = mensaje
            if valor is not None:
                estado["valor"] = valor

        def trabajo():
            if self.config.get("sin_suspension", True):
                evitar_suspension(True)
            try:
                estado["resultado"] = traducir_pgn(
                    archivo, salida, idioma, claves, modelo, avisar, lambda: estado["cancelar"],
                    esperar_cupo=self.config.get("esperar_cupo", True))
            except Exception as e:
                if not isinstance(e, (Interrumpido, ErrorFatal, Cancelado)):
                    log.exception("Error inesperado")
                estado["error"] = e
            finally:
                evitar_suspension(False)
                estado["terminado"] = True

        def revisar():
            etiqueta.config(text=estado["mensaje"])
            barra["value"] = estado["valor"]
            if not estado["terminado"]:
                self.root.after(250, revisar)
                return
            win.grab_release()
            win.destroy()
            self.boton.config(state="normal")
            self.mostrar_resultado(estado, salida)

        threading.Thread(target=trabajo, daemon=True).start()
        self.root.after(250, revisar)

    def mostrar_resultado(self, estado, salida):
        error = estado["error"]
        if isinstance(error, Interrumpido):
            if error.hechos:
                avance = (f"Lo traducido hasta ahora ({error.hechos} de {error.total} comentarios) "
                          f"quedó guardado en:\n{error.path_out}\n\n"
                          "Para continuar, volvé a elegir el MISMO archivo original: "
                          "el programa sigue desde donde quedó.")
            else:
                avance = "Todavía no se había traducido ningún comentario."
            if isinstance(error.causa, Cancelado):
                messagebox.showinfo("Cancelado", "Traducción cancelada.\n\n" + avance, parent=self.root)
            else:
                messagebox.showerror("La traducción se detuvo", f"{error.causa}\n\n{avance}",
                                     parent=self.root)
        elif isinstance(error, Cancelado):
            messagebox.showinfo("Cancelado", "Traducción cancelada.", parent=self.root)
        elif isinstance(error, ErrorFatal):
            messagebox.showerror("No se pudo traducir", str(error), parent=self.root)
        elif error:
            messagebox.showerror("Error", f"Ocurrió un error inesperado:\n{error}\n\n"
                                          f"Detalles en: {ruta_registro()}", parent=self.root)
        else:
            r = estado["resultado"]
            texto = (f"¡Listo! El archivo traducido quedó en:\n{salida}\n\n"
                     f"Comentarios traducidos: {r['comentarios'] - r['fallidos']} de {r['comentarios']}")
            if r.get("continuado"):
                texto += "\n(Se continuó una traducción que había quedado a medias.)"
            if r["fallidos"]:
                texto += (f"\n\n⚠️ {r['fallidos']} comentario(s) quedaron en el idioma original. "
                          "Si volvés a elegir el mismo archivo, se reintentan solo esos.")
            if messagebox.askyesno("Traducción terminada", texto + "\n\n¿Abrir la carpeta del archivo?",
                                   parent=self.root):
                abrir_carpeta(salida)


def main():
    iniciar_registro()
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # letra nítida en pantallas grandes
        except Exception:
            pass
    root = tk.Tk()

    def error_no_previsto(tipo, valor, tb):
        log.error("Error no previsto:\n%s", "".join(traceback.format_exception(tipo, valor, tb)))
        messagebox.showerror("Error", f"Ocurrió un error inesperado:\n{valor}\n\n"
                                      f"Detalles en: {ruta_registro()}")
    root.report_callback_exception = error_no_previsto
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
