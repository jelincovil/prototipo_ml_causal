"""servicio.py — FastAPI del prototipo (envoltorio fino de servicio_core).

Arranque:  uvicorn servicio:app --port 8000
Humo:      python humo.py

Cada ruta entrega JSON por defecto y un informe legible con `?formato=texto`.
La raíz `/` sirve un formulario para proyectar heterogeneidad en un perfil.
"""
from __future__ import annotations

import html

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

import servicio_core as nucleo

app = FastAPI(title="Puente — prototipo causal local (semana 4)")

ESTILO = """
:root{color-scheme:light}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:980px;
     margin:0 auto;padding:2rem 1.2rem;color:#172033;background:#f8fbff;position:relative;overflow-x:hidden}
body:before{content:"";position:fixed;inset:0;z-index:-2;background:radial-gradient(circle at 10% 10%,#dbeafe 0,transparent 35%),#f8fbff}
.dag-bg{position:fixed;z-index:-1;right:-5rem;top:1rem;width:min(62vw,760px);height:360px;opacity:.16;pointer-events:none}
.shell{background:rgba(255,255,255,.88);border:1px solid #dbeafe;border-radius:22px;padding:1.4rem 1.6rem;box-shadow:0 18px 55px rgba(30,64,175,.10);backdrop-filter:blur(5px)}
h1{font-size:1.55rem;margin:0 0 .25rem;color:#172554}
p.sub{color:#52606d;margin-top:0;line-height:1.5}
.bad{background:#fff1f2;border-left:4px solid #e11d48;padding:.7rem 1rem;border-radius:8px;color:#881337}
fieldset{border:1px solid #bfdbfe;border-radius:14px;padding:1rem;margin-top:1rem;background:rgba(239,246,255,.62)}
legend{padding:0 .5rem;color:#1d4ed8;font-size:.9rem;font-weight:650}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:.65rem}
label{display:flex;flex-direction:column;font-size:.78rem;color:#334e68;gap:.25rem}
.rango{font-size:.68rem;color:#64748b}
input{font:inherit;padding:.4rem .5rem;border:1px solid #93c5fd;border-radius:8px;background:#fff}
button{margin-top:1rem;font:inherit;padding:.62rem 1.2rem;border:0;border-radius:10px;background:#2563eb;color:#fff;cursor:pointer;font-weight:650}
button:hover{background:#1d4ed8}
pre{background:#0f172a;color:#e2e8f0;padding:1rem;border-radius:12px;overflow-x:auto;font-size:.85rem;line-height:1.45}
a{color:#1d4ed8}
.nav{display:flex;gap:.8rem;flex-wrap:wrap;margin-top:1rem;font-size:.9rem}
.badge{display:inline-block;background:#dbeafe;color:#1e40af;border-radius:999px;padding:.25rem .65rem;font-size:.75rem;font-weight:650}
"""


def _responder(payload: dict, formato: str):
    if formato.lower() in ("texto", "txt", "plain"):
        return PlainTextResponse(nucleo.formatear(payload))
    return payload


@app.get("/", response_class=HTMLResponse)
def formulario() -> str:
    """Formulario para estimar heterogeneidad en un perfil (una covariable por campo)."""
    campos = nucleo.campos_formulario()
    aviso = "" if campos else (
        '<div class="bad">El champion no está disponible o no supera la verificación '
        'de integridad. El servicio se abstiene; consulta <a href="/salud">/salud</a>.</div>')
    controles = "\n".join(
        f'<label>{html.escape(nombre)}'
        f'<input name="{html.escape(nombre)}" type="number" step="any" '
        f'inputmode="decimal" value="{d["valor"]}" '
        f'min="{d["min"]}" max="{d["max"]}" '
        f'title="rango de entrenamiento: {d["min"]:.3f} a {d["max"]:.3f}" required>'
        f'<span class="rango">{d["min"]:.2f} … {d["max"]:.2f}</span></label>'
        for nombre, d in campos.items())
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<title>CATE — prototipo causal</title><style>{ESTILO}</style></head><body>
<svg class="dag-bg" viewBox="0 0 760 360" aria-hidden="true">
  <g fill="none" stroke="#2563eb" stroke-width="2">
    <path d="M70 95 C190 25,250 45,350 115"/><path d="M70 250 C190 315,255 285,350 205"/>
    <path d="M390 160 C475 90,535 90,650 145"/><path d="M390 180 C485 250,555 255,650 190"/>
  </g>
  <g fill="#bfdbfe" stroke="#2563eb" stroke-width="2">
    <circle cx="65" cy="95" r="30"/><circle cx="65" cy="250" r="30"/><circle cx="370" cy="160" r="34"/><circle cx="680" cy="168" r="36"/>
  </g>
  <g fill="#1e3a8a" font-size="15" text-anchor="middle"><text x="65" y="100">X</text><text x="65" y="255">U</text><text x="370" y="165">T</text><text x="680" y="173">Y</text></g>
</svg>
<div class="shell"><span class="badge">CausalForestDML · GroupKFold · CATE</span>
<h1>Heterogeneidad causal estimada</h1>
<p class="sub">Introduce un perfil dentro del soporte de entrenamiento. El bosque devuelve un
<strong>CATE condicional estimado</strong>, no un efecto contrafactual individual realizado.
Fuera del soporte o con una puerta inválida, el servicio se abstiene.</p>
{aviso}
<form action="/calcular" method="get">
  <fieldset><legend>{len(campos)} covariables pretratamiento</legend>
    <div class="grid">{controles}</div>
  </fieldset>
  <button type="submit">Estimar CATE</button>
</form>
<div class="nav"><a href="/docs">API</a> · <a href="/salud">salud</a> ·
<a href="/efecto?formato=texto">ATE poblacional</a> · <code>POST /cate</code></div>
</div></body></html>"""


@app.get("/calcular", response_class=HTMLResponse)
def calcular(request: Request) -> str:
    """Recibe el formulario y devuelve el informe del perfil."""
    campos = nucleo.campos_formulario()
    faltan = [c for c in campos if c not in request.query_params]
    if faltan:
        cuerpo = (f'<div class="bad">Faltan covariables: {html.escape(", ".join(faltan))}</div>')
    else:
        try:
            perfil = {c: float(request.query_params[c]) for c in campos}
        except ValueError:
            cuerpo = '<div class="bad">Algún valor no es numérico.</div>'
        else:
            payload = nucleo.heterogeneidad(perfil)
            cuerpo = f"<pre>{html.escape(nucleo.formatear(payload))}</pre>"
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<title>Resultado CATE — prototipo causal</title><style>{ESTILO}</style></head><body>
<div class="shell"><span class="badge">Resultado del bosque causal</span><h1>CATE estimado</h1>
{cuerpo}
<p class="sub"><a href="/">&larr; otro perfil</a> · <a href="/docs">/docs</a></p></div>
</body></html>"""


@app.get("/salud")
def salud() -> dict:
    return nucleo.salud()


@app.get("/efecto")
def efecto(formato: str = Query("json", description="json | texto")):
    """Efecto poblacional (ATE) con su IC, o su versión legible."""
    return _responder(nucleo.efecto(), formato)


@app.post("/consulta")
def consulta(perfil: dict, formato: str = Query("json", description="json | texto")):
    """Perfil: {age, educ, black, hispan, married, nodegree, re74, re75}."""
    return _responder(nucleo.consulta(perfil), formato)


@app.post("/cate")
def cate(perfil: dict, formato: str = Query("json", description="json | texto")):
    """CATE condicional estimado por el bosque causal."""
    return _responder(nucleo.cate(perfil), formato)


@app.post("/heterogeneidad")
def heterogeneidad(perfil: dict,
                   formato: str = Query("json", description="json | texto")):
    """Alias compatible de /cate con advertencias explícitas."""
    return _responder(nucleo.heterogeneidad(perfil), formato)


@app.post("/efecto_individual", deprecated=True)
def efecto_individual(perfil: dict,
                      formato: str = Query("json", description="json | texto")):
    """Alias deprecado de /cate; no devuelve un efecto individual realizado."""
    return _responder(nucleo.efecto_individual(perfil), formato)
