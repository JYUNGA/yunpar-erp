import streamlit as st
import pandas as pd
import datetime
import time
import uuid
import hashlib
import requests
import os
from copy import deepcopy
from types import SimpleNamespace
from config import OrderState, transicionar_estado

# ==============================================================================
# GRUPO A: FUNCIONES AUXILIARES Y UTILIDADES
# ==============================================================================


def subir_img(supabase, archivo_streamlit, carpeta="bocetos"):
    try:
        file_bytes = archivo_streamlit.getvalue()

        # 1. Respetar la extensión original del archivo
        import os

        _, extension = os.path.splitext(archivo_streamlit.name)
        extension = extension.lower()
        if not extension:
            extension = ".jpg"

        # 2. Asignar el content-type correcto
        content_type = "image/jpeg"
        if extension == ".pdf":
            content_type = "application/pdf"
        elif extension == ".png":
            content_type = "image/png"

        nombre = f"{carpeta}/{int(time.time())}_{uuid.uuid4()}{extension}"

        supabase.storage.from_("ordenes_produccion").upload(
            path=nombre, file=file_bytes, file_options={"content-type": content_type}
        )
        return supabase.storage.from_("ordenes_produccion").get_public_url(nombre)
    except Exception as e:
        st.error(f"Error subida imagen: {e}")
        return None


def es_imagen_segura(url):
    """Verifica si la URL es realmente una imagen y no un PDF disfrazado"""
    if not url:
        return False
    url_lower = str(url).lower()
    if ".pdf" in url_lower:
        return False  # Si dice .pdf, no es imagen

    # Verificación de emergencia para PDFs viejos guardados como .jpg
    try:
        import requests

        res = requests.get(url, stream=True, timeout=3)
        primeros_bytes = res.raw.read(4)
        if primeros_bytes.startswith(b"%PDF"):
            return False  # Es un PDF camuflado
        return True
    except:
        return False


def cod_ord(supabase):
    if isinstance(supabase, _ProdPrueba):
        return supabase.siguiente_codigo()
    try:
        # Hacemos que Supabase busque el código más alto (DESC) y solo nos devuelva 1 registro
        res = (
            supabase.table("ordenes")
            .select("codigo_orden")
            .ilike("codigo_orden", "ORD-%")
            .order("codigo_orden", desc=True)
            .limit(1)
            .execute()
        )

        if res.data:
            # Extraemos el número del código (ej. de ORD-7146 saca 7146)
            numero_actual = int(res.data[0]["codigo_orden"].split("-")[1])
            return f"ORD-{str(numero_actual + 1).zfill(4)}"

        # Si la tabla está totalmente vacía
        return "ORD-6405"
    except Exception as e:
        # [Seguro]: Fallback de emergencia. Si la base de datos falla por latencia,
        # usamos el reloj del sistema para generar un código único garantizado
        import time

        return f"ORD-{int(time.time())}"


def limpiar_texto_pdf(texto):
    if not texto:
        return ""
    reemplazos = {
        "│": "|",
        "–": "-",
        "“": '"',
        "”": '"',
        "’": "'",
        "‘": "'",
        "Ñ": "N",
        "ñ": "n",
        "°": " degrees",
        "á": "a",
        "é": "e",
        "í": "i",
        "ó": "o",
        "ú": "u",
    }
    t = str(texto)
    for k, v in reemplazos.items():
        t = t.replace(k, v)
    return t.encode("latin-1", "replace").decode("latin-1")


def borrar_img(supabase, url_archivo):
    """Borra un archivo del bucket de Supabase usando su URL pública"""
    if not url_archivo:
        return
    try:
        ruta_relativa = url_archivo.split("/ordenes_produccion/")[-1]
        supabase.storage.from_("ordenes_produccion").remove([ruta_relativa])
    except Exception as e:
        print(f"No se pudo borrar imagen antigua: {e}")

def _codigo_storage_seguro(codigo_orden):
    """Convierte el código de orden en un nombre de carpeta seguro para Storage."""
    codigo = str(codigo_orden or "SIN-CODIGO").strip()
    return "".join(
        caracter if caracter.isalnum() or caracter in ["-", "_"] else "_"
        for caracter in codigo
    )


def _huella_bytes(contenido):
    """Devuelve una huella SHA-256 estable para detectar archivos idénticos."""
    return hashlib.sha256(contenido).hexdigest()


def _huella_url_publica(url):
    """Calcula la huella de un arte ya guardado usando su URL pública."""
    if not url:
        return None

    try:
        respuesta = requests.get(str(url), timeout=12)
        respuesta.raise_for_status()
        return _huella_bytes(respuesta.content)
    except Exception:
        return None


def construir_indice_huellas_artes(supabase, codigo_orden, url_principal=None):
    """
    Construye un índice {sha256: arte} con los archivos ya existentes.
    Esto permite reutilizar el mismo archivo si el operador vuelve a seleccionarlo,
    en vez de subir una copia nueva a Storage.
    """
    indice = {}
    artes = listar_artes_multiple_orden(supabase, codigo_orden)

    # Incluimos el principal aunque sea un archivo antiguo fuera de artes_orden.
    if url_principal and not any(
        str(a.get("url", "")).strip() == str(url_principal).strip()
        for a in artes
    ):
        artes.append(
            {
                "nombre": "arte_principal_actual",
                "ruta": None,
                "url": url_principal,
            }
        )

    for arte in artes:
        huella = _huella_url_publica(arte.get("url"))
        if huella and huella not in indice:
            indice[huella] = arte

    return indice


def subir_arte_multiple_orden(
    supabase,
    archivo_streamlit,
    codigo_orden,
    huellas_existentes=None,
):
    """
    Sube un arte a la carpeta propia de la orden sin crear duplicados exactos.
    Si el mismo archivo ya existe, reutiliza su URL y NO vuelve a subirlo.
    No modifica por sí sola el campo ordenes.url_arte_final.
    """
    try:
        file_bytes = archivo_streamlit.getvalue()
        huella = _huella_bytes(file_bytes)

        # Si ya existe exactamente el mismo contenido, reutilizamos ese arte.
        if huellas_existentes is not None and huella in huellas_existentes:
            existente = huellas_existentes[huella]
            return {
                "ruta": existente.get("ruta"),
                "url": existente.get("url"),
                "nombre_original": archivo_streamlit.name,
                "huella": huella,
                "duplicado": True,
            }

        _, extension = os.path.splitext(archivo_streamlit.name)
        extension = extension.lower()
        if not extension:
            extension = ".jpg"

        content_type = "image/jpeg"
        if extension == ".pdf":
            content_type = "application/pdf"
        elif extension == ".png":
            content_type = "image/png"

        codigo_seguro = _codigo_storage_seguro(codigo_orden)
        carpeta = f"artes_orden/{codigo_seguro}"

        # Nombre estable por contenido: el mismo archivo siempre apunta a la misma ruta.
        nombre_archivo = f"{huella[:32]}{extension}"
        ruta = f"{carpeta}/{nombre_archivo}"

        # Blindaje adicional: si ya existe esa ruta, reutilizamos su URL.
        try:
            archivos_carpeta = (
                supabase.storage.from_("ordenes_produccion").list(carpeta) or []
            )
            nombres_existentes = {
                item.get("name")
                for item in archivos_carpeta
                if isinstance(item, dict) and item.get("name")
            }
        except Exception:
            nombres_existentes = set()

        if nombre_archivo not in nombres_existentes:
            supabase.storage.from_("ordenes_produccion").upload(
                path=ruta,
                file=file_bytes,
                file_options={"content-type": content_type},
            )

        url = supabase.storage.from_("ordenes_produccion").get_public_url(ruta)

        resultado = {
            "ruta": ruta,
            "url": url,
            "nombre_original": archivo_streamlit.name,
            "huella": huella,
            "duplicado": nombre_archivo in nombres_existentes,
        }

        if huellas_existentes is not None:
            huellas_existentes[huella] = resultado

        return resultado

    except Exception as e:
        st.error(f"Error subiendo {archivo_streamlit.name}: {e}")
        return None


def listar_artes_multiple_orden(supabase, codigo_orden):
    """
    Lista los archivos adicionales guardados en Storage para una orden.
    Si la política de Storage no permite listar, devuelve una lista vacía.
    """
    try:
        codigo_seguro = _codigo_storage_seguro(codigo_orden)
        carpeta = f"artes_orden/{codigo_seguro}"

        archivos = supabase.storage.from_("ordenes_produccion").list(carpeta) or []
        resultado = []

        for archivo in archivos:
            nombre = archivo.get("name") if isinstance(archivo, dict) else None
            if not nombre:
                continue

            extension = os.path.splitext(nombre)[1].lower()
            if extension not in [".jpg", ".jpeg", ".png", ".pdf"]:
                continue

            ruta = f"{carpeta}/{nombre}"
            url = supabase.storage.from_("ordenes_produccion").get_public_url(ruta)

            resultado.append(
                {
                    "nombre": nombre,
                    "ruta": ruta,
                    "url": url,
                }
            )

        resultado.sort(key=lambda x: x["nombre"])
        return resultado

    except Exception:
        return []


def borrar_arte_multiple_orden(supabase, ruta_archivo):
    """Elimina únicamente un arte adicional de la carpeta de la orden."""
    if not ruta_archivo:
        return False

    try:
        supabase.storage.from_("ordenes_produccion").remove([ruta_archivo])
        return True
    except Exception as e:
        st.error(f"No se pudo eliminar el archivo: {e}")
        return False



def obtener_decision_catalogo_orden(supabase, orden_id):
    """
    Lee la decisión comercial de catálogo de una orden.

    Retorna disponible=False si los campos todavía no existen en Supabase.
    Así esta versión de Producción NO rompe el ERP antes de ejecutar la
    migración sql/catalogo_permiso_ordenes.sql.
    """
    try:
        respuesta = (
            supabase.table("ordenes")
            .select(
                "catalogo_permitido, "
                "catalogo_motivo, "
                "catalogo_decidido_en"
            )
            .eq("id", orden_id)
            .limit(1)
            .execute()
        )

        if not respuesta.data:
            return {
                "disponible": True,
                "permitido": None,
                "motivo": "",
                "decidido_en": None,
            }

        fila = respuesta.data[0]

        return {
            "disponible": True,
            "permitido": fila.get("catalogo_permitido"),
            "motivo": fila.get("catalogo_motivo") or "",
            "decidido_en": fila.get("catalogo_decidido_en"),
        }

    except Exception as e:
        return {
            "disponible": False,
            "permitido": None,
            "motivo": "",
            "decidido_en": None,
            "error": str(e),
        }


def guardar_decision_catalogo_orden(
    supabase,
    orden_id,
    permitido,
    motivo="",
    arte_final=None,
    decision_modificada=True,
):
    """
    Guarda una decisión explícita y, si corresponde, el arte principal en la misma actualización:
      True  -> puede ir al catálogo
      False -> no puede ir al catálogo
      None  -> pendiente de decidir
    """
    if permitido is not True and permitido is not False:
        raise ValueError("Debe elegir si el diseño puede ir al catálogo.")
    if permitido is False and not str(motivo).strip():
        raise ValueError("Debe especificar el motivo de privacidad.")

    payload = {
        "catalogo_permitido": permitido,
        "catalogo_motivo": (
            str(motivo).strip()
            if permitido is False
            else None
        ),
        "catalogo_decidido_en": (
            datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat()
            if permitido is not None
            else None
        ),
    }

    if not decision_modificada:
        payload = {}
    if arte_final is not None:
        payload["url_arte_final"] = arte_final
    if payload:
        respuesta = (
            supabase.table("ordenes")
            .update(payload)
            .eq("id", orden_id)
            .execute()
        )
        if not respuesta.data:
            raise RuntimeError("No se confirmó el guardado de la orden.")

    return True



# ==============================================================================
# GRUPO C: LÓGICA PRINCIPAL (RENDER)
# ==============================================================================


def _prod_reiniciar_editor():
    """Inicia un editor independiente sin arrastrar datos de otro pedido."""
    estado = st.session_state
    for clave in list(estado):
        if clave.startswith("_prod_editor_"):
            estado.pop(clave, None)
    estado["_prod_editor_token"] = uuid.uuid4().hex
    estado.update({
        "editando_orden_id": None,
        "editando_orden_cod": None,
        "editando_cliente_id": None,
        "prod_items": [],
        "url_boceto_view": None,
        "url_diseno_view": None,
        "fecha_entrega_edit": datetime.date.today(),
        "editando_obs_g": "",
        "editando_notas_fac": "",
        "form_data_cache": None,
        "restore_product_id": None,
        "restore_fabric_id": None,
        "restore_price": None,
        "reset_matrix_key_trigger": True,
        "reset_matrix_key": estado.get("reset_matrix_key", 0) + 1,
    })
    estado.pop("df_temp_matriz", None)
    estado.pop("last_fam", None)


def _prod_widget_key(nombre):
    """Las claves permanecen estables durante la edición de una sola orden."""
    estado = st.session_state
    if "_prod_editor_token" not in estado:
        estado["_prod_editor_token"] = uuid.uuid4().hex
    return f"_prod_editor_{estado['_prod_editor_token']}_{nombre}"


def _prod_texto_nota(valor):
    return str(valor) if pd.notna(valor) else ""


def _prod_recordar_nota(campo, clave):
    # Conserva la nota del pedido actual aunque el widget desaparezca al
    # editar/eliminar temporalmente todos los grupos de productos.
    st.session_state[campo] = st.session_state.get(clave, "")


# Modo de prueba de Producción: las consultas reales son solo de lectura.
# Las órdenes nuevas, sus productos, especificaciones y pagos viven en la sesión.
_PROD_PRUEBA_TABLAS = {"ordenes", "items_orden", "especificaciones_producto", "pagos"}
_PROD_LECTURA_TABLAS = {"clientes", "productos_catalogo", "insumos", "catalogo_tipos_cliente"}


def _prod_modo_prueba():
    return os.environ.get("YUNPAR_PROD_MODO_PRUEBA", "0") == "1"


class _ProdStorageLectura:
    def __init__(self, real):
        self._real = real

    def from_(self, bucket):
        return _ProdBucketLectura(self._real.from_(bucket))


class _ProdBucketLectura:
    def __init__(self, real):
        self._real = real

    def list(self, *args, **kwargs):
        return self._real.list(*args, **kwargs)

    def get_public_url(self, *args, **kwargs):
        return self._real.get_public_url(*args, **kwargs)

    def upload(self, *args, **kwargs):
        raise RuntimeError("Modo prueba: subida de archivos reales bloqueada.")

    def remove(self, *args, **kwargs):
        raise RuntimeError("Modo prueba: eliminación de archivos reales bloqueada.")


class _ProdPrueba:
    def __init__(self, real):
        self._real = real
        self.storage = _ProdStorageLectura(real.storage)
        clave = "_yunpar_prod_prueba_v1"
        if clave not in st.session_state:
            st.session_state[clave] = {t: [] for t in _PROD_PRUEBA_TABLAS}
        self.datos = st.session_state[clave]

    def table(self, nombre):
        if nombre not in _PROD_PRUEBA_TABLAS | _PROD_LECTURA_TABLAS:
            raise RuntimeError("Tabla no habilitada en modo prueba: " + nombre)
        return _ProdConsultaPrueba(self, nombre)

    def siguiente_codigo(self):
        numeros = [int(r["codigo_orden"].split("-")[-1]) for r in self.datos["ordenes"]]
        return f"ORD-PRUEBA-{max(numeros, default=0) + 1:04d}"


class _ProdConsultaPrueba:
    def __init__(self, db, nombre):
        self.db, self.nombre = db, nombre
        self.accion, self.campos, self.payload = "select", "*", None
        self.ops = []

    def select(self, campos="*"):
        self.campos = campos
        return self

    def eq(self, campo, valor):
        self.ops.append(("eq", (campo, valor), {}))
        return self

    def in_(self, campo, valores):
        self.ops.append(("in_", (campo, valores), {}))
        return self

    def ilike(self, campo, valor):
        self.ops.append(("ilike", (campo, valor), {}))
        return self

    def gte(self, campo, valor):
        self.ops.append(("gte", (campo, valor), {}))
        return self

    def lte(self, campo, valor):
        self.ops.append(("lte", (campo, valor), {}))
        return self

    def order(self, campo, desc=False):
        self.ops.append(("order", (campo,), {"desc": desc}))
        return self

    def limit(self, cantidad):
        self.ops.append(("limit", (cantidad,), {}))
        return self

    def insert(self, payload):
        self.accion, self.payload = "insert", payload
        return self

    def update(self, payload):
        self.accion, self.payload = "update", payload
        return self

    def delete(self):
        self.accion = "delete"
        return self

    def _coincide(self, fila):
        for op, args, _ in self.ops:
            if op in {"order", "limit"}:
                continue
            campo, valor = args
            actual = fila.get(campo)
            if op == "eq" and actual != valor:
                return False
            if op == "in_" and actual not in valor:
                return False
            if op == "ilike" and not str(actual or "").lower().startswith(str(valor).rstrip("%").lower()):
                return False
            if op in {"gte", "lte"}:
                if actual is None:
                    return False
                a, b = str(actual).replace("T", " "), str(valor).replace("T", " ")
                if (op == "gte" and a < b) or (op == "lte" and a > b):
                    return False
        return True

    def _relacion(self, fila, tabla, campo):
        resultado = self.db._real.table(tabla).select("*").eq("id", fila[campo]).execute().data
        return resultado[0] if resultado else None

    def _proyectar(self, fila):
        fila = deepcopy(fila)
        if self.campos.startswith("*,"):
            if self.nombre == "ordenes" and "clientes(" in self.campos:
                fila["clientes"] = self._relacion(fila, "clientes", "cliente_id")
            if self.nombre == "items_orden" and "productos_catalogo(" in self.campos:
                fila["productos_catalogo"] = self._relacion(fila, "productos_catalogo", "producto_id")
            return fila
        if self.campos == "*":
            return fila
        return {c.strip(): fila.get(c.strip()) for c in self.campos.split(",")}

    def execute(self):
        filas = self.db.datos.get(self.nombre, [])
        if self.accion == "select":
            # Nunca se envía una consulta de escritura al cliente real.
            q = self.db._real.table(self.nombre).select(self.campos)
            for op, args, kwargs in self.ops:
                q = getattr(q, op)(*args, **kwargs)
            reales = q.execute().data or []
            locales = [self._proyectar(r) for r in filas if self._coincide(r)]
            salida = locales + reales
            for op, args, kwargs in self.ops:
                if op == "order":
                    campo = args[0]
                    salida.sort(key=lambda r: (r.get(campo) is not None, str(r.get(campo) or "")), reverse=kwargs["desc"])
                elif op == "limit":
                    salida = salida[:args[0]]
            return SimpleNamespace(data=salida)

        if self.nombre not in _PROD_PRUEBA_TABLAS:
            raise RuntimeError("Modo prueba: escritura real bloqueada en " + self.nombre)
        if self.accion == "insert":
            lote = self.payload if isinstance(self.payload, list) else [self.payload]
            salida = []
            for original in lote:
                fila = deepcopy(original)
                fila["id"] = min([0] + [r["id"] for r in filas]) - 1
                if self.nombre == "ordenes":
                    if not str(fila.get("codigo_orden", "")).startswith("ORD-PRUEBA-"):
                        raise RuntimeError("Código de prueba obligatorio")
                    if any(r["codigo_orden"] == fila["codigo_orden"] for r in filas):
                        raise RuntimeError("Código de prueba duplicado")
                    fila["estado"] = getattr(fila.get("estado"), "value", fila.get("estado"))
                    fila["created_at"] = datetime.datetime.now().isoformat(timespec="seconds")
                elif self.nombre in {"items_orden", "pagos"}:
                    if not any(r["id"] == fila.get("orden_id") for r in self.db.datos["ordenes"]):
                        raise RuntimeError("Orden local no encontrada")
                elif self.nombre == "especificaciones_producto":
                    if not any(r["id"] == fila.get("item_orden_id") for r in self.db.datos["items_orden"]):
                        raise RuntimeError("Ítem local no encontrado")
                filas.append(fila)
                salida.append(deepcopy(fila))
            return SimpleNamespace(data=salida)
        # Sólo se permite modificar filas ficticias, nunca registros de producción.
        if not self.ops or not any(op in {"eq", "in_"} and args[0] in {"id", "orden_id", "item_orden_id"} for op, args, _ in self.ops):
            raise RuntimeError("Modo prueba: operación sin identificador bloqueada")
        for op, args, _ in self.ops:
            if op in {"eq", "in_"} and args[0] in {"id", "orden_id", "item_orden_id"}:
                valores = [args[1]] if op == "eq" else args[1]
                if not all(isinstance(v, int) and v < 0 for v in valores):
                    raise RuntimeError("Modo prueba: modificación de orden real bloqueada")
        salida = [r for r in filas if self._coincide(r)]
        if self.accion == "update":
            for r in salida:
                r.update(deepcopy(self.payload))
        elif self.accion == "delete":
            filas[:] = [r for r in filas if not self._coincide(r)]
        return SimpleNamespace(data=deepcopy(salida))


def render(supabase):
    if _prod_modo_prueba():
        supabase = _ProdPrueba(supabase)
        st.caption("MODO PRUEBA LOCAL · Producción: órdenes y pagos ficticios; escrituras reales y archivos bloqueados.")
    # --------------------------------------------------------------------------
    # AJUSTES RESPONSIVE PARA CELULAR / TABLET
    # Solo afectan la presentación visual. No modifican lógica ni datos.
    # --------------------------------------------------------------------------
    st.markdown(
        """
        <style>
        @media (max-width: 768px) {
            /* Aprovecha mejor el ancho de la pantalla */
            .block-container {
                padding-top: 0.9rem !important;
                padding-left: 0.75rem !important;
                padding-right: 0.75rem !important;
                padding-bottom: 2rem !important;
            }

            /* Títulos más proporcionados en pantallas pequeñas */
            h1 {
                font-size: 1.75rem !important;
                line-height: 1.15 !important;
            }

            h2 {
                font-size: 1.45rem !important;
                line-height: 1.2 !important;
            }

            h3 {
                font-size: 1.25rem !important;
                line-height: 1.2 !important;
            }

            /* Las columnas pasan a una debajo de otra en celular */
            [data-testid="stHorizontalBlock"] {
                flex-wrap: wrap !important;
                gap: 0.65rem !important;
            }

            [data-testid="column"] {
                width: 100% !important;
                flex: 1 1 100% !important;
                min-width: 100% !important;
            }

            /* Botones cómodos para tocar con el dedo */
            .stButton > button,
            [data-testid="stFormSubmitButton"] button,
            [data-testid="stPopover"] button {
                min-height: 44px !important;
                width: 100% !important;
                white-space: normal !important;
            }

            /* Popover de Adjuntar Arte: cómodo y desplazable en celular. */
            [data-testid="stPopoverBody"] {
                width: calc(100vw - 1.25rem) !important;
                max-width: calc(100vw - 1.25rem) !important;
                min-width: 0 !important;
                max-height: 76dvh !important;
                overflow-y: auto !important;
                overflow-x: hidden !important;
                -webkit-overflow-scrolling: touch !important;
                overscroll-behavior: contain !important;
                touch-action: pan-y !important;
                padding: 0.85rem !important;
            }

            /* Evita que el contenido interno del popover quede apretado. */
            [data-testid="stPopoverBody"] [data-testid="stVerticalBlock"] {
                gap: 0.65rem !important;
            }

            /* Cargador de archivos más compacto y legible */
            [data-testid="stFileUploader"] section {
                padding: 0.65rem !important;
                min-height: auto !important;
            }

            [data-testid="stFileUploader"] small {
                white-space: normal !important;
            }

            /* Los archivos seleccionados se leen mejor en una sola columna. */
            [data-testid="stFileUploaderFile"] {
                min-height: 42px !important;
            }

            /* Selectores cómodos para tocar con el dedo. */
            [data-baseweb="select"] > div {
                min-height: 44px !important;
            }

            /* Tablas desplazables horizontalmente sin romper el diseño */
            [data-testid="stDataFrame"] {
                overflow-x: auto !important;
                -webkit-overflow-scrolling: touch !important;
            }

            /* Evita que textos largos se salgan del ancho disponible */
            p, span, label, div {
                overflow-wrap: anywhere;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.title("🏭 Producción y Órdenes")

    # --- INICIALIZACIÓN DE ESTADOS ---
    if "vista_prod" not in st.session_state:
        st.session_state["vista_prod"] = "LISTA"
    if "prod_items" not in st.session_state:
        st.session_state["prod_items"] = []
    if "form_data_cache" not in st.session_state:
        st.session_state["form_data_cache"] = None
    if "reset_matrix_key" not in st.session_state:
        st.session_state["reset_matrix_key"] = 0
    if "url_boceto_view" not in st.session_state:
        st.session_state["url_boceto_view"] = None
    if "url_diseno_view" not in st.session_state:
        st.session_state["url_diseno_view"] = None
    if "editando_cliente_id" not in st.session_state:
        st.session_state["editando_cliente_id"] = None
    if "editando_orden_id" not in st.session_state:
        st.session_state["editando_orden_id"] = None
    if "editando_orden_cod" not in st.session_state:
        st.session_state["editando_orden_cod"] = None

    # --------------------------------------------------------------------------
    # C.1: VISTA 1 - TABLERO DE ÓRDENES (LISTA)
    # --------------------------------------------------------------------------
    if st.session_state["vista_prod"] == "LISTA":
        st.subheader("Tablero de Producción")

        with st.container(border=True):
            c_new, c_txt, c_des, c_has = st.columns([1.2, 2, 1, 1])

            if c_new.button("➕ NUEVA ORDEN", type="primary", use_container_width=True):
                _prod_reiniciar_editor()
                st.session_state["vista_prod"] = "EDITOR"
                st.rerun()
            txt_bus = c_txt.text_input(
                "Buscar",
                placeholder="Cliente / Código Orden",
                label_visibility="collapsed",
            )
            f_des = c_des.date_input(
                "Desde", value=datetime.date.today() - datetime.timedelta(days=30)
            )
            f_has = c_has.date_input("Hasta", value=datetime.date.today())

        # Filtramos con ilike para traer exclusivamente códigos de taller (ORD-) e ignorar las ventas directas
        q = (
            supabase.table("ordenes")
            .select("*, clientes(id, nombre_completo, cedula_ruc, telefono)")
            .order("created_at", desc=True)
        )
        q = q.ilike("codigo_orden", "ORD-%")
        q = q.gte("created_at", str(f_des)).lte("created_at", str(f_has) + " 23:59:59")

        with st.spinner("Cargando órdenes..."):
            res = q.execute()
            df_todas = pd.DataFrame(res.data)

        row_seleccionada = None

        if not df_todas.empty:
            df_todas["Cliente"] = df_todas["clientes"].apply(
                lambda x: x["nombre_completo"] if x else "S/N"
            )
            df_todas["estado"] = df_todas["estado"].fillna("PENDIENTE DISEÑO")

            if txt_bus:
                df_todas = df_todas[
                    df_todas["codigo_orden"].str.contains(txt_bus, case=False, na=False)
                    | df_todas["Cliente"].str.contains(txt_bus, case=False, na=False)
                ]

            cols_mostrar = [
                "codigo_orden",
                "Cliente",
                "fecha_entrega",
                "estado",
                "total_estimado",
                "saldo_pendiente",
            ]
            cfg_df = {
                "use_container_width": True,
                "hide_index": True,
                "on_select": "rerun",
                "selection_mode": "single-row",
            }

            df_todas["saldo_pendiente"] = df_todas["saldo_pendiente"].astype(float)

            estados_nuevas = ["PENDIENTE DISEÑO", "EN DISEÑO"]
            df_nuevas = df_todas[
                (df_todas["saldo_pendiente"] > 0)
                & (df_todas["estado"].str.upper().isin(estados_nuevas))
            ].copy()
            df_proceso = df_todas[
                (df_todas["saldo_pendiente"] > 0)
                & (~df_todas["estado"].str.upper().isin(estados_nuevas))
            ].copy()
            df_finalizadas = df_todas[df_todas["saldo_pendiente"] <= 0].copy()

            st.write("")

            t_nue, t_pro, t_fin = st.tabs(
                [
                    f"🆕 Nuevas ({len(df_nuevas)})",
                    f"⚙️ En Proceso ({len(df_proceso)})",
                    f"✅ Finalizadas ({len(df_finalizadas)})",
                ]
            )

            with t_nue:
                sel_nue = st.dataframe(
                    df_nuevas[cols_mostrar], key="grid_nuevas", **cfg_df
                )

            with t_pro:
                sel_pro = st.dataframe(
                    df_proceso[cols_mostrar], key="grid_proceso", **cfg_df
                )

            with t_fin:
                sel_fin = st.dataframe(
                    df_finalizadas[cols_mostrar], key="grid_finalizadas", **cfg_df
                )

            df_origen = None
            idx_sel = None

            if sel_nue.selection.rows:
                df_origen = df_nuevas
                idx_sel = sel_nue.selection.rows[0]
            elif sel_pro.selection.rows:
                df_origen = df_proceso
                idx_sel = sel_pro.selection.rows[0]
            elif sel_fin.selection.rows:
                df_origen = df_finalizadas
                idx_sel = sel_fin.selection.rows[0]

            if df_origen is not None and idx_sel is not None:
                # BLINDAJE: Verificamos que la fila seleccionada aún exista dentro de la tabla actual
                if idx_sel < len(df_origen):
                    row_seleccionada = df_origen.iloc[idx_sel]
                else:
                    # Si la tabla se encogió y el índice ya no existe, soltamos la selección
                    row_seleccionada = None

        else:
            st.info("No se encontraron órdenes en el rango de fechas seleccionado.")

        if row_seleccionada is not None:
            st.divider()
            # MODIFICACIÓN: Agregamos c_arte para la subida silenciosa
            c_edit, c_del, c_arte, c_sp = st.columns([2, 2, 2.5, 1.5])

            id_s = int(row_seleccionada["id"])
            cod_on = row_seleccionada["codigo_orden"]

            confirmar_del = c_del.checkbox("¿Seguro?", key=f"confirm_del_{id_s}")
            if c_del.button(
                f"🗑️ Anular Orden {cod_on}",
                type="secondary",
                use_container_width=True,
                disabled=not confirmar_del,
            ):
                try:
                    # Revertimos el ingreso contable anulando los pagos asociados.
                    supabase.table("pagos").update(
                        {"anulado": True, "motivo_anulacion": f"Orden {cod_on} anulada"}
                    ).eq("orden_id", id_s).execute()

                    # Borrado lógico: preserva historial y no rompe claves foráneas.
                    supabase.table("ordenes").update(
                        {"estado": "ANULADO", "saldo_pendiente": 0}
                    ).eq("id", id_s).execute()

                    st.success(f"Orden {cod_on} anulada correctamente.")
                    time.sleep(1.5)
                    st.rerun()
                except Exception as e:
                    st.error(f"Error crítico al anular: {e}")

            if c_edit.button(
                f"📝 Editar Orden {cod_on}", type="primary", use_container_width=True
            ):
                with st.spinner("Cargando datos de la orden..."):
                    items_db = (
                        supabase.table("items_orden")
                        .select("*, productos_catalogo(*)")
                        .eq("orden_id", id_s)
                        .execute()
                        .data
                    )
                    recup = []

                    for i in items_db:
                        sp = (
                            supabase.table("especificaciones_producto")
                            .select("*")
                            .eq("item_orden_id", i["id"])
                            .execute()
                            .data
                        )

                        det_f = []
                        cant_cobro = 0.0  # Inicializamos el contador de facturación
                        fam = i["familia_producto"]

                        for s in sp:
                            d = {
                                "talla_superior": s.get("talla_superior"),
                                "talla_inferior": s.get("talla_inferior"),
                                "nombre_jugador": s.get("nombre_jugador"),
                                "numero_dorsal": s.get("numero_dorsal"),
                                "talla_polines": s.get("talla_polines"),
                                "color_polines": s.get("color_polines"),
                                "es_arquero": s.get("es_arquero"),
                                "genero": s.get("genero"),
                                "observacion_individual": s.get(
                                    "observacion_individual"
                                ),
                                "tipo_cuello_texto": s.get("tipo_cuello_texto", ""),
                                "ancho_cm": float(s.get("ancho_cm", 0.0) or 0.0),
                                "alto_cm": float(s.get("alto_cm", 0.0) or 0.0),
                                "acabado": s.get("acabado", ""),
                                "calandra_si_no": s.get("calandra_si_no", False),
                                "_cantidad_manual": 1,  # Aseguramos que la matriz asigne 1 por cada fila recuperada
                            }
                            det_f.append(d)

                            # RECONSTRUCCIÓN: Si es impresión sumamos los metros, si no, sumamos las unidades
                            if fam == "IMPRESION":
                                cant_cobro += float(s.get("alto_cm", 0.0) or 0.0)
                            else:
                                cant_cobro += 1

                        recup.append(
                            {
                                "familia": fam,
                                "obj_p": i["productos_catalogo"],
                                "id_tela": i["insumo_base_id"],
                                "precio_venta": float(i["precio_aplicado"]),
                                "detalles": det_f,
                                "cantidad_total_cobro": cant_cobro,  # Recuperamos la memoria del cobro
                            }
                        )

                    _prod_reiniciar_editor()
                    st.session_state["prod_items"] = recup
                    st.session_state["editando_orden_id"] = id_s
                    st.session_state["editando_orden_cod"] = cod_on
                    st.session_state["url_boceto_view"] = row_seleccionada[
                        "url_boceto_vendedora"
                    ]
                    st.session_state["url_diseno_view"] = row_seleccionada.get(
                        "url_arte_final"
                    )
                    st.session_state["editando_cliente_id"] = row_seleccionada[
                        "cliente_id"
                    ]
                    st.session_state["editando_obs_g"] = _prod_texto_nota(
                        row_seleccionada.get("observaciones_generales")
                    )
                    # --- NUEVO: Cargamos las notas de facturación a la memoria ---
                    st.session_state["editando_notas_fac"] = _prod_texto_nota(
                        row_seleccionada.get("notas_facturacion")
                    )

                    try:
                        f_db = row_seleccionada.get("fecha_entrega")
                        if f_db:
                            st.session_state["fecha_entrega_edit"] = (
                                datetime.datetime.strptime(f_db, "%Y-%m-%d").date()
                            )
                        else:
                            st.session_state["fecha_entrega_edit"] = (
                                datetime.date.today()
                            )
                    except:
                        st.session_state["fecha_entrega_edit"] = datetime.date.today()

                    st.session_state["vista_prod"] = "EDITOR"
                    st.rerun()

            # --- FUNCIONALIDAD: SUBIDA SILENCIOSA DE UNO O VARIOS ARTES ---
            with c_arte.popover(f"📁 Adjuntar Arte {cod_on}", use_container_width=True):
                st.markdown("##### 🤫 Subida Silenciosa")
                st.caption(
                    "Adjunta uno o varios diseños finales como respaldo sin notificar a diseño ni alterar el estado."
                )

                # --------------------------------------------------------------
                # DECISIÓN COMERCIAL: ¿PUEDE IR AL CATÁLOGO?
                # --------------------------------------------------------------
                requiere_decision_catalogo = str(cod_on or "").strip().upper().startswith("ORD")
                nuevo_valor = None
                nuevo_motivo = ""
                decision_modificada = False
                decision_valida = not requiere_decision_catalogo

                if requiere_decision_catalogo:
                    st.markdown("###### 📢 Publicación en catálogo")
                    estado_catalogo = obtener_decision_catalogo_orden(supabase, id_s)
                else:
                    estado_catalogo = {"disponible": False}

                if requiere_decision_catalogo and not estado_catalogo.get("disponible"):
                    st.warning(
                        "⚠️ Esta función ya está preparada en el código, "
                        "pero falta activar sus campos en Supabase."
                    )
                    st.caption(
                        "Cuando el ingeniero ejecute "
                        "sql/catalogo_permiso_ordenes.sql aparecerán aquí "
                        "las opciones «Puede ir» / «No puede ir»."
                    )
                elif requiere_decision_catalogo:
                    permitido_actual = estado_catalogo.get("permitido")
                    motivo_actual = (
                        estado_catalogo.get("motivo")
                        or ""
                    )

                    if permitido_actual is True:
                        st.success(
                            "✅ Decisión actual: PUEDE IR AL CATÁLOGO."
                        )
                        indice_decision = 1
                    elif permitido_actual is False:
                        st.error(
                            "🔒 Decisión actual: NO PUEDE IR AL CATÁLOGO."
                        )
                        indice_decision = 2
                    else:
                        st.info(
                            "⏳ Decisión actual: PENDIENTE."
                        )
                        indice_decision = 0

                    opciones_catalogo = [
                        "⏳ Pendiente de decidir",
                        "✅ Puede ir al catálogo",
                        "🔒 No puede ir al catálogo",
                    ]

                    decision_catalogo = st.selectbox(
                        "Destino del diseño",
                        options=opciones_catalogo,
                        index=indice_decision,
                        key=f"decision_catalogo_{id_s}",
                        help=(
                            "La orden solo deberá pasar a Preparación de "
                            "Catálogo cuando esté marcada como permitida."
                        ),
                    )

                    motivo_catalogo = ""

                    if decision_catalogo == "🔒 No puede ir al catálogo":
                        motivos_base = [
                            "Confidencial",
                            "Cliente no autoriza",
                            "Diseño privado",
                            "Otro",
                        ]

                        indice_motivo = 0

                        if motivo_actual in motivos_base:
                            indice_motivo = motivos_base.index(motivo_actual)
                        elif motivo_actual:
                            indice_motivo = 3

                        motivo_elegido = st.selectbox(
                            "Motivo",
                            options=motivos_base,
                            index=indice_motivo,
                            key=f"motivo_catalogo_{id_s}",
                        )

                        if motivo_elegido == "Otro":
                            motivo_catalogo = st.text_input(
                                "Especificar motivo",
                                value=(
                                    motivo_actual
                                    if motivo_actual
                                    not in motivos_base[:-1]
                                    else ""
                                ),
                                key=f"motivo_catalogo_otro_{id_s}",
                            )
                        else:
                            motivo_catalogo = motivo_elegido

                    if decision_catalogo == "✅ Puede ir al catálogo":
                        nuevo_valor = True
                    elif decision_catalogo == "🔒 No puede ir al catálogo":
                        nuevo_valor = False
                        nuevo_motivo = str(motivo_catalogo).strip()

                    decision_valida = nuevo_valor is not None and (
                        nuevo_valor is True or bool(nuevo_motivo)
                    )
                    decision_modificada = (
                        nuevo_valor is not permitido_actual
                        or (nuevo_valor is False and nuevo_motivo != motivo_actual)
                    )

                st.divider()

                arte_actual = row_seleccionada.get("url_arte_final")
                tiene_arte_principal = (
                    pd.notna(arte_actual)
                    and str(arte_actual).strip().lower()
                    not in ["none", "null", "nan", ""]
                )

                st.markdown("###### ⭐ Arte principal")

                if tiene_arte_principal:
                    st.success("✅ Diseño principal adjunto.")

                    if es_imagen_segura(arte_actual):
                        st.image(arte_actual, use_container_width=True)
                    else:
                        st.warning("⚠️ Vista previa no disponible (Es PDF o documento)")
                        st.markdown(f"[🔗 Abrir archivo principal]({arte_actual})")
                else:
                    st.info("Sin archivo final adjunto.")

                artes_guardados = listar_artes_multiple_orden(supabase, cod_on)
                artes_adicionales = [
                    arte
                    for arte in artes_guardados
                    if str(arte.get("url", "")).strip()
                    != str(arte_actual or "").strip()
                ]

                if artes_adicionales:
                    st.markdown("###### 🖼️ Artes adicionales")

                    for indice, arte_extra in enumerate(artes_adicionales, start=1):
                        with st.container(border=True):
                            st.caption(
                                f"Arte adicional {indice}: {arte_extra['nombre']}"
                            )

                            if es_imagen_segura(arte_extra["url"]):
                                st.image(
                                    arte_extra["url"],
                                    use_container_width=True,
                                )
                            else:
                                st.markdown(
                                    f"[🔗 Abrir archivo]({arte_extra['url']})"
                                )

                            col_principal, col_eliminar = st.columns(2)

                            if col_principal.button(
                                "⭐ Hacer principal",
                                key=f"principal_arte_extra_{id_s}_{indice}_{arte_extra['nombre']}",
                                use_container_width=True,
                                disabled=not decision_valida,
                            ):
                                if requiere_decision_catalogo:
                                    guardar_decision_catalogo_orden(
                                        supabase, id_s, nuevo_valor, nuevo_motivo,
                                        arte_final=arte_extra["url"],
                                        decision_modificada=decision_modificada,
                                    )
                                else:
                                    supabase.table("ordenes").update(
                                        {"url_arte_final": arte_extra["url"]}
                                    ).eq("id", id_s).execute()
                                st.success("⭐ Arte principal actualizado.")
                                time.sleep(0.5)
                                st.rerun()

                            if col_eliminar.button(
                                "🗑️ Eliminar este arte",
                                key=f"del_arte_extra_{id_s}_{indice}_{arte_extra['nombre']}",
                                use_container_width=True,
                            ):
                                if borrar_arte_multiple_orden(
                                    supabase, arte_extra["ruta"]
                                ):
                                    st.success("Arte adicional eliminado.")
                                    time.sleep(0.5)
                                    st.rerun()

                st.markdown("###### 📤 Agregar archivos")

                nuevos_artes = st.file_uploader(
                    "Seleccionar uno o varios archivos",
                    type=["jpg", "png", "pdf"],
                    accept_multiple_files=True,
                    key=f"up_artes_multi_{id_s}",
                )

                indice_principal = -1

                if nuevos_artes:
                    st.markdown("###### ⭐ Elegir arte principal")
                    st.caption(
                        "Selecciona cuál archivo representará oficialmente a la orden. "
                        "Los demás quedarán guardados como artes adicionales."
                    )

                    opciones_principal = list(range(len(nuevos_artes)))

                    if tiene_arte_principal:
                        opciones_principal = [-1] + opciones_principal

                    indice_principal = st.selectbox(
                        "Arte principal",
                        options=opciones_principal,
                        index=0,
                        format_func=lambda indice: (
                            "⭐ Conservar el arte principal actual"
                            if indice == -1
                            else f"⭐ {nuevos_artes[indice].name}"
                        ),
                        key=f"principal_nuevo_arte_{id_s}",
                    )

                    if indice_principal == -1:
                        st.info(
                            "El arte principal actual se conservará. "
                            "Los nuevos archivos se guardarán como adicionales."
                        )
                    else:
                        st.success(
                            f"⭐ Principal seleccionado: {nuevos_artes[indice_principal].name}"
                        )

                if st.button(
                    "Subir y Guardar",
                    type="primary",
                    use_container_width=True,
                    key=f"guardar_artes_multi_{id_s}",
                    disabled=not (
                        decision_valida
                        and (bool(nuevos_artes) or (
                            requiere_decision_catalogo and tiene_arte_principal
                            and decision_modificada
                        ))
                    ),
                ):
                    if not decision_valida or not (tiene_arte_principal or nuevos_artes):
                        st.warning("Selecciona la decisión del catálogo y adjunta el arte final.")
                    elif nuevos_artes:
                        with st.spinner("Subiendo..."):
                            subidos = []
                            nuevos_reales = 0
                            reutilizados = 0

                            # Revisamos lo que ya existe antes de subir.
                            # Si el usuario vuelve a elegir el mismo archivo,
                            # se reutiliza y NO se crea otra copia.
                            huellas_existentes = construir_indice_huellas_artes(
                                supabase,
                                cod_on,
                                arte_actual if tiene_arte_principal else None,
                            )

                            for indice_archivo, archivo in enumerate(nuevos_artes):
                                resultado_subida = subir_arte_multiple_orden(
                                    supabase,
                                    archivo,
                                    cod_on,
                                    huellas_existentes=huellas_existentes,
                                )
                                if resultado_subida:
                                    resultado_subida["indice_origen"] = indice_archivo
                                    subidos.append(resultado_subida)

                                    if resultado_subida.get("duplicado"):
                                        reutilizados += 1
                                    else:
                                        nuevos_reales += 1

                            if subidos:
                                url_principal_nueva = None
                                # El operador decide explícitamente cuál será el arte principal.
                                # Si existe uno previo y eligió conservarlo, url_arte_final no cambia.
                                if indice_principal != -1:
                                    principal_subido = next(
                                        (
                                            item
                                            for item in subidos
                                            if item.get("indice_origen")
                                            == indice_principal
                                        ),
                                        None,
                                    )

                                    if principal_subido:
                                        url_principal_nueva = principal_subido["url"]
                                    else:
                                        st.error(
                                            "Los archivos se procesaron, pero el archivo "
                                            "elegido como principal no pudo subirse."
                                        )
                                        st.stop()

                                # La decisión se guarda únicamente después de procesar
                                # correctamente el arte principal, en la misma actualización.
                                if requiere_decision_catalogo:
                                    if not (tiene_arte_principal or url_principal_nueva):
                                        st.error("No hay arte final válido. No se guardó la decisión.")
                                        st.stop()
                                    guardar_decision_catalogo_orden(
                                        supabase, id_s, nuevo_valor, nuevo_motivo,
                                        arte_final=url_principal_nueva,
                                        decision_modificada=decision_modificada,
                                    )
                                elif url_principal_nueva:
                                    supabase.table("ordenes").update(
                                        {"url_arte_final": url_principal_nueva}
                                    ).eq("id", id_s).execute()

                                if reutilizados:
                                    st.success(
                                        "✅ Guardado correctamente. "
                                        f"Nuevos: {nuevos_reales} · "
                                        f"Ya existentes reutilizados: {reutilizados}. "
                                        "No se crearon duplicados."
                                    )
                                else:
                                    st.success(
                                        f"✅ {nuevos_reales} archivo(s) nuevo(s) guardado(s) correctamente."
                                    )
                                time.sleep(1)
                                st.rerun()
                            else:
                                st.error("❌ No se pudo guardar ningún archivo.")
                    elif requiere_decision_catalogo and tiene_arte_principal:
                        # Un arte existente no necesita volver a cargarse para decidir.
                        guardar_decision_catalogo_orden(
                            supabase, id_s, nuevo_valor, nuevo_motivo,
                            decision_modificada=decision_modificada,
                        )
                        st.success("✅ Decisión de catálogo guardada con el arte final existente.")
                        time.sleep(0.5)
                        st.rerun()
                    else:
                        st.warning("⚠️ Debes seleccionar al menos un archivo primero.")

                if requiere_decision_catalogo and estado_catalogo.get("disponible"):
                    if nuevo_valor is None:
                        st.markdown(":red[Debe decidir si el diseño puede ir al catálogo.]")
                    elif not decision_valida:
                        st.markdown(":red[Debe especificar el motivo para mantener el diseño privado.]")

    # --------------------------------------------------------------------------
    # C.2: VISTA 2 - EDITOR DE ORDEN (NUEVO/EDITAR)
    # --------------------------------------------------------------------------
    elif st.session_state["vista_prod"] == "EDITOR":
        c_h1, c_h2 = st.columns([1, 5])
        if c_h1.button("⬅️ Volver"):
            st.session_state["vista_prod"] = "LISTA"
            st.rerun()
        tit = (
            f"Editando: {st.session_state['editando_orden_cod']}"
            if st.session_state.get("editando_orden_id")
            else "Nueva Orden"
        )
        c_h2.header(tit)

        # 1. CLIENTE Y ENCABEZADO DE ORDEN (CON DISEÑADOR Y CREADOR)
        with st.container(border=True):
            # Fila 1: Selección de Cliente (Igual que antes)
            c1, c2 = st.columns([3, 1])
            clis = (
                supabase.table("clientes")
                .select("id, nombre_completo, cedula_ruc")
                .execute()
                .data
            )
            mapa_cli = {
                f"{c['nombre_completo']} | {c['cedula_ruc']}": c["id"] for c in clis
            }

            idx_sel = 0
            if st.session_state.get("editando_cliente_id"):
                found = next(
                    (
                        k
                        for k, v in mapa_cli.items()
                        if v == st.session_state["editando_cliente_id"]
                    ),
                    None,
                )
                if found in list(mapa_cli.keys()):
                    idx_sel = list(mapa_cli.keys()).index(found) + 1

            sel_cli = c1.selectbox(
                "Cliente", [""] + list(mapa_cli.keys()), index=idx_sel
            )
            if sel_cli:
                st.session_state["editando_cliente_id"] = mapa_cli[sel_cli]

            # Botón Nuevo Cliente (Mantenemos tu lógica existente)
            with c2.popover("➕ Crear Cliente Nuevo", use_container_width=True):
                with st.form("nc_full", clear_on_submit=True):
                    st.markdown("##### Nuevo Cliente")
                    f_ruc = st.text_input("RUC/CI *", key=_prod_widget_key("new_cli_ruc"))
                    f_nom = st.text_input("Nombre *", key=_prod_widget_key("new_cli_nom"))
                    f_tel = st.text_input("Telf")
                    f_ema = st.text_input("Email")
                    f_ciu = st.text_input("Ciudad")
                    try:
                        res_tip = (
                            supabase.table("catalogo_tipos_cliente")
                            .select("nombre")
                            .eq("activo", True)
                            .order("nombre")
                            .execute()
                        )
                        opc_tipo = (
                            [t["nombre"] for t in res_tip.data]
                            if res_tip.data
                            else ["Cliente Final"]
                        )
                    except:
                        opc_tipo = ["Cliente Final"]

                    f_tip = st.selectbox("Tipo", opc_tipo)
                    f_gen = st.selectbox("Género", ["Masculino", "Femenino", "Otro"])

                    if st.form_submit_button("Guardar Cliente"):
                        if f_ruc and f_nom:
                            try:
                                res_c = (
                                    supabase.table("clientes")
                                    .insert(
                                        {
                                            "cedula_ruc": f_ruc.strip(),
                                            "nombre_completo": f_nom.strip().upper(),
                                            "telefono": f_tel,
                                            "email": f_ema,
                                            "ciudad": f_ciu,
                                            "tipo_institucion": f_tip,
                                            "genero": f_gen,
                                        }
                                    )
                                    .execute()
                                )
                                if res_c.data:
                                    st.session_state["editando_cliente_id"] = (
                                        res_c.data[0]["id"]
                                    )
                                    st.success("Cliente guardado correctamente.")
                                    time.sleep(0.5)
                                    st.rerun()
                            except Exception as e:
                                # Atrapamos el error de Supabase y evitamos el colapso rojo
                                st.warning(
                                    "⚠️ No se pudo guardar el cliente. Es muy probable que este RUC/Cédula ya esté registrado en el sistema."
                                )
                        else:
                            st.error("RUC y Nombre obligatorios")

            # --- SECCIÓN: RESPONSABLES Y FECHA DE ENTREGA ---
            st.write("---")
            c_dis, c_fec, c_usu = st.columns([2, 1, 1])

            # 1. Selector de Diseñador
            LISTA_DISENADORES = ["DISEÑADOR 1", "DISEÑADOR 2", "POR ASIGNAR"]
            disenador_sel = c_dis.selectbox("🎨 Diseñador Asignado", LISTA_DISENADORES)

            # 2. Selector de Fecha (Con Validación de Domingo)
            val_fec = st.session_state.get("fecha_entrega_edit", datetime.date.today())
            f_entrega = c_fec.date_input(
                "📅 Fecha Entrega", value=val_fec, format="DD/MM/YYYY"
            )

            # Lógica de bloqueo visual para Domingos (weekday 6)
            es_domingo = False
            if f_entrega.weekday() == 6:
                es_domingo = True
                c_fec.error("⛔ Domingo no laborable")

            # 3. Generado Por
            usuario_logueado = st.session_state.get("nombre_usuario", "Usuario Actual")
            c_usu.text_input("👤 Generado Por", value=usuario_logueado, disabled=True)

        # --- SECCIÓN: GESTIÓN DE ARCHIVOS (CORREGIDO: SIN DUPLICADOS) ---
        st.subheader("Archivos del Pedido")
        c_boc, c_art = st.columns(2)

        # 1. BOCETO
        with c_boc:
            st.info("📌 Boceto Original")
            if st.session_state.get("url_boceto_view"):
                url_b = st.session_state["url_boceto_view"]

                # BARRERA DE SEGURIDAD ABSOLUTA
                if es_imagen_segura(url_b):
                    st.image(url_b, width=200)
                else:
                    st.warning("⚠️ Vista previa no disponible (Es PDF o documento)")
                    st.markdown(
                        f"[🔗 Hacer clic aquí para abrir archivo original]({url_b})"
                    )

                if st.button("🗑️ Eliminar Boceto", key=_prod_widget_key("d_boc")):
                    borrar_img(supabase, url_b)
                    st.session_state["url_boceto_view"] = None
                    if st.session_state.get("editando_orden_id"):
                        supabase.table("ordenes").update(
                            {"url_boceto_vendedora": None}
                        ).eq("id", st.session_state["editando_orden_id"]).execute()
                    st.rerun()
            else:
                boceto_file = st.file_uploader(
                    "Subir Boceto", type=["jpg", "png", "pdf"], key=_prod_widget_key("up_boc")
                )
                if boceto_file:
                    url_b = subir_img(supabase, boceto_file, "bocetos")
                    if url_b:
                        st.session_state["url_boceto_view"] = url_b
                        st.success("Subido correctamente")
                        time.sleep(0.5)
                        st.rerun()

        # 2. DISEÑO FINAL
        with c_art:
            st.success("🎨 Diseño Final")
            if st.session_state.get("url_diseno_view"):
                url_a = st.session_state["url_diseno_view"]

                # BARRERA DE SEGURIDAD ABSOLUTA
                if es_imagen_segura(url_a):
                    st.image(url_a, width=200)
                else:
                    st.warning("⚠️ Vista previa no disponible (Es PDF o documento)")
                    st.markdown(
                        f"[🔗 Hacer clic aquí para abrir archivo original]({url_a})"
                    )

                if st.button("🗑️ Eliminar Diseño", key=_prod_widget_key("d_art")):
                    borrar_img(supabase, url_a)
                    st.session_state["url_diseno_view"] = None
                    if st.session_state.get("editando_orden_id"):
                        supabase.table("ordenes").update({"url_arte_final": None}).eq(
                            "id", st.session_state["editando_orden_id"]
                        ).execute()
                    st.rerun()
            else:
                arte_file = st.file_uploader(
                    "Cargar Diseño Final", type=["jpg", "png", "pdf"], key=_prod_widget_key("up_art")
                )
                if arte_file:
                    url_a = subir_img(supabase, arte_file, "artes")
                    if url_a:
                        st.session_state["url_diseno_view"] = url_a
                        st.success("Subido correctamente")
                        time.sleep(0.5)
                        st.rerun()

        # --- SECCIÓN: BÚSQUEDA DE PRODUCTOS (CORREGIDO: MEMORIA PERSISTENTE) ---
        st.write("---")
        st.subheader("Detalle Productos")
        cache = st.session_state["form_data_cache"]

        with st.container(border=True):
            fam = st.selectbox(
                "Familia",
                [
                    "UNIFORME COMPLETO",
                    "PRENDA SUPERIOR",
                    "PANTALONETA",
                    "IMPRESION",
                    "GENERICO",
                ],
            )

            with st.expander("🔍 Filtros de Búsqueda (Catálogo)", expanded=True):
                prods_raw = (
                    supabase.table("productos_catalogo")
                    .select("*")
                    .eq("activo", True)
                    .execute()
                    .data
                )
                df_p = pd.DataFrame(prods_raw)

                # --- LÓGICA DE AUTO-SELECCIÓN (RESTAURACIÓN) ---
                idx_p_def = 0
                idx_t_def = 0
                idx_cat_def = 0
                idx_tp_def = 0

                # Recuperamos la memoria (IMPORTANTE: NO LA BORRAMOS AQUÍ)
                restore_pid = st.session_state.get("restore_product_id")

                if restore_pid:
                    prod_row = df_p[df_p["id"] == restore_pid]
                    if not prod_row.empty:
                        prod_data = prod_row.iloc[0]
                        # Restaurar indices de filtros
                        list_tp = ["Todos"] + sorted(
                            list(df_p["tipo_prenda"].dropna().unique())
                        )
                        if prod_data["tipo_prenda"] in list_tp:
                            idx_tp_def = list_tp.index(prod_data["tipo_prenda"])

                        cat_temp = sorted(
                            list(
                                df_p[df_p["tipo_prenda"] == prod_data["tipo_prenda"]][
                                    "linea_categoria"
                                ].unique()
                            )
                        )
                        list_cat = ["Todos"] + cat_temp
                        if prod_data["linea_categoria"] in list_cat:
                            idx_cat_def = list_cat.index(prod_data["linea_categoria"])
                # -----------------------------------------------

                cf1, cf2, cf3 = st.columns(3)
                tp = cf1.selectbox(
                    "Prenda",
                    ["Todos"] + sorted(list(df_p["tipo_prenda"].dropna().unique())),
                    index=idx_tp_def,
                )

                df_filtrado_cat = (
                    df_p if tp == "Todos" else df_p[df_p["tipo_prenda"] == tp]
                )
                cat = cf2.selectbox(
                    "Categoría",
                    ["Todos"]
                    + sorted(
                        list(df_filtrado_cat["linea_categoria"].dropna().unique())
                    ),
                    index=idx_cat_def,
                )
                eda = cf3.selectbox(
                    "Edad",
                    ["Todos"] + sorted(list(df_p["grupo_edad"].dropna().unique())),
                )

                ck1, ck2, ck3, ck4 = st.columns([1, 1, 1, 2])
                s_sub = ck1.checkbox("Solo Sublimado")
                s_dtf = ck2.checkbox("Solo DTF")
                s_bor = ck3.checkbox("Solo Bordado")
                txt_p = ck4.text_input("Buscar texto...", placeholder="Cód o Nombre")

                df_fin = df_p.copy()
                if tp != "Todos":
                    df_fin = df_fin[df_fin["tipo_prenda"] == tp]
                if cat != "Todos":
                    df_fin = df_fin[df_fin["linea_categoria"] == cat]
                if eda != "Todos":
                    df_fin = df_fin[df_fin["grupo_edad"] == eda]
                if s_sub:
                    df_fin = df_fin[df_fin["requiere_sublimado"] == True]
                if s_dtf:
                    df_fin = df_fin[df_fin["requiere_dtf"] == True]
                if s_bor:
                    df_fin = df_fin[df_fin["requiere_bordado"] == True]
                if txt_p:
                    df_fin = df_fin[
                        df_fin["descripcion"].str.contains(txt_p, case=False)
                        | df_fin["codigo_referencia"].str.contains(txt_p, case=False)
                    ]

                mapa_p = {
                    f"{r['codigo_referencia']} | {r['descripcion']}": r
                    for r in df_fin.to_dict("records")
                }

                # Restaurar selección de producto
                idx_prod_sel = 0
                if restore_pid:
                    for k, v in mapa_p.items():
                        if v["id"] == restore_pid:
                            idx_prod_sel = list(mapa_p.keys()).index(k)
                            break

                sel_p_key = st.selectbox(
                    "Seleccione el producto filtrado",
                    list(mapa_p.keys()),
                    index=idx_prod_sel,
                )
                prod_obj = mapa_p[sel_p_key] if sel_p_key else None

                # --- CONFIGURACIÓN DE TELA (INSUMOS) ---
                if prod_obj:
                    st.markdown("##### Configuración de Materiales")
                    try:
                        insumos_db = (
                            supabase.table("insumos")
                            .select("*")
                            .eq("activo", True)
                            .execute()
                            .data
                        )
                        df_ins = pd.DataFrame(insumos_db)
                        df_telas = df_ins[
                            df_ins["categoria"].str.contains(
                                "TELA", case=False, na=False
                            )
                        ]
                        if not df_telas.empty:
                            mapa_telas = {
                                row["nombre"]: row["id"]
                                for _, row in df_telas.iterrows()
                            }

                            # [Seguro]: Inyectamos la opción nula manteniendo el placeholder
                            opcion_nula = "Ninguna / Sustrato del Cliente"
                            lista_telas = ["Seleccionar...", opcion_nula] + sorted(
                                list(mapa_telas.keys())
                            )

                            idx_tela_sel = 0
                            restore_fid = st.session_state.get("restore_fabric_id")
                            if restore_fid:
                                nombre_tela = next(
                                    (
                                        k
                                        for k, v in mapa_telas.items()
                                        if v == restore_fid
                                    ),
                                    None,
                                )
                                if nombre_tela in lista_telas:
                                    idx_tela_sel = lista_telas.index(nombre_tela)

                            sel_t = st.selectbox(
                                "🧶 Seleccionar Tela", lista_telas, index=idx_tela_sel
                            )

                            # [Seguro]: Si eligen "Seleccionar..." o "Ninguna", el ID que va a Supabase será None (Null)
                            id_t = (
                                mapa_telas[sel_t]
                                if sel_t not in ["Seleccionar...", opcion_nula]
                                else None
                            )
                        else:
                            st.warning("No hay telas en Insumos")
                            id_t = None
                    except:
                        id_t = None

            # --- SECCIÓN: CONFIGURACIÓN DE PRECIO (MANTENIDA) ---
            if prod_obj:
                c1, c2, c3 = st.columns(3)

                # 1. Selector de Tarifa con Deducción Inteligente
                tarifa_sel_def = 0  # Unitario por defecto

                restore_price = st.session_state.get("restore_price")
                if restore_price is not None:
                    if float(restore_price) == float(
                        prod_obj.get("precio_unitario", 0)
                    ):
                        tarifa_sel_def = 0
                    elif float(restore_price) == float(
                        prod_obj.get("precio_docena", 0)
                    ):
                        tarifa_sel_def = 1
                    elif float(restore_price) == float(
                        prod_obj.get("precio_mayorista", 0)
                    ):
                        tarifa_sel_def = 2
                    else:
                        tarifa_sel_def = 3  # Manual

                # --- NUEVO: Agregamos la opción de Obsequio ---
                opciones_tarifa = [
                    "Unitario",
                    "Docena",
                    "Mayorista",
                    "Manual",
                    "Obsequio / Cortesía",
                ]

                # Para que al editar reconozca si era obsequio
                if (
                    restore_price is not None
                    and float(restore_price) == 0.0
                    and tarifa_sel_def == 3
                ):
                    tarifa_sel_def = 4  # Índice de "Obsequio"

                tarifa_sel = c1.selectbox(
                    "Tarifa",
                    opciones_tarifa,
                    index=tarifa_sel_def,
                    key=_prod_widget_key(f"tar_sel_{prod_obj['id']}"),
                )

                # 2. Cálculo del Precio Base
                precio_base = 0.0
                es_manual = False

                restore_price = st.session_state.get("restore_price")

                if tarifa_sel == "Unitario":
                    precio_base = float(prod_obj.get("precio_unitario", 0))
                elif tarifa_sel == "Docena":
                    precio_base = float(prod_obj.get("precio_docena", 0))
                elif tarifa_sel == "Mayorista":
                    precio_base = float(prod_obj.get("precio_mayorista", 0))
                elif tarifa_sel == "Obsequio / Cortesía":
                    precio_base = 0.0
                    es_manual = False  # Se bloquea en $0.00 automáticamente
                else:
                    es_manual = True
                    if restore_price is not None and tarifa_sel_def != 4:
                        precio_base = float(restore_price)
                    else:
                        precio_base = st.session_state.get(
                            _prod_widget_key(f'p_man_val_{prod_obj["id"]}'),
                            float(prod_obj.get("precio_unitario", 0)),
                        )

                # 3. Input de Precio
                if not es_manual:
                    # Si venimos de editar y el precio coincide, perfecto. Si no, manda la tarifa.
                    prec = c2.number_input(
                        "Precio Final",
                        value=precio_base,
                        format="%.2f",
                        disabled=True,
                        key=_prod_widget_key(f"p_auto_{prod_obj['id']}_{tarifa_sel}"),
                    )
                else:
                    prec = c2.number_input(
                        "Precio Final (Manual)",
                        value=precio_base,
                        format="%.2f",
                        disabled=False,
                        key=_prod_widget_key(f"p_man_{prod_obj['id']}"),
                    )
                    st.session_state[_prod_widget_key(f'p_man_val_{prod_obj["id"]}')] = prec

                # 4. PIN de autorización (valor centralizado en secrets, no hardcodeado)
                auto = True
                if es_manual:
                    pin = c3.text_input(
                        "PIN Autorización", type="password", key=_prod_widget_key(f"pin_{prod_obj['id']}")
                    )
                    pin_ok = False
                    try:
                        pin_ok = bool(pin) and pin == st.secrets["admin"]["pin_gerencia"]
                    except Exception:
                        pin_ok = False
                    if pin_ok:
                        c3.success("OK")
                        auto = True
                    else:
                        c3.warning("Requiere PIN")
                        auto = False

            # ==============================================================================
            # BLOQUE: MATRIZ DE DATOS DINÁMICA (CORREGIDA: ORDEN DE COLUMNAS)
            # ==============================================================================
            if prod_obj:
                # 1. Listas
                LISTA_TALLAS = [
                    "24",
                    "26",
                    "28",
                    "30",
                    "32",
                    "34",
                    "36",
                    "38",
                    "40",
                    "42",
                    "XS",
                    "S",
                    "M",
                    "L",
                    "XL",
                    "2XL",
                    "3XL",
                    "4XL",
                    "5XL",
                    "6XL",
                    "7XL",
                    "8XL",
                    "9XL",
                ]
                TALLAS_POLIN = ["4-6", "6-8", "8-10", "10-12"]

                # 2. Configuración de Visibilidad (Banderas)
                ver_cam = False
                ver_short = False
                ver_polin = False
                ver_arq = False
                ver_cuello = False
                ver_nombre = True
                ver_medidas = False
                ver_calandra = False
                ver_cant = True
                ver_genero = True
                ver_acabado = False

                if fam == "UNIFORME COMPLETO":
                    ver_cam = True
                    ver_short = True
                    ver_polin = True
                    ver_arq = True
                    ver_cuello = True
                elif fam == "PRENDA SUPERIOR":
                    ver_cam = True
                    ver_arq = True
                    ver_cuello = True
                elif fam == "PANTALONETA":
                    ver_short = True
                    ver_nombre = False
                elif fam == "IMPRESION":
                    ver_nombre = False
                    ver_medidas = True
                    ver_calandra = True
                    ver_genero = False
                    ver_acabado = True
                elif fam == "GENERICO":
                    ver_nombre = False
                    ver_cant = True
                    ver_genero = False
                    ver_acabado = True

                # 3. Inicialización de la Matriz
                if (
                    "df_temp_matriz" not in st.session_state
                    or st.session_state.get("reset_matrix_key_trigger")
                    or st.session_state.get("last_fam") != fam
                ):
                    filas = []
                    for _ in range(10):
                        filas.append(
                            {
                                "Cantidad": 1,
                                "Camiseta": None,
                                "Pantaloneta": None,
                                "Tipo Cuello": "",
                                "Ancho (m)": 0.0,
                                "Largo (m)": 0.0,
                                "Calandrar": False,
                                "Nombre": "",
                                "Numero": "",
                                "Talla Polin": None,
                                "Color Polin": "",
                                "Arquero": False,
                                "Genero": None,
                                "Acabado": "",
                                "Obs": "",
                            }
                        )
                    st.session_state["df_temp_matriz"] = pd.DataFrame(filas)
                    st.session_state["reset_matrix_key_trigger"] = False
                    st.session_state["last_fam"] = fam

                # 4. Configuración Visual de Columnas
                cols_cfg = {
                    "Nombre": st.column_config.TextColumn(
                        "Nombre Jugador", width="medium"
                    ),
                    "Numero": st.column_config.TextColumn("Dorsal", width="small"),
                    "Genero": st.column_config.SelectboxColumn(
                        "Género",
                        options=["Masculino", "Femenino", "BVD-Hombre", "BVD-Mujer"],
                    ),
                    "Acabado": st.column_config.TextColumn("Acabado"),
                    "Obs": st.column_config.TextColumn("Observación"),
                    "Tipo Cuello": st.column_config.TextColumn(
                        "Tipo Cuello", width="small"
                    ),
                    "Ancho (m)": st.column_config.NumberColumn(
                        "Ancho (m)", format="%.2f", min_value=0.0
                    ),
                    "Largo (m)": st.column_config.NumberColumn(
                        "Largo (m)", format="%.2f", min_value=0.0
                    ),
                    "Calandrar": st.column_config.CheckboxColumn("¿Calandra?"),
                    "Cantidad": st.column_config.NumberColumn(
                        "Cant.", min_value=0.01, step=0.01, format="%.2f"
                    ),
                }

                # Armamos el orden de columnas dinámicamente
                columnas_orden = []

                if ver_cant:
                    columnas_orden.append("Cantidad")

                if ver_cam:
                    cols_cfg["Camiseta"] = st.column_config.SelectboxColumn(
                        "Talla Sup.", options=LISTA_TALLAS
                    )
                    columnas_orden.append("Camiseta")

                if ver_short:
                    cols_cfg["Pantaloneta"] = st.column_config.SelectboxColumn(
                        "Talla Inf.", options=LISTA_TALLAS
                    )
                    columnas_orden.append("Pantaloneta")

                if ver_medidas:
                    columnas_orden.extend(["Ancho (m)", "Largo (m)"])
                if ver_calandra:
                    columnas_orden.append("Calandrar")

                if ver_nombre:
                    columnas_orden.extend(["Nombre", "Numero"])

                if ver_polin:
                    cols_cfg["Talla Polin"] = st.column_config.SelectboxColumn(
                        "Polín", options=TALLAS_POLIN
                    )
                    cols_cfg["Color Polin"] = st.column_config.TextColumn("Color P.")
                    columnas_orden.extend(["Talla Polin", "Color Polin"])

                if ver_arq:
                    cols_cfg["Arquero"] = st.column_config.CheckboxColumn("¿Arq?")
                    columnas_orden.append("Arquero")

                if ver_genero:
                    columnas_orden.append("Genero")
                if ver_acabado:
                    columnas_orden.append("Acabado")

                if ver_cuello:
                    columnas_orden.append("Tipo Cuello")

                columnas_orden.append("Obs")

                # Crea un contenedor estable
                with st.container(key=_prod_widget_key("contenedor_editor_matriz")):
                    edit_df = st.data_editor(
                        st.session_state["df_temp_matriz"],
                        column_order=columnas_orden,
                        column_config=cols_cfg,
                        num_rows="dynamic",
                        use_container_width=True,
                        key=_prod_widget_key(f"ed_{st.session_state['reset_matrix_key']}"),
                    )

                    # --- BOTÓN PARA AUTORELLENAR POLINES (SOLO UNIFORME COMPLETO) ---
                    if fam == "UNIFORME COMPLETO":
                        col_auto, col_btn, col_check = st.columns([1, 1, 2])
                        if col_auto.button(
                            "🔄 Autollenar Polines", use_container_width=True
                        ):
                            # Usamos edit_df (el DataFrame actualizado del data_editor)
                            df_actual = edit_df.copy()
                            col_talla = None
                            posibles_nombres = [
                                "Camiseta",
                                "Talla Sup.",
                                "Talla Superior",
                                "Talla S.",
                                "Talla",
                            ]
                            for nombre in posibles_nombres:
                                if nombre in df_actual.columns:
                                    col_talla = nombre
                                    break
                            if col_talla is None:
                                st.error(
                                    f"❌ No se encontró la columna de talla superior. Columnas disponibles: {', '.join(df_actual.columns)}"
                                )
                            else:

                                def mapear_polin(talla):
                                    if talla is None or str(talla).strip() == "":
                                        return None
                                    talla_str = str(talla).strip().upper()
                                    if talla_str.isdigit():
                                        num = int(talla_str)
                                        if 24 <= num <= 30:
                                            return "4-6"
                                        elif 32 <= num <= 34:
                                            return "6-8"
                                        elif 36 <= num <= 42:
                                            return "8-10"
                                    if talla_str in [
                                        "XS",
                                        "S",
                                        "M",
                                        "L",
                                        "XL",
                                        "2XL",
                                        "3XL",
                                        "4XL",
                                        "5XL",
                                        "6XL",
                                        "7XL",
                                        "8XL",
                                        "9XL",
                                    ]:
                                        return "10-12"
                                    return None

                                actualizadas = 0
                                for idx, row in df_actual.iterrows():
                                    talla = row.get(col_talla)
                                    if talla is not None and str(talla).strip() != "":
                                        sugerido = mapear_polin(talla)
                                        if sugerido:
                                            df_actual.at[idx, "Talla Polin"] = sugerido
                                            actualizadas += 1

                                if actualizadas > 0:
                                    st.session_state["df_temp_matriz"] = df_actual
                                    st.toast(
                                        f"✅ {actualizadas} filas actualizadas con el polín sugerido.",
                                        icon="🔄",
                                    )
                                    st.rerun()
                                else:
                                    st.warning(
                                        f"⚠️ No se encontraron tallas válidas en la columna '{col_talla}'. Asegúrate de ingresar tallas como 'S', 'M', '34', '40', etc."
                                    )
                    else:
                        col_btn, col_check = st.columns([2, 2])

                    # 5. Validación y Guardado
                    permitir_dups = col_check.checkbox("⚠️ Autorizar duplicados")

                    if col_btn.button(
                        "➕ Agregar al Resumen", use_container_width=True
                    ):
                        # Filtro inteligente (usando edit_df actualizado)
                        condicion = pd.Series(
                            [False] * len(edit_df), index=edit_df.index
                        )

                        if ver_cam:
                            condicion |= edit_df["Camiseta"].notna()
                        if ver_short:
                            condicion |= edit_df["Pantaloneta"].notna()
                        if ver_medidas:
                            condicion |= edit_df["Largo (m)"] > 0
                        if ver_nombre:
                            condicion |= edit_df["Nombre"].str.strip() != ""
                        if fam == "GENERICO":
                            condicion |= edit_df["Cantidad"] > 0

                        df_final = edit_df[condicion].copy()

                        if df_final.empty:
                            st.error(
                                "⚠️ Debe ingresar datos válidos (Tallas, Largo o Cantidad) para continuar."
                            )
                        else:
                            errores = []
                            if ver_nombre:
                                nombres = df_final[
                                    df_final["Nombre"].str.strip() != ""
                                ]["Nombre"]
                                if nombres.duplicated().any():
                                    errores.append(
                                        f"Nombres repetidos: {set(nombres[nombres.duplicated()].tolist())}"
                                    )

                            if errores and not permitir_dups:
                                st.error("⛔ ERROR DE DUPLICADOS:")
                                for e in errores:
                                    st.write(f"- {e}")
                            else:
                                # Cálculo de cantidad
                                cantidad_grupo = 0.0
                                if ver_medidas:
                                    cantidad_grupo = (
                                        df_final["Largo (m)"] * df_final["Cantidad"]
                                    ).sum()
                                elif ver_cant:
                                    cantidad_grupo = df_final["Cantidad"].sum()
                                else:
                                    cantidad_grupo = len(df_final)

                                # --- MAPEO A BASE DE DATOS ---
                                detalles_db = []
                                for _, r in df_final.iterrows():
                                    cant_bruta = r.get("Cantidad", 1.0)
                                    cant = (
                                        1.0
                                        if pd.isna(cant_bruta)
                                        else float(cant_bruta)
                                    )

                                    ancho = r.get("Ancho (m)", 0.0)
                                    ancho = 0.0 if pd.isna(ancho) else float(ancho)

                                    alto = r.get("Largo (m)", 0.0)
                                    alto = 0.0 if pd.isna(alto) else float(alto)

                                    detalles_db.append(
                                        {
                                            "talla_superior": (
                                                None
                                                if pd.isna(r.get("Camiseta"))
                                                else r.get("Camiseta")
                                            ),
                                            "talla_inferior": (
                                                None
                                                if pd.isna(r.get("Pantaloneta"))
                                                else r.get("Pantaloneta")
                                            ),
                                            "nombre_jugador": (
                                                ""
                                                if pd.isna(r.get("Nombre"))
                                                else r.get("Nombre", "")
                                            ),
                                            "numero_dorsal": (
                                                ""
                                                if pd.isna(r.get("Numero"))
                                                else r.get("Numero", "")
                                            ),
                                            "talla_polines": (
                                                None
                                                if pd.isna(r.get("Talla Polin"))
                                                else r.get("Talla Polin")
                                            ),
                                            "color_polines": (
                                                ""
                                                if pd.isna(r.get("Color Polin"))
                                                else r.get("Color Polin", "")
                                            ),
                                            "es_arquero": (
                                                False
                                                if pd.isna(r.get("Arquero"))
                                                else r.get("Arquero", False)
                                            ),
                                            "genero": (
                                                None
                                                if pd.isna(r.get("Genero"))
                                                else r.get("Genero")
                                            ),
                                            "observacion_individual": (
                                                ""
                                                if pd.isna(r.get("Obs"))
                                                else r.get("Obs", "")
                                            ),
                                            "tipo_cuello_texto": (
                                                ""
                                                if pd.isna(r.get("Tipo Cuello"))
                                                else r.get("Tipo Cuello", "")
                                            ),
                                            "ancho_cm": ancho,
                                            "alto_cm": alto,
                                            "calandra_si_no": (
                                                False
                                                if pd.isna(r.get("Calandrar"))
                                                else r.get("Calandrar", False)
                                            ),
                                            "acabado": (
                                                ""
                                                if pd.isna(r.get("Acabado"))
                                                else r.get("Acabado", "")
                                            ),
                                            "_cantidad_manual": cant,
                                        }
                                    )

                                st.session_state["prod_items"].append(
                                    {
                                        "familia": fam,
                                        "obj_p": prod_obj,
                                        "id_tela": id_t,
                                        "detalles": detalles_db,
                                        "precio_venta": prec,
                                        "cantidad_total_cobro": cantidad_grupo,
                                    }
                                )

                                st.session_state["restore_product_id"] = None
                                st.session_state["restore_fabric_id"] = None
                                st.session_state["restore_price"] = None

                                st.session_state["reset_matrix_key_trigger"] = True
                                st.session_state["reset_matrix_key"] += 1
                                st.rerun()

        # ==============================================================================
        # BLOQUE 4: RESUMEN Y GUARDADO (CON EDICIÓN CORREGIDA)
        # ==============================================================================
        if st.session_state["prod_items"]:
            st.divider()
            st.subheader("📋 Resumen de la Orden")

            tot = 0.0

            # Iteramos sobre los items guardados
            for i, it in enumerate(st.session_state["prod_items"]):
                # USAMOS LA CANTIDAD CALCULADA (Metros o Unidades)
                cant = it.get("cantidad_total_cobro", len(it["detalles"]))
                sub = cant * float(it["precio_venta"])
                tot += sub

                # Etiqueta inteligente
                unidad_txt = "u"
                if "IMPRESION" in it["familia"]:
                    unidad_txt = "m"

                titulo_item = f"📦 {it['obj_p']['descripcion']} ({cant:.2f} {unidad_txt}) - ${sub:.2f}"

                with st.expander(titulo_item, expanded=False):
                    df_resumen = pd.DataFrame(it["detalles"])

                    # 1. Renombrar columnas
                    renombres = {
                        "_cantidad_manual": "Cant.",
                        "talla_superior": "T. Sup",
                        "talla_inferior": "T. Inf",
                        "nombre_jugador": "Nombre",
                        "numero_dorsal": "Dorsal",
                        "talla_polines": "Polín",
                        "color_polines": "Color Polín",
                        "es_arquero": "¿Arq?",
                        "genero": "Género",
                        "tipo_cuello_texto": "Cuello",
                        "ancho_cm": "Ancho (m)",
                        "alto_cm": "Largo (m)",
                        "acabado": "Acabado",
                        "calandra_si_no": "¿Calandra?",
                        "observacion_individual": "Obs.",
                    }
                    df_resumen = df_resumen.rename(columns=renombres)

                    # 2. Filtrar columnas según familia
                    fam_resumen = str(it.get("familia", "GENERICO")).strip().upper()
                    cols_permitidas = ["Cant."]

                    if fam_resumen == "UNIFORME COMPLETO":
                        cols_permitidas.extend(
                            [
                                "T. Sup",
                                "T. Inf",
                                "Nombre",
                                "Dorsal",
                                "Polín",
                                "Color Polín",
                                "¿Arq?",
                                "Género",
                                "Cuello",
                            ]
                        )
                    elif fam_resumen == "PRENDA SUPERIOR":
                        cols_permitidas.extend(
                            ["T. Sup", "Nombre", "Dorsal", "¿Arq?", "Género", "Cuello"]
                        )
                    elif fam_resumen == "PANTALONETA":
                        cols_permitidas.extend(["T. Inf", "Dorsal"])
                    elif fam_resumen == "IMPRESION":
                        cols_permitidas.extend(
                            ["Ancho (m)", "Largo (m)", "Acabado", "¿Calandra?"]
                        )
                    else:  # GENERICO
                        cols_permitidas.extend(["Acabado"])

                    cols_permitidas.append("Obs.")

                    # 3. Aplicar el filtro base
                    cols_finales = [
                        c for c in cols_permitidas if c in df_resumen.columns
                    ]
                    df_resumen_filtrado = df_resumen[cols_finales].copy()

                    # 4. SUPER FILTRO: Eliminar columnas 100% vacías (Evita errores de UI en Streamlit)
                    df_resumen_filtrado = df_resumen_filtrado.replace(
                        ["", "None", "NaN", "nan", None], pd.NA
                    )
                    df_resumen_filtrado = df_resumen_filtrado.dropna(axis=1, how="all")
                    df_resumen_filtrado = df_resumen_filtrado.fillna("")

                    # 5. Renderizamos el dataframe ya bonito, filtrado y pulido
                    # --- NUEVO: RESALTADO AMARILLO PARA ARQUEROS ---
                    def resaltar_arquero(row):
                        # Si la columna existe y la casilla está marcada (True)
                        if "¿Arq?" in row.index and row["¿Arq?"] == True:
                            return ["background-color: #FFF2CC; color: black"] * len(
                                row
                            )  # Amarillo suave
                        return [""] * len(row)

                    # Aplicamos el estilo al dataframe antes de renderizarlo
                    df_estilizado = df_resumen_filtrado.style.apply(
                        resaltar_arquero, axis=1
                    )
                    st.dataframe(df_estilizado, use_container_width=True)

                    col_edit, col_del = st.columns([1, 5])

                    # --- BOTÓN EDITAR (RECUPERACIÓN COMPLETA INCLUYENDO ACABADO) ---
                    if col_edit.button("✏️ Editar", key=_prod_widget_key(f"btn_edit_{i}")):
                        # 1. Recuperar Metadata
                        st.session_state["restore_product_id"] = it["obj_p"]["id"]
                        st.session_state["restore_fabric_id"] = it["id_tela"]
                        st.session_state["restore_price"] = it["precio_venta"]

                        # 2. Recuperar Datos de Filas
                        datos_recuperados = []
                        for row in it["detalles"]:
                            datos_recuperados.append(
                                {
                                    "Camiseta": row.get("talla_superior"),
                                    "Pantaloneta": row.get("talla_inferior"),
                                    "Nombre": row.get("nombre_jugador"),
                                    "Numero": row.get("numero_dorsal"),
                                    "Talla Polin": row.get("talla_polines"),
                                    "Color Polin": row.get("color_polines"),
                                    "Arquero": row.get("es_arquero"),
                                    "Genero": row.get("genero"),
                                    "Obs": row.get("observacion_individual"),
                                    "Tipo Cuello": row.get("tipo_cuello_texto", ""),
                                    "Ancho (m)": row.get("ancho_cm", 0.0),
                                    "Largo (m)": row.get("alto_cm", 0.0),
                                    "Calandrar": row.get("calandra_si_no", False),
                                    "Acabado": row.get(
                                        "acabado", ""
                                    ),  # RECUPERAR ACABADO
                                    "Cantidad": row.get("_cantidad_manual", 1),
                                }
                            )

                        # Rellenar vacíos
                        while len(datos_recuperados) < 10:
                            datos_recuperados.append(
                                {
                                    "Cantidad": 1,
                                    "Camiseta": None,
                                    "Pantaloneta": None,
                                    "Tipo Cuello": "",
                                    "Ancho (m)": 0.0,
                                    "Largo (m)": 0.0,
                                    "Calandrar": False,
                                    "Nombre": "",
                                    "Numero": "",
                                    "Talla Polin": None,
                                    "Color Polin": "",
                                    "Arquero": False,
                                    "Genero": None,
                                    "Acabado": "",
                                    "Obs": "",
                                }
                            )

                        # 3. Cargar
                        st.session_state["df_temp_matriz"] = pd.DataFrame(
                            datos_recuperados
                        )
                        st.session_state["prod_items"].pop(i)

                        # 4. Recargar
                        st.session_state["reset_matrix_key"] += 1
                        st.toast("Datos cargados para edición.", icon="✏️")
                        time.sleep(0.5)
                        st.rerun()

                    # --- NUEVO: BOTÓN ELIMINAR ---
                    if col_del.button(
                        "🗑️ Eliminar Grupo", type="primary", key=_prod_widget_key(f"btn_del_item_{i}")
                    ):
                        st.session_state["prod_items"].pop(i)
                        st.toast("Productos eliminados del resumen", icon="🗑️")
                        st.rerun()

            # ==========================================
            # SECCIÓN FINANZAS Y OBSERVACIONES
            # ==========================================
            st.divider()

            es_edicion_ui = True if st.session_state.get("editando_orden_id") else False

            c_fin, c_obs = st.columns([1.5, 2])

            # --- VARIABLES POR DEFECTO PARA LA BASE DE DATOS ---
            metodo_pago = "Efectivo"
            banco_destino = None
            num_ref = None
            detalle_cambios_txt = ""

            with c_fin:
                st.markdown("### 💰 Finanzas de la Orden")

                mnt = st.number_input(
                    "Abono Inicial ($)",
                    value=0.0,
                    max_value=float(tot),
                    disabled=es_edicion_ui,
                    help=(
                        "Los pagos adicionales se registran en Finanzas."
                        if es_edicion_ui
                        else ""
                    ),
                )

                # Total y Saldo dinámicos
                saldo_restante = tot - mnt
                col_t, col_s = st.columns(2)
                col_t.metric("Total Orden", f"${tot:.2f}")
                col_s.metric("Saldo Pendiente", f"${saldo_restante:.2f}")

                # --- NUEVO: DETALLES DEL PAGO (Solo en creacion y con dinero) ---
                if mnt > 0 and not es_edicion_ui:
                    metodo_pago = st.selectbox(
                        "Método de Pago",
                        ["Efectivo", "Transferencia", "Tarjeta", "Otro"],
                    )
                    if metodo_pago in ["Transferencia"]:
                        b_col1, b_col2 = st.columns(2)
                        banco_destino = b_col1.selectbox(
                            "Banco Destino",
                            [
                                "Seleccionar...",
                                "JEP",
                                "Pichincha",
                                "Pacifico",
                                "Austro",
                                "Otro",
                            ],
                        )
                        num_ref = b_col2.text_input("Núm. Comprobante")

            with c_obs:
                st.markdown("### 📝 Notas y Actualizaciones")

                # --- NUEVO: Campo aislado para facturación ---
                clave_notas = _prod_widget_key("notas_facturacion")
                if clave_notas not in st.session_state:
                    st.session_state[clave_notas] = _prod_texto_nota(
                        st.session_state.get("editando_notas_fac", "")
                    )
                notas_fac = st.text_area(
                    "🧾 Notas de Facturación (SRI)",
                    key=clave_notas,
                    on_change=_prod_recordar_nota,
                    args=("editando_notas_fac", clave_notas),
                    height=60,
                    help="Instrucciones sobre cómo emitir la factura. Visible también en Facturación.",
                )

                clave_obs = _prod_widget_key("observaciones_generales")
                if clave_obs not in st.session_state:
                    st.session_state[clave_obs] = _prod_texto_nota(
                        st.session_state.get("editando_obs_g", "")
                    )
                obs_g = st.text_area(
                    "Observaciones Generales del Taller",
                    key=clave_obs,
                    on_change=_prod_recordar_nota,
                    args=("editando_obs_g", clave_obs),
                    height=100,
                    placeholder="Escriba aquí notas de confección o instrucciones generales...",
                )

                # --- NUEVO: MOTIVO DE EDICIÓN ---
                if es_edicion_ui:
                    st.warning("⚠️ Estás editando una orden existente.")
                    detalle_cambios_txt = st.text_area(
                        "¿Qué cambios realizaste? (Obligatorio para notificar a diseño)",
                        key=_prod_widget_key("detalle_cambios"),
                        placeholder="Ej: Se cambió la talla del jugador X, o se cambió el cuello...",
                        height=100,
                    )

            # Lógica de bloqueo (Domingo o falta justificar cambio)
            btn_disabled = False
            if locals().get("es_domingo"):
                btn_disabled = True
            if es_edicion_ui and not detalle_cambios_txt.strip():
                btn_disabled = (
                    True  # Obliga a la vendedora a escribir algo si está editando
                )

            # El bloqueo pertenece a este editor, no a otras órdenes ni sesiones.
            clave_guardado = _prod_widget_key("guardado_iniciado")
            guardado_iniciado = st.session_state.get(clave_guardado, False)
            orden_real_en_prueba = (
                isinstance(supabase, _ProdPrueba)
                and es_edicion_ui
                and int(st.session_state["editando_orden_id"]) > 0
            )
            if orden_real_en_prueba:
                st.caption("Modo prueba: las órdenes reales solo se pueden consultar.")
            if guardado_iniciado:
                st.warning("Este guardado ya se inició. Si hubo un error, verifica el historial antes de crear otra orden.")
            if st.button(
                "💾 GUARDAR ORDEN",
                type="primary",
                use_container_width=True,
                key=_prod_widget_key("guardar_orden"),
                disabled=btn_disabled or guardado_iniciado or orden_real_en_prueba,
            ):
                # --- VALIDACIÓN DE CLIENTE OBLIGATORIO ---
                if not st.session_state.get("editando_cliente_id"):
                    st.error(
                        "⚠️ **Debes seleccionar un cliente** antes de guardar la orden. Por favor, elige un cliente de la lista o crea uno nuevo."
                    )
                    st.stop()  # Detiene la ejecución del callback

                if not st.session_state["prod_items"] or any(
                    not it.get("detalles") for it in st.session_state["prod_items"]
                ):
                    st.error("Agrega productos con sus detalles antes de guardar.")
                    st.stop()
                if st.session_state.get(clave_guardado) or orden_real_en_prueba:
                    st.stop()
                # No volver a ejecutar el guardado si llega un segundo clic.
                # Mantener el bloqueo ante errores evita reintentar una escritura incierta.
                st.session_state[clave_guardado] = True
                try:
                    # 1. Definir si es NUEVA o EDICIÓN
                    es_edicion = (
                        True if st.session_state.get("editando_orden_id") else False
                    )
                    cod = (
                        st.session_state["editando_orden_cod"]
                        if es_edicion
                        else cod_ord(supabase)
                    )

                    fecha_final = (
                        str(f_entrega)
                        if "f_entrega" in locals()
                        else str(datetime.date.today())
                    )

                    # --- FILTRO ANTI-NAN --- (Limpiamos las variables que Pandas ensucia)
                    url_boc = st.session_state.get("url_boceto_view")
                    url_art = st.session_state.get("url_diseno_view")

                    # 2. Datos Base (Comunes para ambas acciones)
                    cab = {
                        "codigo_orden": str(cod),
                        # PURIFICACIÓN: Convertir a int nativo si existe, sino None
                        "cliente_id": (
                            int(st.session_state["editando_cliente_id"])
                            if st.session_state.get("editando_cliente_id")
                            else None
                        ),
                        "fecha_entrega": str(fecha_final),
                        "total_estimado": float(tot) if pd.notna(tot) else 0.0,
                        "abono_inicial": float(mnt) if pd.notna(mnt) else 0.0,
                        "saldo_pendiente": (
                            float(tot - mnt) if pd.notna(tot - mnt) else 0.0
                        ),
                        "observaciones_generales": (
                            str(obs_g) if pd.notna(obs_g) else ""
                        ),
                        "notas_facturacion": (
                            str(notas_fac) if pd.notna(notas_fac) else ""
                        ),  # <-- NUEVO CAMPO
                        "disenador_asignado": str(disenador_sel),
                        "url_boceto_vendedora": (
                            str(url_boc) if pd.notna(url_boc) else None
                        ),
                        "url_arte_final": str(url_art) if pd.notna(url_art) else None,
                    }

                    # 3. Lógica Diferenciada (AQUÍ ESTÁ LA MAGIA)
                    huellas_terminadas = (
                        []
                    )  # Memoria temporal de los diseños que ya estaban listos

                    if es_edicion:
                        id_o = st.session_state["editando_orden_id"]
                        cab["alerta_cambios"] = True
                        cab["detalle_cambios"] = detalle_cambios_txt.strip()

                        # --- RECALCULAR SALDO PENDIENTE REAL CON FILTRO ---
                        res_pagos = (
                            supabase.table("pagos")
                            .select("monto")
                            .eq("orden_id", id_o)
                            .execute()
                        )
                        total_pagado = (
                            sum(
                                [
                                    float(p["monto"])
                                    for p in res_pagos.data
                                    if p.get("monto") is not None
                                ]
                            )
                            if res_pagos.data
                            else 0.0
                        )

                        saldo_calc = tot - total_pagado
                        cab["saldo_pendiente"] = (
                            float(saldo_calc) if pd.notna(saldo_calc) else 0.0
                        )
                        cab.pop("abono_inicial", None)

                        supabase.table("ordenes").update(cab).eq("id", id_o).execute()

                        # --- CORRECCIÓN ERROR 400: Borrar en cascada manual ---
                        # NUEVO: Traemos familia para armar la huella correcta
                        items_actuales = (
                            supabase.table("items_orden")
                            .select("id, familia_producto")
                            .eq("orden_id", id_o)
                            .execute()
                            .data
                        )
                        ids_items = [item["id"] for item in items_actuales]
                        map_fam = {
                            item["id"]: item["familia_producto"]
                            for item in items_actuales
                        }

                        if ids_items:
                            # ---> CAPTURAR MEMORIA DE DISEÑOS Y BANCO DE POLINES <---
                            especs_viejas = (
                                supabase.table("especificaciones_producto")
                                .select(
                                    "item_orden_id, talla_superior, talla_inferior, nombre_jugador, numero_dorsal, diseno_terminado, talla_polines, color_polines, polines_comprados"
                                )
                                .in_("item_orden_id", ids_items)
                                .execute()
                                .data
                            )

                            banco_polines = {}  # Memoria de polines ya comprados

                            for ev in especs_viejas:
                                # 1. Respaldo de Diseño
                                if ev.get("diseno_terminado"):
                                    f_fam = map_fam.get(ev["item_orden_id"], "")
                                    f_ts = (
                                        str(ev.get("talla_superior") or "")
                                        .strip()
                                        .upper()
                                    )
                                    f_ti = (
                                        str(ev.get("talla_inferior") or "")
                                        .strip()
                                        .upper()
                                    )
                                    f_nom = (
                                        str(ev.get("nombre_jugador") or "")
                                        .strip()
                                        .upper()
                                    )
                                    f_num = (
                                        str(ev.get("numero_dorsal") or "")
                                        .strip()
                                        .upper()
                                    )
                                    huellas_terminadas.append(
                                        (f_fam, f_ts, f_ti, f_nom, f_num)
                                    )

                                # 2. Respaldo de Banco de Polines (Independiente del dorsal)
                                if ev.get("polines_comprados"):
                                    k_pol = (
                                        str(ev.get("talla_polines") or "")
                                        .strip()
                                        .upper(),
                                        str(ev.get("color_polines") or "")
                                        .strip()
                                        .upper(),
                                    )
                                    banco_polines[k_pol] = (
                                        banco_polines.get(k_pol, 0) + 1
                                    )

                            supabase.table("especificaciones_producto").delete().in_(
                                "item_orden_id", ids_items
                            ).execute()

                        supabase.table("items_orden").delete().eq(
                            "orden_id", id_o
                        ).execute()
                    else:
                        id_usuario_actual = st.session_state.get("id_usuario", 1)

                        cab["estado"] = OrderState.PENDIENTE
                        cab["alerta_cambios"] = False
                        cab["detalle_cambios"] = ""
                        cab["creado_por_id"] = id_usuario_actual

                        # --- NUEVO: SISTEMA AUTÓNOMO DE REINTENTOS PARA COLISIONES ---
                        intentos = 3
                        for i in range(intentos):
                            try:
                                res_o = supabase.table("ordenes").insert(cab).execute()
                                id_o = res_o.data[0]["id"]
                                break  # Si guardó con éxito, rompemos el bucle
                            except Exception as error_db:
                                # 23505 es el código exacto de PostgreSQL para llave duplicada
                                if "23505" in str(error_db) and i < intentos - 1:
                                    # El código chocó. Recalculamos uno nuevo, actualizamos el paquete y esperamos
                                    cod = cod_ord(supabase)
                                    cab["codigo_orden"] = str(cod)
                                    time.sleep(
                                        0.8
                                    )  # Pausa estratégica para que la otra vendedora termine de guardar
                                else:
                                    raise error_db  # Si es otro tipo de error, colapsa normalmente
                        # -------------------------------------------------------------

                        # Inyectar el primer estado en el historial
                        if not isinstance(supabase, _ProdPrueba):
                            transicionar_estado(
                                supabase,
                                id_o,
                                OrderState.PENDIENTE,
                                id_usuario_actual,
                                notas="Orden creada",
                            )
                        # En prueba la cabecera conserva el estado inicial;
                        # no se llama al historial real de estados.

                        # 🟢 INTEGRACIÓN FINANZAS: Registrar el Abono completo en Pagos
                        if mnt > 0:
                            # Limpiar banco si lo dejaron en "Seleccionar..."
                            banco_final = (
                                None
                                if banco_destino == "Seleccionar..."
                                else str(banco_destino)
                            )

                            supabase.table("pagos").insert(
                                {
                                    "orden_id": int(id_o),  # Asegurar formato nativo
                                    "cliente_id": (
                                        int(st.session_state["editando_cliente_id"])
                                        if st.session_state.get("editando_cliente_id")
                                        else None
                                    ),
                                    "monto": float(mnt),
                                    "metodo_pago": str(metodo_pago),
                                    "banco_destino": banco_final,
                                    "numero_referencia": (
                                        str(num_ref) if num_ref else None
                                    ),
                                    "fecha_pago": str(fecha_final),
                                }
                            ).execute()

                    # 4. Guardar Items y Especificaciones
                    for it in st.session_state["prod_items"]:

                        # A. Calculamos el total exacto flotante para el cobro en items_orden
                        filas_fisicas = sum(
                            float(
                                d.get("_cantidad_manual", 1.0)
                                if pd.notna(d.get("_cantidad_manual"))
                                else 1.0
                            )
                            for d in it["detalles"]
                        )

                        item_data = {
                            "orden_id": int(
                                id_o
                            ),  # Faltaba purificar el id de la orden
                            "producto_id": int(it["obj_p"]["id"]),
                            "familia_producto": str(it["familia"]),
                            "insumo_base_id": (
                                int(it["id_tela"]) if it["id_tela"] else None
                            ),
                            "cantidad_total": float(
                                it.get("cantidad_total_cobro", filas_fisicas)
                            ),
                            "precio_aplicado": float(it["precio_venta"]),
                        }

                        ri = supabase.table("items_orden").insert(item_data).execute()
                        ii = ri.data[0]["id"]

                        batch_especs = []
                        for d in it["detalles"]:
                            # B. Obtenemos el valor flotante extraído de la memoria
                            cant_memoria = float(
                                d.get("_cantidad_manual", 1.0)
                                if pd.notna(d.get("_cantidad_manual"))
                                else 1.0
                            )

                            # Si es un entero perfecto (ej. 3.0), iteramos 3 veces (para prendas físicas).
                            # Si es decimal (ej. 1.5 metros de genérico), iteramos 1 sola vez para generar 1 fila de especificación.
                            cantidad_fila = (
                                int(cant_memoria) if cant_memoria.is_integer() else 1
                            )

                            # C. Bucle multiplicador (Opción B)
                            for _ in range(cantidad_fila):
                                # ---> COMPROBAR HUELLA DIGITAL PARA DEVOLVER EL CHECK <---
                                huella_actual = (
                                    it["familia"],
                                    str(d.get("talla_superior") or "").strip().upper(),
                                    str(d.get("talla_inferior") or "").strip().upper(),
                                    str(d.get("nombre_jugador") or "").strip().upper(),
                                    str(d.get("numero_dorsal") or "").strip().upper(),
                                )
                                es_terminado = False
                                if huella_actual in huellas_terminadas:
                                    es_terminado = True
                                    huellas_terminadas.remove(
                                        huella_actual
                                    )  # Consumimos una memoria por si hay repetidos

                                # ---> CONSUMIR DEL BANCO DE POLINES <---
                                k_pol_actual = (
                                    str(d.get("talla_polines") or "").strip().upper(),
                                    str(d.get("color_polines") or "").strip().upper(),
                                )
                                es_polin_comprado = False

                                # Si este tipo de polín existe en el banco y aún hay saldo de compras anteriores
                                if (
                                    k_pol_actual in locals().get("banco_polines", {})
                                    and banco_polines[k_pol_actual] > 0
                                ):
                                    es_polin_comprado = True
                                    banco_polines[k_pol_actual] -= 1

                                # PURIFICACIÓN ABSOLUTA: Destruimos la memoria de Pandas forzando los tipos de Python
                                esp = {
                                    "item_orden_id": int(ii),
                                    "nombre_jugador": (
                                        str(d.get("nombre_jugador"))
                                        if pd.notna(d.get("nombre_jugador"))
                                        and str(d.get("nombre_jugador")).strip()
                                        else None
                                    ),
                                    "numero_dorsal": (
                                        str(d.get("numero_dorsal"))
                                        if pd.notna(d.get("numero_dorsal"))
                                        and str(d.get("numero_dorsal")).strip()
                                        else None
                                    ),
                                    "talla_superior": (
                                        str(d.get("talla_superior"))
                                        if pd.notna(d.get("talla_superior"))
                                        and str(d.get("talla_superior")).strip()
                                        else None
                                    ),
                                    "talla_inferior": (
                                        str(d.get("talla_inferior"))
                                        if pd.notna(d.get("talla_inferior"))
                                        and str(d.get("talla_inferior")).strip()
                                        else None
                                    ),
                                    "talla_polines": (
                                        str(d.get("talla_polines"))
                                        if pd.notna(d.get("talla_polines"))
                                        and str(d.get("talla_polines")).strip()
                                        else None
                                    ),
                                    "color_polines": (
                                        str(d.get("color_polines"))
                                        if pd.notna(d.get("color_polines"))
                                        and str(d.get("color_polines")).strip()
                                        else None
                                    ),
                                    "es_arquero": bool(d.get("es_arquero")),
                                    "genero": (
                                        str(d.get("genero"))
                                        if pd.notna(d.get("genero"))
                                        and str(d.get("genero")).strip()
                                        else None
                                    ),
                                    "observacion_individual": (
                                        str(d.get("observacion_individual"))
                                        if pd.notna(d.get("observacion_individual"))
                                        else ""
                                    ),
                                    "tipo_cuello_texto": (
                                        str(d.get("tipo_cuello_texto"))
                                        if pd.notna(d.get("tipo_cuello_texto"))
                                        else ""
                                    ),
                                    "ancho_cm": float(d.get("ancho_cm", 0.0)),
                                    "alto_cm": float(d.get("alto_cm", 0.0)),
                                    "calandra_si_no": bool(d.get("calandra_si_no")),
                                    "acabado": (
                                        str(d.get("acabado"))
                                        if pd.notna(d.get("acabado"))
                                        else ""
                                    ),
                                    "diseno_terminado": bool(es_terminado),
                                    "polines_comprados": bool(
                                        es_polin_comprado
                                    ),  # <-- INYECCIÓN DE LA BANDERA RECUPERADA
                                }
                                batch_especs.append(esp)

                        # Insertamos todas las filas generadas de golpe (Bulk Insert)
                        if batch_especs:
                            supabase.table("especificaciones_producto").insert(
                                batch_especs
                            ).execute()

                    # 5. Éxito y Salida
                    if isinstance(supabase, _ProdPrueba):
                        st.success(f"✅ Orden {cod} guardada en modo prueba (solo local).")
                        st.info("La orden ficticia no estará disponible en Reportes reales.")
                    else:
                        st.success(f"✅ Orden {cod} Guardada correctamente.")
                        st.info(
                            "💡 Para imprimir el contrato, vaya al módulo de 'Reportes'."
                        )

                    time.sleep(1.5)
                    st.session_state["vista_prod"] = "LISTA"
                    # ---> NUEVO: LIMPIAR MEMORIA DEL MÓDULO DE REPORTES <---
                    st.session_state.pop("lista_ordenes", None)
                    st.session_state.pop("orden_actual", None)
                    st.rerun()

                except Exception as e:
                    st.error(f"Error crítico al guardar: {e}")
                    st.warning("No repitas el guardado. Comprueba primero si la orden o sus detalles quedaron registrados.")
