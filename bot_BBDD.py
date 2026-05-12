import csv
import re
import time
import sqlite3
from pathlib import Path
from typing import Dict, Optional, Tuple, Iterator

from playwright.sync_api import sync_playwright, expect, Page


# =========================
# CONFIGURACIÓN GENERAL
# =========================
BASE_URL = "https://intranet.adicae.net"
CSV_PATH = r"C:\Users\prens\Desktop\Darius\import_bot\hacerse_socio.csv"
SQLITE_PATH = r"C:\Users\prens\Desktop\Darius\import_bot\bot_socios.db"

# MODOS:
#   "import_csv_to_sqlite"
#   "process_sqlite"
#   "process_csv"
#   "import_and_process_sqlite"
MODE = "import_csv_to_sqlite"

DRY_RUN = True
START_FROM = 1
RUN_LOG_PATH = "run_log.csv"

# Si True, evita insertar duplicados básicos al importar a SQLite
AVOID_DUPLICATES_ON_IMPORT = True

# Duplicado básico por estos campos
DUPLICATE_CHECK_FIELDS = ["nombre", "apellido1", "apellido2", "dni_nie_pasaporte"]

# Al importar, si quieres vaciar antes la tabla de pruebas
CLEAR_SQLITE_BEFORE_IMPORT = False

# Turbo
BLOCK_AFTER_LOGIN = True
BLOCK_CSS = False
POLL_MS = 20
NAV_TIMEOUT_MS = 12000
DEFAULT_TIMEOUT_MS = 8000
BANK_READY_TIMEOUT_MS = 15000
SESSION_TIMEOUT_MS = 180000

DEFAULTS = {
    "sub_ent": "0",
    "procedencia": "0",
    "estado": "A",
    "ecivil": "S",
    "cod_profesion": "1",
    "cod_asoc": "1",
    "conocido": "V",
    "cod_via": "CL",
    "id_clasificador": "103",
    "cod_pago_domiciliacion": "1",
    "cod_pago_en_mano": "5",
    "cod_pais": "ES",
}

COLS = {
    "nombre": "Nombre",
    "apellido1": "Apellido 1",
    "apellido2": "Apellido 2",
    "dni_nie_pasaporte": "DNI/NIE o pasaporte",
    "sexo": "Sexo",
    "fecha_nacimiento": "Fecha de nacimiento",
    "email": "Email",
    "telefono1": "Teléfono 1",
    "telefono2": "Teléfono 2",
    "direccion": "Dirección",
    "cp": "Código Postal",
    "pais": "País",
    "profesion": "Profesión",
    "estado_civil": "Estado civil",
    "estado_txt": "Estado",
    "iban": "IBAN",
    "entidad": "Entidad",
    "sucursal": "Sucursal",
    "dc": "Dígito Control",
    "ncuenta": "Número de cuenta",
}

ALIASES = {
    "nombre": ["name", "nombre completo", "nom"],
    "apellido1": ["primer apellido", "apellido 1", "apellido1", "ap1", "surname1"],
    "apellido2": ["segundo apellido", "apellido 2", "apellido2", "ap2", "surname2"],

    "dni_nie_pasaporte": [
        "dni/nie o pasaporte",
        "dni nie o pasaporte",
        "dni nie pasaporte",
        "dni",
        "nie",
        "pasaporte",
        "documento",
        "documento identidad",
        "documento identificacion",
        "nif",
    ],

    "sexo": ["genero", "sex"],
    "fecha_nacimiento": [
        "fecha de nacimiento",
        "nacimiento",
        "fec nac",
        "fecha nac",
        "birthdate",
    ],

    "email": ["correo", "correo electronico", "e-mail", "mail"],
    "telefono1": ["telefono 1", "telefono1", "movil", "tel", "telefono", "tfno1"],
    "telefono2": ["telefono 2", "telefono2", "telefono secundario", "tfno2"],

    "direccion": ["dirección", "direccion", "domicilio", "calle y numero", "address"],
    "cp": ["codigo postal", "código postal", "cp", "postal"],
    "pais": ["país", "pais", "country"],

    "profesion": ["profesión", "profesion", "ocupacion", "ocupación", "job"],
    "estado_civil": ["estado civil", "civil", "marital status"],
    "estado_txt": ["estado", "situacion", "situación"],

    "iban": ["iban", "iban cuenta", "iban banco"],
    "entidad": ["entidad", "banco", "codigo entidad", "código entidad"],
    "sucursal": ["sucursal", "oficina", "codigo sucursal", "código sucursal"],
    "dc": ["digito control", "dígito control", "dc", "control"],
    "ncuenta": ["numero de cuenta", "número de cuenta", "cuenta", "nº cuenta", "num cuenta"],
}

SQLITE_TABLE = "socios_pendientes"


# =========================
# UTILS
# =========================
def clean(s: Optional[str]) -> str:
    return (s or "").strip()


def only_digits(s: str) -> str:
    return re.sub(r"\D+", "", s or "")


def norm_txt(s: str) -> str:
    s = (s or "").strip().lower()
    repl = {"á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u", "ü": "u", "ñ": "n"}
    for a, b in repl.items():
        s = s.replace(a, b)
    s = re.sub(r"\s+", " ", s)
    return s


def normalize_header_key(k: str) -> str:
    if k is None:
        return ""
    k = k.replace("\ufeff", "").strip()
    k = k.replace("\\", "/")
    k = k.replace("/", " ")
    k = re.sub(r"[^0-9a-zA-ZáéíóúüñÁÉÍÓÚÜÑ_ ]+", " ", k)
    return norm_txt(k)


NORMALIZED_COLS = {k: normalize_header_key(v) for k, v in COLS.items()}


def debug_check_headers(sample_row: Dict[str, str]):
    print("DEBUG: claves detectadas:", sorted(sample_row.keys())[:50], "...")


# =========================
# CSV
# =========================
def detect_dialect(sample: str) -> csv.Dialect:
    sniffer = csv.Sniffer()
    try:
        return sniffer.sniff(sample, delimiters=";,")
    except Exception:
        class D(csv.Dialect):
            delimiter = ";"
            quotechar = '"'
            doublequote = True
            skipinitialspace = True
            lineterminator = "\n"
            quoting = csv.QUOTE_MINIMAL
        return D


def read_csv_rows(path: str) -> Iterator[Dict[str, str]]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"No existe el CSV: {path}")

    text = p.read_text(encoding="utf-8", errors="replace")
    dialect = detect_dialect(text[:5000])

    with p.open("r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.reader(f, dialect=dialect)
        raw_headers = next(reader, None)
        if not raw_headers:
            return

        counts = {}
        headers = []
        for h in raw_headers:
            nk = normalize_header_key(h)
            if nk == "":
                nk = "col"
            counts[nk] = counts.get(nk, 0) + 1
            headers.append(nk if counts[nk] == 1 else f"{nk}__{counts[nk]}")

        for row in reader:
            fixed = {}
            for i, val in enumerate(row):
                if i >= len(headers):
                    break
                fixed[headers[i]] = val
            yield fixed


def getv(row: Dict[str, str], key: str) -> str:
    nk = NORMALIZED_COLS.get(key, "")
    if nk and nk in row and row.get(nk, "") is not None:
        return row.get(nk, "") or ""

    if key in row and row.get(key, "") is not None:
        return row.get(key, "") or ""

    for alt in ALIASES.get(key, []):
        alt_k = normalize_header_key(alt)
        if alt_k in row and row.get(alt_k, ""):
            return row.get(alt_k, "") or ""

    wanted = set(normalize_header_key(key).split())
    if key in COLS:
        wanted |= set(normalize_header_key(COLS[key]).split())
    for alt in ALIASES.get(key, []):
        wanted |= set(normalize_header_key(alt).split())

    best_h = ""
    best_score = 0

    for h in row.keys():
        ht = normalize_header_key(h)
        tokens = set(ht.split())
        if not tokens:
            continue

        score = len(wanted & tokens)

        if key == "iban" and "iban" in tokens:
            score += 3
        if key == "cp" and ("cp" in tokens or "postal" in tokens):
            score += 2
        if key == "dni_nie_pasaporte" and ("dni" in tokens or "nie" in tokens or "pasaporte" in tokens):
            score += 2

        if score > best_score:
            best_score = score
            best_h = h

    if best_score >= 2 and best_h:
        return row.get(best_h, "") or ""

    return ""


# =========================
# SQLITE
# =========================
def sqlite_get_connection():
    conn = sqlite3.connect(SQLITE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def create_sqlite_table_if_missing():
    conn = sqlite_get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"""
            CREATE TABLE IF NOT EXISTS {SQLITE_TABLE} (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT,
                apellido1 TEXT,
                apellido2 TEXT,
                dni_nie_pasaporte TEXT,
                sexo TEXT,
                fecha_nacimiento TEXT,
                email TEXT,
                telefono1 TEXT,
                telefono2 TEXT,
                direccion TEXT,
                cp TEXT,
                pais TEXT,
                profesion TEXT,
                estado_civil TEXT,
                estado_txt TEXT,
                iban TEXT,
                entidad TEXT,
                sucursal TEXT,
                dc TEXT,
                ncuenta TEXT,
                estado TEXT DEFAULT 'pendiente',
                mensaje_error TEXT,
                fecha_importacion TEXT,
                fecha_procesado TEXT
            )
        """)
        conn.commit()
    finally:
        conn.close()


def clear_sqlite_table():
    conn = sqlite_get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"DELETE FROM {SQLITE_TABLE}")
        conn.commit()
    finally:
        conn.close()


def sqlite_row_exists(candidate: Dict[str, str]) -> bool:
    conn = sqlite_get_connection()
    try:
        cur = conn.cursor()

        where_parts = []
        params = []

        for field in DUPLICATE_CHECK_FIELDS:
            where_parts.append(f"COALESCE({field}, '') = ?")
            params.append(clean(candidate.get(field, "")))

        sql = f"SELECT id FROM {SQLITE_TABLE} WHERE " + " AND ".join(where_parts) + " LIMIT 1"
        cur.execute(sql, params)
        return cur.fetchone() is not None
    finally:
        conn.close()


def insert_row_into_sqlite(row: Dict[str, str]) -> Tuple[bool, str]:
    data = {
        "nombre": clean(getv(row, "nombre")),
        "apellido1": clean(getv(row, "apellido1")),
        "apellido2": clean(getv(row, "apellido2")),
        "dni_nie_pasaporte": clean(getv(row, "dni_nie_pasaporte")),
        "sexo": clean(getv(row, "sexo")),
        "fecha_nacimiento": clean(getv(row, "fecha_nacimiento")),
        "email": clean(getv(row, "email")),
        "telefono1": clean(getv(row, "telefono1")),
        "telefono2": clean(getv(row, "telefono2")),
        "direccion": clean(getv(row, "direccion")),
        "cp": clean(getv(row, "cp")),
        "pais": clean(getv(row, "pais")),
        "profesion": clean(getv(row, "profesion")),
        "estado_civil": clean(getv(row, "estado_civil")),
        "estado_txt": clean(getv(row, "estado_txt")),
        "iban": clean(getv(row, "iban")),
        "entidad": clean(getv(row, "entidad")),
        "sucursal": clean(getv(row, "sucursal")),
        "dc": clean(getv(row, "dc")),
        "ncuenta": clean(getv(row, "ncuenta")),
    }

    if AVOID_DUPLICATES_ON_IMPORT and sqlite_row_exists(data):
        return False, "duplicado"

    conn = sqlite_get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"""
            INSERT INTO {SQLITE_TABLE} (
                nombre, apellido1, apellido2, dni_nie_pasaporte, sexo, fecha_nacimiento,
                email, telefono1, telefono2, direccion, cp, pais, profesion,
                estado_civil, estado_txt, iban, entidad, sucursal, dc, ncuenta,
                estado, mensaje_error, fecha_importacion
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))
        """, (
            data["nombre"], data["apellido1"], data["apellido2"], data["dni_nie_pasaporte"],
            data["sexo"], data["fecha_nacimiento"], data["email"], data["telefono1"],
            data["telefono2"], data["direccion"], data["cp"], data["pais"],
            data["profesion"], data["estado_civil"], data["estado_txt"], data["iban"],
            data["entidad"], data["sucursal"], data["dc"], data["ncuenta"],
            "pendiente", ""
        ))
        conn.commit()
        return True, "insertado"
    finally:
        conn.close()


def import_csv_to_sqlite(csv_path: str):
    create_sqlite_table_if_missing()

    if CLEAR_SQLITE_BEFORE_IMPORT:
        clear_sqlite_table()

    total = 0
    inserted = 0
    duplicates = 0
    errors = 0

    first = next(read_csv_rows(csv_path), None)
    if first:
        debug_check_headers(first)

    for row in read_csv_rows(csv_path):
        total += 1
        try:
            ok, motivo = insert_row_into_sqlite(row)
            if ok:
                inserted += 1
            elif motivo == "duplicado":
                duplicates += 1
        except Exception as e:
            errors += 1
            print(f"ERROR importando fila {total}: {e}")

    print("\n--- IMPORTACIÓN CSV -> SQLITE ---")
    print("CSV:", csv_path)
    print("SQLite:", SQLITE_PATH)
    print("Tabla:", SQLITE_TABLE)
    print("Total filas leídas:", total)
    print("Insertadas:", inserted)
    print("Duplicadas:", duplicates)
    print("Errores:", errors)


def read_sqlite_rows(limit: Optional[int] = None) -> Iterator[Dict[str, str]]:
    create_sqlite_table_if_missing()

    conn = sqlite_get_connection()
    try:
        cur = conn.cursor()
        sql = f"""
            SELECT *
            FROM {SQLITE_TABLE}
            WHERE estado = 'pendiente'
            ORDER BY id ASC
        """
        params = []

        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))

        cur.execute(sql, params)
        rows = cur.fetchall()

        for row in rows:
            d = dict(row)
            d["__db_id"] = str(d.get("id", ""))
            yield d
    finally:
        conn.close()


def sqlite_mark_ok(row_id: str, mensaje: str = ""):
    if not row_id:
        return
    conn = sqlite_get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"""
            UPDATE {SQLITE_TABLE}
            SET estado = 'procesado',
                mensaje_error = ?,
                fecha_procesado = datetime('now', 'localtime')
            WHERE id = ?
        """, (mensaje[:1000], row_id))
        conn.commit()
    finally:
        conn.close()


def sqlite_mark_error(row_id: str, error: str):
    if not row_id:
        return
    conn = sqlite_get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"""
            UPDATE {SQLITE_TABLE}
            SET estado = 'error',
                mensaje_error = ?,
                fecha_procesado = datetime('now', 'localtime')
            WHERE id = ?
        """, (str(error)[:4000], row_id))
        conn.commit()
    finally:
        conn.close()


# =========================
# FUENTE DE DATOS
# =========================
def get_rows_iter_for_processing():
    if MODE in ("process_sqlite", "import_and_process_sqlite"):
        return read_sqlite_rows()
    return read_csv_rows(CSV_PATH)


def get_preview_first_row() -> Optional[Dict[str, str]]:
    try:
        return next(get_rows_iter_for_processing(), None)
    except Exception:
        return None


def get_row_id(row: Dict[str, str], fallback_idx: int) -> str:
    rid = clean(row.get("__db_id", ""))
    return rid if rid else str(fallback_idx)


# =========================
# TURBO / PLAYWRIGHT
# =========================
def install_smart_request_blocking(page: Page):
    def _route(route):
        req = route.request
        rtype = req.resource_type
        req_url = (req.url or "").lower()
        page_url = (page.url or "").lower()

        if ("login.php" in page_url) or ("login.php" in req_url) or ("captcha" in req_url):
            return route.continue_()

        in_alta_socios = ("socios.php" in page_url) and ("action=new" in page_url)
        if in_alta_socios:
            return route.continue_()

        if BLOCK_AFTER_LOGIN and rtype in ("image", "font", "media"):
            return route.abort()

        if BLOCK_AFTER_LOGIN and BLOCK_CSS and rtype == "stylesheet":
            return route.abort()

        return route.continue_()

    page.route("**/*", _route)


def poll_until(page: Page, predicate_js: str, timeout_ms: int) -> bool:
    t0 = time.time()
    while True:
        if (time.time() - t0) * 1000 > timeout_ms:
            return False
        try:
            ok = page.evaluate(predicate_js)
            if ok:
                return True
        except Exception:
            pass
        page.wait_for_timeout(POLL_MS)


def set_many_inputs_js(page: Page, mapping: Dict[str, str]):
    page.evaluate(
        """(mapping) => {
            const fire = (el) => {
              el.dispatchEvent(new Event('input', { bubbles:true }));
              el.dispatchEvent(new Event('change', { bubbles:true }));
              el.dispatchEvent(new Event('blur', { bubbles:true }));
            };
            for (const sel of Object.keys(mapping)) {
              const el = document.querySelector(sel);
              if (!el) continue;
              try { el.focus(); } catch(e){}
              el.value = mapping[sel] ?? "";
              fire(el);
            }
        }""",
        mapping,
    )


def js_select_by_value_or_label(page: Page, selector: str, desired: str, fallback_value: str = "") -> bool:
    desired = clean(desired)
    fallback_value = clean(fallback_value)
    ok = page.evaluate(
        """({sel, desired, fallback}) => {
            const s = document.querySelector(sel);
            if (!s) return false;

            const norm = (t) => (t||"").toString().trim().toLowerCase()
              .normalize('NFD').replace(/[\\u0300-\\u036f]/g,'')
              .replace(/\\s+/g,' ');

            const want = norm(desired);

            if (desired) {
              for (const opt of Array.from(s.options)) {
                if ((opt.value||"") === desired) {
                  s.value = opt.value;
                  s.dispatchEvent(new Event('change', {bubbles:true}));
                  return true;
                }
              }
            }

            if (desired) {
              for (const opt of Array.from(s.options)) {
                const lab = norm(opt.textContent);
                if (!lab) continue;
                if (lab === want || lab.includes(want) || want.includes(lab)) {
                  s.value = opt.value;
                  s.dispatchEvent(new Event('change', {bubbles:true}));
                  return true;
                }
              }
            }

            if (fallback) {
              for (const opt of Array.from(s.options)) {
                if ((opt.value||"") === fallback) {
                  s.value = opt.value;
                  s.dispatchEvent(new Event('change', {bubbles:true}));
                  return true;
                }
              }
            }
            return false;
        }""",
        {"sel": selector, "desired": desired, "fallback": fallback_value},
    )
    return bool(ok)


# =========================
# F5 / SESIÓN
# =========================
def is_visible_text(page: Page, text: str) -> bool:
    loc = page.get_by_text(text, exact=False)
    if loc.count() == 0:
        return False
    try:
        return loc.first.is_visible()
    except Exception:
        return False


def is_f5_screen(page: Page) -> bool:
    return (
        is_visible_text(page, "Tiempo de inactividad excedido")
        or is_visible_text(page, "Pulse F5 para continuar")
        or is_visible_text(page, "Pulsa F5 para continuar")
    )


def ensure_session(page: Page, timeout_ms: int = SESSION_TIMEOUT_MS):
    t0 = time.time()
    while True:
        if (time.time() - t0) * 1000 > timeout_ms:
            raise RuntimeError("Timeout esperando sesión válida.")

        cur = (page.url or "").lower()

        if is_f5_screen(page):
            print("INFO: pantalla F5 detectada. Pulsa F5 y completa captcha.")
            page.wait_for_timeout(250)
            continue

        if "login.php" in cur:
            page.wait_for_timeout(250)
            continue

        try:
            page.goto(f"{BASE_URL}/socios_menu.php", wait_until="domcontentloaded", timeout=6000)
        except Exception:
            page.wait_for_timeout(250)
            continue

        if "login.php" in ((page.url or "").lower()):
            page.wait_for_timeout(250)
            continue

        return


# =========================
# NAVEGACIÓN
# =========================
def go_to_alta_socios_titulares(page: Page):
    page.goto(f"{BASE_URL}/socios_menu.php", wait_until="domcontentloaded")
    if "login.php" in (page.url or ""):
        raise RuntimeError("Sesión no válida: redirige a login en socios_menu.php")

    page.goto(f"{BASE_URL}/socios.php?action=new", wait_until="domcontentloaded")
    if "login.php" in (page.url or ""):
        raise RuntimeError("Sesión perdida: redirige a login en socios.php?action=new")

    expect(page.locator('input[name="nombre"]')).to_have_count(1, timeout=10000)
    expect(page.locator('input[name="apellido1"]')).to_have_count(1, timeout=10000)


# =========================
# DOCUMENTO
# =========================
def detect_document_type(doc: str) -> Tuple[str, str]:
    raw = clean(doc)
    if not raw:
        return ("", "")

    d = raw.replace(" ", "").upper()
    if re.fullmatch(r"[XYZ]\d{7}[A-Z]", d):
        return ("nie", d)

    digits = re.sub(r"\D+", "", d)
    if 6 <= len(digits) <= 8:
        return ("dni", digits.zfill(8)[:8])

    return ("pasaporte", raw)


def set_document_fast(page: Page, doc_raw: str):
    doc_type, value = detect_document_type(doc_raw)
    if not doc_type:
        return

    if doc_type == "dni":
        selectors = ["#dni", 'input[name="dni"]']
    elif doc_type == "nie":
        selectors = ["#nie", 'input[name="nie"]']
    else:
        selectors = ["#passport", 'input[name="passport"]', 'input[name="pasaporte"]']

    for sel in selectors:
        ok = page.evaluate(
            """({sel, val}) => {
                const el = document.querySelector(sel);
                if (!el) return false;
                el.focus();
                el.value = val || "";
                el.dispatchEvent(new Event('input', { bubbles:true }));
                el.dispatchEvent(new Event('change', { bubbles:true }));
                el.dispatchEvent(new Event('blur', { bubbles:true }));
                return true;
            }""",
            {"sel": sel, "val": value},
        )
        if ok:
            return

    for sel in selectors:
        loc = page.locator(sel)
        if loc.count() > 0:
            loc.first.fill(value)
            return


# =========================
# FECHA NACIMIENTO
# =========================
def parse_birthdate(date_str: str) -> Optional[Tuple[int, int, int]]:
    s = clean(date_str)
    if not s:
        return None
    s2 = s.replace(".", "/").replace("-", "/").replace("\\", "/").strip()

    digits = re.sub(r"\D+", "", s2)
    if len(digits) == 8 and ("/" not in s2):
        a = int(digits[0:4]); b = int(digits[4:6]); c = int(digits[6:8])
        if 1900 <= a <= 2100 and 1 <= b <= 12 and 1 <= c <= 31:
            return (c, b, a)
        d = int(digits[0:2]); m = int(digits[2:4]); y = int(digits[4:8])
        if 1900 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31:
            return (d, m, y)

    parts = [p for p in s2.split("/") if p.strip()]
    if len(parts) < 3 or not all(p.isdigit() for p in parts[:3]):
        return None

    n1, n2, n3 = int(parts[0]), int(parts[1]), int(parts[2])
    if 1900 <= n1 <= 2100:
        y, m, d = n1, n2, n3
    elif 1900 <= n3 <= 2100:
        d, m, y = n1, n2, n3
    else:
        return None

    if not (1 <= d <= 31 and 1 <= m <= 12 and 1900 <= y <= 2100):
        return None
    return (d, m, y)


def set_fecha_nacimiento_fast(page: Page, date_str: str):
    parsed = parse_birthdate(date_str)
    if not parsed:
        return
    d, m, y = parsed
    page.evaluate(
        """({d,m,y}) => {
            const dia = document.querySelector('select[name="dia_nac"]');
            const mes = document.querySelector('select[name="mes_nac"]');
            const ano = document.querySelector('select[name="ano_nac"]');
            if (!dia || !mes || !ano) return;

            const pick = (sel, v) => {
              const vv = String(v);
              for (const opt of Array.from(sel.options)) {
                if ((opt.value||"") === vv || (opt.value||"") === vv.padStart(2,'0')) {
                  sel.value = opt.value;
                  sel.dispatchEvent(new Event('change', {bubbles:true}));
                  return true;
                }
              }
              return false;
            };

            pick(dia, d);
            pick(mes, m);
            pick(ano, y);
        }""",
        {"d": d, "m": m, "y": y},
    )


# =========================
# SEXO
# =========================
def set_sexo_fast(page: Page, sexo_csv: str):
    s = clean(sexo_csv).upper()
    val = "H"
    if s.startswith("M"):
        val = "M"
    page.evaluate(
        """(val) => {
            const el = document.querySelector(`input[type="radio"][name="sexo"][value="${val}"]`);
            if (el) el.click();
        }""",
        val,
    )


# =========================
# DIRECCIÓN
# =========================
def parse_direccion_es(raw: str) -> Dict[str, str]:
    s = clean(raw)
    out = {"direccion": s, "num": "", "piso": "", "letra": "", "esc": "", "portal": "", "km": "", "urb": ""}

    if not s:
        return out

    t = s.replace("º", "").replace("ª", "")
    t = re.sub(r"\s+", " ", t).strip()
    parts = [p.strip() for p in re.split(r"[,\-;]", t) if p.strip()]
    first = parts[0] if parts else t

    km_m = re.search(r"\bKM\.?\s*(\d+(?:[.,]\d+)?)\b", t, flags=re.I)
    if km_m:
        out["km"] = km_m.group(1).replace(",", ".")

    portal_m = re.search(r"\bPORTAL\s*(\w+)\b", t, flags=re.I)
    if portal_m:
        out["portal"] = portal_m.group(1)

    esc_m = re.search(r"\bESC(?:ALERA)?\.?\s*(\w+)\b", t, flags=re.I)
    if esc_m:
        out["esc"] = esc_m.group(1)

    urb_m = re.search(r"\bURB\.?\s*([^,;\-]+)$", t, flags=re.I)
    if urb_m:
        out["urb"] = urb_m.group(1).strip()

    mnum = re.search(r"(.*?)(?:\s+|^)(\d{1,5})(?:\s*([A-Z]))?(?:\s*(BIS))?$", first, flags=re.I)
    if mnum:
        calle = mnum.group(1).strip()
        num = mnum.group(2)
        suf = (mnum.group(3) or "").upper()
        bis = (mnum.group(4) or "").upper()
        out["direccion"] = calle if calle else out["direccion"]
        out["num"] = num
        if suf and not out["letra"]:
            out["letra"] = suf
        if bis and not out["letra"]:
            out["letra"] = "BIS"
    else:
        out["direccion"] = first

    rest_text = " ".join(parts[1:]) if len(parts) > 1 else ""
    haystack = (rest_text or "").strip()

    piso_m = re.search(r"\bPISO\s*(\d{1,2})\b", haystack, flags=re.I)
    if piso_m:
        out["piso"] = piso_m.group(1)
    else:
        piso2_m = re.search(r"\b(\d{1,2})\b", haystack)
        if piso2_m:
            out["piso"] = piso2_m.group(1)

    puerta_m = re.search(r"\b(IZQ|IZDA|DCHA|DRCHA|DER|DERECHA)\b", haystack, flags=re.I)
    if puerta_m and not out["letra"]:
        val = puerta_m.group(1).upper()
        if val == "IZDA":
            val = "IZQ"
        if val in ("DRCHA", "DERECHA"):
            val = "DCHA"
        out["letra"] = val
    else:
        letra_m = re.search(r"\b\d{1,2}\s*([A-H])\b", haystack, flags=re.I)
        if letra_m and not out["letra"]:
            out["letra"] = letra_m.group(1).upper()

    return out


def set_direccion_desglosada_fast(page: Page, direccion_raw: str):
    d = parse_direccion_es(direccion_raw)

    mapping = {
        'input[name="direccion"]': d.get("direccion", ""),
        'input[name="num"]': d.get("num", ""),
        'input[name="piso"]': d.get("piso", ""),
        'input[name="letra"]': d.get("letra", ""),
        'input[name="esc"]': d.get("esc", ""),
        'input[name="portal"]': d.get("portal", ""),
        'input[name="km"]': d.get("km", ""),
        'input[name="urb"]': d.get("urb", ""),
    }

    page.evaluate(
        """(mapping) => {
            const fire = (el) => {
              el.dispatchEvent(new Event('input', { bubbles:true }));
              el.dispatchEvent(new Event('change', { bubbles:true }));
              el.dispatchEvent(new Event('blur', { bubbles:true }));
            };
            for (const sel of Object.keys(mapping)) {
              const el = document.querySelector(sel);
              if (!el) continue;
              el.value = mapping[sel] ?? "";
              fire(el);
            }
        }""",
        mapping,
    )


# =========================
# BANCARIOS
# =========================
def iban_to_ccc_es(iban: str) -> Optional[str]:
    iban = clean(iban).replace(" ", "").upper()
    if not iban.startswith("ES"):
        return None
    if len(iban) < 24:
        return None
    ccc = iban[4:24]
    if not ccc.isdigit() or len(ccc) != 20:
        return None
    return ccc


def build_ccc_from_parts(entidad: str, sucursal: str, dc: str, ncuenta: str) -> Optional[str]:
    e = only_digits(entidad).zfill(4)
    o = only_digits(sucursal).zfill(4)
    d = only_digits(dc).zfill(2)
    n = only_digits(ncuenta).zfill(10)
    ccc = e + o + d + n
    if len(ccc) != 20 or not ccc.isdigit():
        return None
    return ccc


def split_ccc(ccc: str) -> Tuple[str, str, str, str]:
    return ccc[0:4], ccc[4:8], ccc[8:10], ccc[10:20]


def wait_banking_ready_fast(page: Page, timeout_ms: int = BANK_READY_TIMEOUT_MS) -> bool:
    pred = r"""
        (() => {
          const ent = document.querySelector('select[name="ccc_entidad"]');
          const ofi = document.querySelector('input[name="ccc_oficina"]');
          const dc  = document.querySelector('input[name="ccc_digitos_control"]');
          const num = document.querySelector('input[name="ccc_numero_cuenta"]');
          if (!ent || !ofi || !dc || !num) return false;
          const okEnabled = !ent.disabled && !ofi.disabled && !dc.disabled && !num.disabled;
          const optCount = (ent.options ? ent.options.length : 0);
          return okEnabled && optCount >= 3;
        })()
    """
    return poll_until(page, pred, timeout_ms)


def set_pago_y_ccc_fast(page: Page, row: Dict[str, str]) -> Tuple[str, str]:
    iban = clean(getv(row, "iban"))
    entidad = clean(getv(row, "entidad"))
    sucursal = clean(getv(row, "sucursal"))
    dc = clean(getv(row, "dc"))
    ncuenta = clean(getv(row, "ncuenta"))

    ccc = None
    if iban:
        ccc = iban_to_ccc_es(iban)
    if not ccc and (entidad or sucursal or dc or ncuenta):
        ccc = build_ccc_from_parts(entidad, sucursal, dc, ncuenta)

    if page.locator('select[name="cod_pago"]').count() == 0:
        return "", "No existe select cod_pago"
    cod_pago_sel = page.locator('select[name="cod_pago"]').first

    if not ccc:
        cod_pago_sel.select_option(value=DEFAULTS["cod_pago_en_mano"])
        set_many_inputs_js(page, {
            'input[name="ccc_oficina"]': "",
            'input[name="ccc_digitos_control"]': "",
            'input[name="ccc_numero_cuenta"]': "",
        })
        try:
            page.locator('select[name="ccc_entidad"]').first.select_option(value="")
        except Exception:
            pass
        return DEFAULTS["cod_pago_en_mano"], "CCC inválido/no ES → EN MANO"

    e, o, d, n = split_ccc(ccc)

    cod_pago_sel.select_option(value=DEFAULTS["cod_pago_domiciliacion"])

    t0 = time.time()
    ready = wait_banking_ready_fast(page, timeout_ms=BANK_READY_TIMEOUT_MS)
    dt = time.time() - t0
    print(f"DEBUG: bancarios ready={ready} en {dt:.2f}s")

    set_many_inputs_js(page, {
        'input[name="ccc_oficina"]': o,
        'input[name="ccc_digitos_control"]': d,
        'input[name="ccc_numero_cuenta"]': n,
    })
    try:
        page.locator('select[name="ccc_entidad"]').first.select_option(value=e)
    except Exception:
        pass

    try:
        page.locator('input[name="ccc_numero_cuenta"]').first.press("Tab")
    except Exception:
        pass

    return DEFAULTS["cod_pago_domiciliacion"], "CCC OK (domiciliación)"


# =========================
# RELLENAR FORM
# =========================
def fill_form_from_row(page: Page, row: Dict[str, str]) -> Tuple[str, str]:
    js_select_by_value_or_label(page, 'select[name="sub_ent"]', DEFAULTS["sub_ent"], DEFAULTS["sub_ent"])
    js_select_by_value_or_label(page, 'select[name="procedencia"]', DEFAULTS["procedencia"], DEFAULTS["procedencia"])
    js_select_by_value_or_label(page, 'select[name="cod_asoc"]', DEFAULTS["cod_asoc"], DEFAULTS["cod_asoc"])
    js_select_by_value_or_label(page, 'select[name="id_clasificador"]', DEFAULTS["id_clasificador"], DEFAULTS["id_clasificador"])
    js_select_by_value_or_label(page, 'select[name="cod_via"]', DEFAULTS["cod_via"], DEFAULTS["cod_via"])

    js_select_by_value_or_label(page, 'select[name="ecivil"]', clean(getv(row, "estado_civil")), DEFAULTS["ecivil"])
    js_select_by_value_or_label(page, 'select[name="estado"]', clean(getv(row, "estado_txt")), DEFAULTS["estado"])
    js_select_by_value_or_label(page, 'select[name="cod_profesion"]', clean(getv(row, "profesion")), DEFAULTS["cod_profesion"])
    js_select_by_value_or_label(page, 'select[name="cod_pais"]', clean(getv(row, "pais")), DEFAULTS["cod_pais"])

    cp = only_digits(getv(row, "cp"))
    if cp:
        cp = cp.zfill(5)[:5]
    tel1 = only_digits(getv(row, "telefono1"))
    tel2 = only_digits(getv(row, "telefono2"))

    set_many_inputs_js(page, {
        'input[name="nombre"]': clean(getv(row, "nombre")),
        'input[name="apellido1"]': clean(getv(row, "apellido1")),
        'input[name="apellido2"]': clean(getv(row, "apellido2")),
        'input[name="email"]': clean(getv(row, "email")),
        'input[name="tfno1"]': tel1,
        'input[name="tfno2"]': tel2,
        'input[name="cp"]': cp,
    })

    set_sexo_fast(page, getv(row, "sexo"))
    set_fecha_nacimiento_fast(page, getv(row, "fecha_nacimiento"))
    set_direccion_desglosada_fast(page, clean(getv(row, "direccion")))
    set_document_fast(page, getv(row, "dni_nie_pasaporte"))

    try:
        page.locator('input[name="cp"]').first.press("Tab")
    except Exception:
        pass

    return set_pago_y_ccc_fast(page, row)


# =========================
# GUARDADO MANUAL
# =========================
def wait_for_manual_save(page: Page, timeout_ms: int = 20 * 60 * 1000):
    t0 = time.time()

    def safe_val(sel: str) -> str:
        try:
            loc = page.locator(sel)
            if loc.count() == 0:
                return ""
            return (loc.first.input_value() or "").strip()
        except Exception:
            return ""

    if safe_val('input[name="nombre"]') == "" and safe_val('input[name="apellido1"]') == "":
        print("   WARN: formulario sin datos; no espero guardado manual.")
        return

    print("   ⏸ MODO MANUAL: revisa y pulsa 'Guardar' cuando quieras.")

    last_url = None
    while True:
        if (time.time() - t0) * 1000 > timeout_ms:
            raise RuntimeError("Timeout esperando guardado manual.")

        if is_f5_screen(page):
            print("   ⚠️ Pantalla F5 detectada. Pulsa F5/captcha.")
            page.wait_for_timeout(150)
            continue

        cur_url = page.url or ""
        u = cur_url.lower()

        if last_url != cur_url:
            print("   INFO: esperando guardado... URL ->", cur_url)
            last_url = cur_url

        if "login.php" in u:
            print("   ⚠️ Te mandó a login.php mientras esperabas. NO avanzo.")
            while "login.php" in ((page.url or "").lower()):
                page.wait_for_timeout(150)
            last_url = None
            continue

        if "socio_titular.php" in u and ("titular=" in u or "id=" in u):
            print("   ✅ Guardado detectado (socio_titular.php).")
            return

        if "socios.php" in u and "action=edit" in u:
            print("   ✅ Guardado detectado (socios.php?action=edit).")
            return

        if "socios.php" in u and "action=new" not in u and "login.php" not in u:
            print("   ✅ Guardado detectado (salió de socios.php?action=new).")
            return

        n = safe_val('input[name="nombre"]')
        a = safe_val('input[name="apellido1"]')
        if ("socios.php" in u and "action=new" in u) and n == "" and a == "":
            print("   ✅ Guardado detectado (formulario reseteado).")
            return

        page.wait_for_timeout(150)


# =========================
# SANITY
# =========================
def assert_filled(page: Page, name: str, sel: str):
    loc = page.locator(sel)
    if loc.count() == 0:
        raise RuntimeError(f"No existe el campo esperado: {name} ({sel})")
    v = (loc.first.input_value() or "").strip()
    if not v:
        raise RuntimeError(f"Campo clave vacío tras rellenar: {name}")


# =========================
# LOG
# =========================
def append_run_log(idx: int, nombre: str, apellido1: str, result: str, url: str, pago: str, motivo: str, error: str = ""):
    p = Path(RUN_LOG_PATH)
    new_file = not p.exists()
    with p.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["idx", "nombre", "apellido1", "result", "url", "pago", "motivo_pago", "error"])
        w.writerow([idx, nombre, apellido1, result, url, pago, motivo, error])


# =========================
# PROCESADO BOT
# =========================
def process_rows_with_bot():
    print("1) Se abre el navegador. Haz LOGIN manual (usuario + contraseña + captcha).")

    first = get_preview_first_row()
    if first:
        debug_check_headers(first)

    print("MODO:", MODE)
    print("CSV:", CSV_PATH)
    print("SQLite:", SQLITE_PATH)
    print("DRY_RUN:", DRY_RUN)
    print("START_FROM:", START_FROM)
    print("RUN_LOG:", RUN_LOG_PATH)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()

        page.set_default_timeout(DEFAULT_TIMEOUT_MS)
        page.set_default_navigation_timeout(NAV_TIMEOUT_MS)

        install_smart_request_blocking(page)

        page.goto(f"{BASE_URL}/login.php", wait_until="domcontentloaded")
        ensure_session(page, timeout_ms=SESSION_TIMEOUT_MS)

        try:
            go_to_alta_socios_titulares(page)
            if page.locator('select[name="cod_pago"]').count() > 0:
                sel = page.locator('select[name="cod_pago"]').first
                sel.select_option(value=DEFAULTS["cod_pago_en_mano"])
                sel.select_option(value=DEFAULTS["cod_pago_domiciliacion"])
                wait_banking_ready_fast(page, timeout_ms=5000)
                sel.select_option(value=DEFAULTS["cod_pago_en_mano"])
        except Exception:
            pass

        ok = 0
        fail = 0

        for idx, row in enumerate(get_rows_iter_for_processing(), start=1):
            if idx < START_FROM:
                continue

            row_id = get_row_id(row, idx)

            nombre = clean(getv(row, "nombre"))
            apellido1 = clean(getv(row, "apellido1"))

            if not nombre or not apellido1:
                append_run_log(idx, nombre, apellido1, "SKIP", page.url or "", "", "falta nombre/apellido1")
                if MODE in ("process_sqlite", "import_and_process_sqlite"):
                    sqlite_mark_error(row_id, "falta nombre/apellido1")
                continue

            cod_pago = ""
            motivo = ""

            try:
                print(f"[{row_id}] Procesando: {nombre} {apellido1}")

                ensure_session(page, timeout_ms=SESSION_TIMEOUT_MS)
                go_to_alta_socios_titulares(page)

                cod_pago, motivo = fill_form_from_row(page, row)
                set_document_fast(page, getv(row, "dni_nie_pasaporte"))

                assert_filled(page, "nombre", 'input[name="nombre"]')
                assert_filled(page, "apellido1", 'input[name="apellido1"]')

                if DRY_RUN:
                    wait_for_manual_save(page, timeout_ms=20 * 60 * 1000)
                    ok += 1
                    append_run_log(idx, nombre, apellido1, "OK_MANUAL", page.url or "", cod_pago, motivo)
                    if MODE in ("process_sqlite", "import_and_process_sqlite"):
                        sqlite_mark_ok(row_id, "OK manual")
                    continue

                if page.locator('button[type="submit"]').count() > 0:
                    page.locator('button[type="submit"]').first.click()
                elif page.locator('input[type="submit"]').count() > 0:
                    page.locator('input[type="submit"]').first.click()

                wait_for_manual_save(page, timeout_ms=2 * 60 * 1000)
                ok += 1
                append_run_log(idx, nombre, apellido1, "OK_AUTO", page.url or "", cod_pago, motivo)

                if MODE in ("process_sqlite", "import_and_process_sqlite"):
                    sqlite_mark_ok(row_id, "OK auto")

            except Exception as e:
                fail += 1
                append_run_log(idx, nombre, apellido1, "FAIL", page.url or "", cod_pago, motivo, error=str(e))
                if MODE in ("process_sqlite", "import_and_process_sqlite"):
                    sqlite_mark_error(row_id, str(e))

        print("\n--- FIN ---")
        print("OK:", ok)
        print("FAIL:", fail)

        input("Pulsa ENTER para cerrar navegador...")
        browser.close()


# =========================
# MAIN
# =========================
def main():
    create_sqlite_table_if_missing()

    if MODE == "import_csv_to_sqlite":
        import_csv_to_sqlite(CSV_PATH)
        return

    if MODE == "process_sqlite":
        process_rows_with_bot()
        return

    if MODE == "process_csv":
        process_rows_with_bot()
        return

    if MODE == "import_and_process_sqlite":
        import_csv_to_sqlite(CSV_PATH)
        process_rows_with_bot()
        return

    raise ValueError(f"MODE no válido: {MODE}")


if __name__ == "__main__":
    main()