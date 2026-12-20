# ♞ Traductor de Comentarios PGN con IA (Gemini) — v3.0

Traduce automáticamente los comentarios de los cursos y partidas de ajedrez en formato PGN (el texto entre `{ ... }`) usando la inteligencia artificial de Google Gemini.

**Las jugadas nunca se modifican.** Solo se envía a la IA el texto de los comentarios; las jugadas, variantes, encabezados y comandos especiales (flechas `[%cal ...]`, relojes `[%clk ...]`, etc.) no salen del programa.

> 🌐 **También funciona en el navegador, sin instalar nada:** <https://dunhill69.github.io/traductor-pgn/>
> Cada persona usa su propia clave gratuita de Gemini y el archivo se procesa en su computadora.

---

## 👤 Para quien lo usa

No hace falta instalar nada. Es un solo archivo: `TraductorPGN.exe`.

### 1. Abrir el programa

1. Descomprimí el `.zip` (clic derecho → **Extraer todo**) en una carpeta, por ejemplo `Documentos\TraductorPGN`.
2. Hacé doble clic en **TraductorPGN.exe**.
3. La primera vez, Windows puede mostrar **"Windows protegió su PC"**. Es normal en programas sin firma digital: hacé clic en **"Más información"** y después en **"Ejecutar de todas formas"**.

### 2. Configurar la clave (solo la primera vez)

Se abre solo un asistente con 3 pasos:

1. **Abrir la página de Google**: iniciás sesión con tu cuenta de Gmail, aceptás las condiciones y tocás **"Create API key"** (Crear clave de API).
2. Copiás la clave (un texto largo que empieza con `AIza`) y tocás **Pegar**.
3. Tocás **Probar y guardar**. El programa comprueba con Google que funcione y la guarda. Si querés, también crea un acceso directo en el escritorio.

> 🔒 La clave es como una contraseña: no la compartas. Es gratuita.

### 3. Traducir

1. Elegí el idioma.
2. Tocá **Elegir archivo PGN y traducir** y buscá tu archivo.
3. Esperá: la ventana muestra el avance, el tiempo que falta y el modelo de IA que se está usando.
4. Al terminar, el programa ofrece abrir la carpeta. El archivo traducido queda **junto al original**, con el nombre `NombreDelCurso_traducido_es.pgn`. El original no se toca.

### ¿Y si algo falla?

El programa está hecho para **no rendirse solo**:

| Situación | Qué hace el programa |
|---|---|
| Un modelo de Gemini está saturado o no responde | Reintenta y, si sigue fallando, **pasa solo a otro modelo**. |
| Google retiró un modelo | Lo descarta y usa los que tu cuenta tenga disponibles. |
| Se cortó internet | **Espera a que vuelva** y sigue solo. |
| Se alcanzó el límite por minuto | Espera unos segundos y sigue. |
| Se acabó el cupo gratuito del día de un modelo | **Pasa a otro modelo**, que tiene su propio cupo. |
| Se acabó el cupo del día en **todos** los modelos | Muestra a qué hora se renueva (entre las 4 y las 5 de la mañana en Argentina) y **sigue solo** a esa hora. Dejá la PC encendida; el programa evita que se suspenda. |
| Cerraste la ventana o cancelaste | Lo traducido queda guardado. Volvé a elegir **el mismo archivo original** y sigue desde donde quedó. |

Lo único que el programa no puede resolver solo es una **clave inválida o borrada**: en ese caso avisa y hay que tocar **Cambiar clave**.

Si querés que nunca tenga que esperar al día siguiente, en **Opciones avanzadas** podés agregar claves de **otras cuentas de Google**: cada cuenta suma su propio cupo gratuito diario.

### Opciones avanzadas

- **Modelo de IA**: dejalo en *Automático*. Solo cambialo si sabés qué modelo querés.
- **Claves adicionales**: una por línea, de otras cuentas de Google.
- **Esperar la renovación del cupo**: activado, sigue solo al día siguiente; desactivado, se detiene y guarda.
- **No dejar que la PC se suspenda**: recomendado para cursos largos.
- **Ver registro de errores**: abre la carpeta con `registro.txt`. Si algo anda mal, ese archivo explica qué pasó.

### Dónde quedan los datos

En `%APPDATA%\TraductorPGN` (pegalo en la barra del Explorador de archivos): la configuración (`config.json`, con la clave) y el registro. Nada queda dentro del `.exe`, así que es seguro compartirlo.

---

## 🛠️ Para quien lo arma y lo comparte

Hay dos formas de obtener `TraductorPGN.exe`.

### Opción A — Que GitHub lo arme solo (recomendada, sirve desde Linux)

1. En GitHub creá un repositorio nuevo, por ejemplo `traductor-pgn` (público).
2. Subí **todos** los archivos de esta carpeta, **incluida la carpeta `.github`** (en Linux Mint está oculta: en el gestor de archivos se ve con **Ctrl+H**). Desde la web: **Add file → Upload files** y arrastrá todo.
3. GitHub arma el `.exe` en unos 3 minutos en una computadora Windows propia. Se ve en la pestaña **Actions**.
4. Cuando termina, en **Releases** aparece `TraductorPGN_windows.zip`, listo para descargar.

Ese enlace se puede compartir y siempre apunta a la última versión:

```
https://github.com/Dunhill69/traductor-pgn/releases/latest/download/TraductorPGN_windows.zip
```

Cada vez que se sube un cambio a `traductor_pgn.py`, GitHub vuelve a armar el `.exe` y actualiza la descarga.

### Opción B — En una PC con Windows

Doble clic en `crear_exe.bat`. Si falta Python, lo instala solo. Al terminar deja `TraductorPGN.exe` en la misma carpeta.

### Archivos

| Archivo | Para qué sirve |
|---|---|
| `traductor_pgn.py` | El programa. |
| `icono.ico` | Ícono del `.exe`. |
| `crear_exe.bat` | Arma el `.exe` en Windows (Opción B). |
| `.github/workflows/compilar.yml` | Instrucciones para que GitHub arme el `.exe` (Opción A). |
| `crear_icono.py` | Regenera el ícono si se borra. |
| `index.html` | La versión web (GitHub Pages). Es independiente del `.exe`: cambiarla no vuelve a compilarlo. |
| `LEEME.txt` | Instrucciones cortas para quien usa el programa; es lo único que va dentro del `.zip` junto al `.exe`. |

---

## Novedades de la v3.0

- Asistente de primera vez para conseguir, pegar y **probar** la clave, con acceso directo en el escritorio.
- Elige solo el modelo de Gemini entre los disponibles en tu cuenta y **cambia de modelo automáticamente** si uno falla, se satura, desaparece o se queda sin cupo.
- **Espera a que vuelva internet** y **espera a que se renueve el cupo diario**, en lugar de detenerse.
- Soporte para varias claves (de distintas cuentas de Google).
- Bloques más grandes (rinde mejor el cupo diario gratuito) y razonamiento de la IA apagado (respuestas más rápidas).
- Evita que la PC se suspenda durante la traducción.
- Registro de errores en `%APPDATA%\TraductorPGN\registro.txt`.
- Ventana principal más simple: el modelo y lo técnico pasaron a **Opciones avanzadas**.
