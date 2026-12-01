# AGENTS.md — Memoria permanente (YUNPAR ERP)

## Negocio
ERP para una fábrica de uniformes (YUNPAR593, Ecuador). Cubre el flujo completo:
cotización → diseño → producción → impresión/sublimación/confección → entrega,
más ventas, facturación, finanzas/caja, clientes, productos/insumos/APUs/polines,
RH/asistencia, KPIs y reportes. Incluye catálogo digital con preparación de
mockups clasificados con Gemini (IA) y antiduplicados por hash SHA-256.

## Arquitectura y stack
- Lenguaje: Python 3. Frontend/UI: Streamlit (monolito `App.py`).
- Backend/DB: Supabase (PostgreSQL) vía cliente `supabase-py`.
- IA: Google Gemini (`google-generativeai` / `google-genai`) para mensajes diarios
  y clasificación de diseños en catálogo.
- Reportes/PDF: fpdf2, PyPDF2, num2words, openpyxl, pandas, plotly, qrcode, Pillow.
- Zona horaria: America/Guayaquil. App en `App.py`; módulos en `modulos/`.
- Auth: RBAC por roles (GERENTE, VENDEDORA, IMPRESION, DISEÑADOR, OPERADOR_CATALOGO)
  en `modulos/auth.py` (PBKDF2, migración perezosa de texto plano).
- Configuración de estados de orden: `config.py` (`OrderState`, normalización).

## Estructura de carpetas
- `App.py` — punto de entrada y enrutador.
- `modulos/` — un módulo por área (render(supabase)).
- `sql/` — migraciones SQL (verificar antes de ejecutar).
- `assets/` — imágenes/logos.
- `.streamlit/secrets.toml` — credenciales (ignorado por git).
- `venv/` — entorno virtual (ignorado).

## Comandos para ejecutar localmente (Windows)
```powershell
# 1. Activar entorno virtual
.\venv\Scripts\Activate.ps1
# 2. Instalar dependencias (si hace falta)
pip install -r requirements.txt
# 3. Lanzar app
streamlit run App.py
```
URL local por defecto: http://localhost:8501

## Migraciones SQL aplicadas
- Migraciones detectadas previamente como pendientes ya fueron ejecutadas en Supabase.
- Archivos movidos a `sql/aplicadas/` (histórico; no eliminar):
  - sql/aplicadas/catalogo_digital_v1.sql
  - sql/aplicadas/catalogo_permiso_ordenes.sql
  - sql/aplicadas/disenos_ia_ventas.sql
  - sql/aplicadas/catalogo_antiduplicados.sql
  - sql/aplicadas/disenos_ia_referencias_multiples.sql
- Antes de aplicar cualquier nueva migración: verificar primero el esquema actual de Supabase.

## Reglas obligatorias
1. Al iniciar cualquier sesión, leer primero `STATUS.md`.
2. No modificar módulos funcionales sin explicar antes qué se va a cambiar y por qué.
3. Nunca escribir credenciales, API keys ni contenido de `.env`/`secrets.toml` en archivos o commits.
4. Nunca hacer `git push` automático. Al cerrar sesión, actualizar `STATUS.md` y proponer el comando de commit/push para revisión del usuario.
5. Trabajar en `main` solo para leer/documentar; no modificar código de negocio sin aprobación explícita.
6. No ejecutar `git clean` (preservar `.env`, `venv`, `.streamlit`).
7. No subir archivos `*_RESPALDO*`, `*_demo*`, `*_modo_prueba*` ni `__pycache__`.
8. Prohibido ejecutar escrituras (`INSERT`, `UPDATE`, `DELETE`, `ALTER`) directamente contra Supabase. Para cualquier cambio de base de datos, generar únicamente el archivo `.sql` para que el usuario lo revise y ejecute manualmente.

## Deuda técnica / riesgos detectados (auditoría inicial)
- Módulos monolíticos muy grandes (cotizaciones.py ~129KB, produccion.py ~138KB, preparacion_catalogo.py ~105KB): difícil mantenimiento.
- Sin tests automatizados ni CI.
- Auth aún acepta contraseñas en texto plano (migración perezosa) — riesgo si no se completa la migración.
- `pin_gerencia` débil configurado en secrets; endurecer en producción antes de uso real.
- Duplicado `openpyxl` en requirements.txt.
- Dependencia de migraciones SQL manuales sin control de versión aplicada.
- Streamlit reruns completos: riesgo de performance en módulos grandes.
