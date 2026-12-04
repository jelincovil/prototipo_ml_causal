# Imagen del prototipo: el bundle viaja (registro + artefactos), los datos no.
FROM python:3.13-slim
WORKDIR /app
# El servicio carga un CausalForestDML persistido y verifica su hash antes de usarlo.
RUN pip install --no-cache-dir \
    numpy==2.4.2 scipy==1.17.0 pandas==2.3.3 \
    econml==0.16.0 scikit-learn==1.6.1 joblib==1.6.0 \
    fastapi==0.135.3 uvicorn==0.44.0
COPY servicio.py servicio_core.py registro.py rutas.py sensibilidad.py modelo_causal.py healthcheck.py /app/
COPY artifacts /app/artifacts
RUN chmod -R a+rX /app
RUN useradd --create-home --uid 10001 app
USER app
EXPOSE 8000
ENV SIC_ESCENARIO=synthetic/twins SIC_VERSION_ESPERADA=v0001
HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=6 \
  CMD ["python", "/app/healthcheck.py"]
CMD ["uvicorn", "servicio:app", "--host", "0.0.0.0", "--port", "8000"]
