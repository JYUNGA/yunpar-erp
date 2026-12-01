# STATUS.md — Bitácora de relevo (PC ↔ Laptop)

- **Última actualización:** 2026-12-01 — PC.
- **Rama y commit base:** `main` @ 1b5d65ec89a5954eb4038d4e9014cc37b04c48b9
- **Completado en esta sesión:**
  - Migraciones SQL ya aplicadas movidas a `sql/aplicadas/` y `AGENTS.md` actualizado.
  - Rediseño de pestaña "Clientes" en `modulos/kpis.py` (fuente desde `ordenes`, exclusión de anulados/sin comprador, Top N dinámico, orden por Monto o Fidelidad, exclusión previa al corte, gráfica Plotly con etiquetas y tabla con ticket promedio).
  - Probado y validado en local con Streamlit.
- **En progreso / Bloqueos:** Ninguno (probado y validado en local).
- **Próximo paso inmediato:** Retomar desde la laptop para continuar con los siguientes cambios urgentes del ERP.
