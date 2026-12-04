# CausalForestDML para Twins

## Alcance

El escenario `synthetic/twins` usa `econml==0.16.0` y
`CausalForestDML` para estimar:

- **ATE:** media de los CATE predichos en la población de train.
- **CATE:** `E[Y(1)-Y(0)|X=x]` condicional a las covariables del perfil.

El tratamiento operativo es `is_heavier`: `1` para el gemelo de mayor peso y
`0` para el de menor peso. El resultado es `mortality`, mortalidad durante el
primer año.

Esto sigue el benchmark publicado de Twins/DoWhy. No convierte el tratamiento
en una intervención aleatoria ni resuelve la confusión no observada.

## Dependencias y ejecución

El entorno validado es:

```bash
mamba activate causal_ai_env
```

El flujo reproducible es:

```bash
SIC_ESCENARIO=synthetic/twins python preparar_twins.py
SIC_ESCENARIO=synthetic/twins python datos.py
SIC_ESCENARIO=synthetic/twins python estimacion.py
SIC_ESCENARIO=synthetic/twins python registro.py
SIC_ESCENARIO=synthetic/twins python monitor.py
SIC_ESCENARIO=synthetic/twins python humo.py
SIC_ESCENARIO=synthetic/twins python pruebas_estimacion.py
```

También puede ejecutarse sin activar el entorno:

```bash
SIC_ESCENARIO=synthetic/twins \
  mamba run -p /home/enrique/.local/share/mamba/envs/causal_ai_env \
  python estimacion.py
```

## Cross-fitting y pares

`pair_id` no entra en `X`. Se usa solamente para:

- dividir los folds con `GroupKFold`;
- comprobar que los gemelos no se separan entre train y test de un fold;
- hacer bootstrap agrupado;
- preservar pares completos en las ventanas del monitor.

La transformación produce dos filas por par. El bosque se entrena con 5 folds
agrupados y 200 árboles honestos.

## Artefactos

La estimación crea:

```text
artifacts/estimacion.json
artifacts/sensibilidad.json
artifacts/placebo.json
artifacts/modelo_causal.pkl
```

El registro copia el bosque a:

```text
artifacts/registro/vNNNN/modelo_causal.pkl
```

`manifest.json` contiene el hash SHA-256 del pickle, el orden de features, el
tipo de modelo, el escenario y la columna de grupos. El servicio verifica el
hash antes de deserializar el modelo.

Los pickle no deben cargarse desde rutas proporcionadas por usuarios: la
deserialización puede ejecutar código. El servicio solo carga el archivo del
champion después de verificar su manifest.

## API

- `GET /efecto`: ATE del bosque.
- `POST /cate`: CATE e intervalo para un perfil dentro del soporte.
- `POST /heterogeneidad`: alias compatible de `/cate`, con advertencias.
- `POST /consulta`: alias de consulta CATE.
- `POST /efecto_individual`: alias deprecado; la salida no es un efecto
  contrafactual individual realizado.
- `GET /salud`: disponibilidad del pickle, hash, tipo de modelo, monitor y
  estado de la puerta.

Una consulta fuera de los rangos de entrenamiento se abstiene y no devuelve
`cate` ni `efecto`.

## Sensibilidad y monitor

Se sustituyeron las métricas principales anteriores por:

- solapamiento de propensiones;
- distribución y cuantiles de CATE;
- importancia de variables del bosque;
- bootstrap agrupado por `pair_id`;
- cotas de Manski con resultado binario acotado en `[0, 1]`;
- sensibilidad tipo Rosenbaum para el signo de diferencias pareadas;
- placebo por intercambio dentro de cada par;
- PSI de covariables y CATE.

Manski y Rosenbaum no identifican un efecto causal puntual. En particular,
`is_heavier` se construye con el peso observado, por lo que la interpretación
de Rosenbaum como asignación pareada hipotética debe considerarse una
sensibilidad, no una propiedad garantizada del diseño.

## Limitaciones de CATE

`CausalForestDML.effect(X)` estima heterogeneidad condicional del modelo; no
estima el efecto realizado de un individuo específico. Sus intervalos son
condicionales al modelo, sus nuisance learners, el soporte y los supuestos de
identificación.

El dataset conserva causas latentes plausibles —genética fetal, función o
reparto placentario y salud fetal—. Por ello, el nuevo estimador no debe
publicarse como un efecto causal identificado hasta aprobar un DAG y un
conjunto de ajuste compatible con los datos.
