# Plan inicial de adaptación al dataset Twins

**Estado:** planificación; todavía no se han cambiado el pipeline, los estimadores ni los artefactos del proyecto.

## 1. Qué hay en `twins/`

La carpeta contiene tres CSV con **71 345 filas de pares** cada uno:

- `twin_pairs_X_3years_samesex.csv`: covariables maternas, paternas, del parto y de los bebés.
- `twin_pairs_T_3years_samesex.csv`: pesos al nacer (`dbirwt_0`, `dbirwt_1`), en gramos.
- `twin_pairs_Y_3years_samesex.csv`: mortalidad (`mort_0`, `mort_1`).
- `0` denota al gemelo de menor peso y `1` al de mayor peso; se excluyeron pares con pesos idénticos. Son pares del mismo sexo.

El README del dataset atribuye los registros a nacimientos de EE. UU. de 1989–1991 y cita datos vinculados de NBER. Por tanto, aunque la ruta esté bajo `datasets/synthetic/`, **no se debe describir Twins como datos sintéticos**: es un dataset observacional derivado de registros históricos. También se observan columnas de índice sin nombre y campos `Unnamed`; hay que identificarlos y tratarlos explícitamente, no asumir que son covariables.

## 2. Pregunta causal propuesta, sujeta a aprobación

Como punto de partida, evaluar la relación causal entre **bajo peso al nacer** y mortalidad infantil en la población representada por estos pares. Una operacionalización posible es tratamiento `low_birthweight = (peso < 2500 g)` y resultado de mortalidad (`mort`). El estimando, si se justifica la interpretación causal, sería una diferencia de riesgo promedio por bebé entre bajo peso y peso no bajo.

Este estimando **no debe darse por aprobado automáticamente**: el peso al nacer no es una intervención simple y bien definida, y la comparación observacional puede tener confusión residual. Antes de implementar, confirmar si se quiere ese umbral/estimando o estudiar el peso como exposición continua. Declarar de antemano población, unidad, horizonte de mortalidad y límites de interpretación.

## 3. Decisiones de diseño antes de codificar

1. **Unidad y estructura:** transformar cada fila pareada en dos filas por bebé, conservando `pair_id` y lado (`0`/`1`). No perder que los bebés comparten familia y entorno.
2. **Emparejamiento y evaluación:** hacer particiones por `pair_id`, nunca por bebé, para impedir que un gemelo aparezca en entrenamiento y el otro en validación/prueba. Evaluar inferencia y errores estándar que respeten la dependencia dentro del par; el pipeline actual no debe suponerse válido para observaciones independientes.
3. **Construcción de exposición:** calcular peso y tratamiento a partir de `T`; fijar y documentar umbral, unidades, tratamiento de valores inválidos y distribución de tratados/controles. No usar el orden `0`/`1` como sustituto automático del tratamiento: solo identifica al más ligero/pesado.
4. **Unión y calidad:** los tres CSV no muestran una clave común explícita para las tablas de `T` y `Y`; verificar que el orden de filas representa los mismos pares antes de unirlas con `X`. Validar número de filas, columnas, valores faltantes/códigos, pesos, resultados binarios e identificadores. Crear `pair_id` estable y guardar hashes de las fuentes.
5. **Covariables:** usar únicamente variables justificables como pretratamiento. Excluir índices e identificadores de bebé (`infant_id_*`) del ajuste; revisar individualmente variables de parto/gestación y variables redundantes o posteriores a la exposición. Mantener los campos de par como agrupación, no como predictores sin justificación.
6. **Identificación:** redactar un DAG/argumento de ajuste específico para Twins y distinguir supuestos no comprobables de diagnósticos observables. No heredar las afirmaciones, cortes de heterogeneidad ni reglas de `jobs`/`ihdp`.

## 4. Fases de adaptación

### Fase A — Perfilado y contrato de datos

- Documentar fuente, licencia/atribución, unidad de cada CSV, codificaciones y significado de columnas.
- Crear un perfil reproducible de filas, tipos, faltantes, rangos y correspondencia de filas entre archivos.
- Especificar la transformación pareado-a-individual y las invariantes que debe cumplir.
- **Salida:** contrato de datos versionado y decisión aprobada sobre exposición y estimando.

### Fase B — Preparación del escenario

- Añadir `synthetic/twins` como escenario seleccionable sin afectar `jobs` ni `ihdp`.
- Generar un dataset observado canónico con campos explícitos (`pair_id`, lado, tratamiento, resultado y covariables aprobadas) y particiones agrupadas por par.
- Añadir metadatos, hashes y documentación de identificación; no añadir una “verdad” artificial ni llamar sintético al dataset.
- **Salida:** carga determinista, esquema validado y splits sin fuga entre gemelos.

### Fase C — Estimación e inferencia

- Comprobar si la estimación binaria existente puede reutilizarse tras introducir agrupación por par; adaptar el cálculo de incertidumbre si no.
- Establecer estimador de referencia, AIPW compatible con el resultado binario y diagnósticos de solapamiento/balance apropiados.
- Evaluar separación por pares, tamaños efectivos, sensibilidad y casos de abstención. No presentar resultados como causales si fallan supuestos esenciales.
- **Salida:** informe reproducible con estimación, incertidumbre, diagnósticos y límites.

### Fase D — Integración del producto

- Revisar el esquema, selección de escenario, tarjeta/artefactos, API, monitor y textos de interfaz para evitar etiquetas o unidades heredadas de otros datasets.
- Revisar si los contratos del servicio y las reglas de monitorización tienen sentido para resultado binario y datos pareados; ajustar pruebas y documentación.
- Añadir pruebas de esquema, orden/unión, ausencia de fuga por par, estimación, errores y compatibilidad de los escenarios existentes.
- **Salida:** pruebas y humo aprobados para Twins, con `jobs`/`ihdp` sin regresiones.

## 5. Criterios mínimos de aceptación

- El número de pares y bebés transformados coincide con las fuentes y los tres CSV quedan alineados de forma demostrable.
- Ningún `pair_id` aparece en más de una partición; no se usan IDs ni archivos de verdad como predictores.
- Tratamiento, resultado, población, unidades, estimando y supuestos están predeclarados y visibles en la documentación/artefacto.
- La incertidumbre respeta el agrupamiento por par, o el sistema se abstiene de ofrecer inferencia que lo ignore.
- Las pruebas del escenario nuevo y las pruebas de regresión pasan; no se altera el comportamiento de otros escenarios sin intención documentada.

## 6. Archivos del proyecto que probablemente requerirán revisión

`rutas.py`, `datos.py`, `estimacion.py`, `sensibilidad.py`, `registro.py`, `monitor.py`, `servicio_core.py`, `servicio.py`, `pruebas_estimacion.py`, además de una nueva pregunta causal y metadatos para Twins. La implementación debe empezar solo después de resolver las decisiones de la Fase A.
