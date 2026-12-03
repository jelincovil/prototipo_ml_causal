# Imagen del prototipo: el bundle viaja (registro + artefactos), los datos no.
# La base va fijada por digest (no por etiqueta) para que el build sea reproducible:
# `3.13-slim` es una etiqueta móvil del índice multiarquitectura
# sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7.
# Los digests por plataforma del mismo índice son:
#   linux/amd64 sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d
#   linux/arm64 sha256:23b1477718ab33f0a4ce93553ba085a09ac7ea65171c7f4af028a9aca223ab5d
# Al actualizar el digest, actualiza también este comentario y los de plataforma.
ARG PYTHON_BASE=python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
FROM ${PYTHON_BASE}
WORKDIR /app
# El servicio consume JSON: no necesita DoWhy, pandas ni deserializar pickle/joblib.
RUN pip install --no-cache-dir numpy==2.4.2 scipy==1.17.0 fastapi==0.135.3 uvicorn==0.44.0
COPY servicio.py servicio_core.py registro.py rutas.py sensibilidad.py healthcheck.py /app/
COPY artifacts /app/artifacts
RUN chmod -R a+rX /app
RUN useradd --create-home --uid 10001 app
USER app
EXPOSE 8000
ENV SIC_ESCENARIO=synthetic/ihdp SIC_VERSION_ESPERADA=v0009
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=6 \
  CMD ["python", "/app/healthcheck.py"]
CMD ["uvicorn", "servicio:app", "--host", "0.0.0.0", "--port", "8000"]
