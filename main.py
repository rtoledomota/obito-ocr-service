import os, io, re, uuid, hashlib, logging, time, base64
import gc
from datetime import datetime, timedelta
from fastapi import Request
import requests
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from fastapi import FastAPI, Header
from pydantic import BaseModel

logger = logging.getLogger("uvicorn")
logger.setLevel(logging.INFO)

# Ã¢â€â‚¬Ã¢â€â‚¬ Service account: suporta JSON inline via env var Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬
_SERVICE_ACCOUNT_JSON_ENV = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")
if _SERVICE_ACCOUNT_JSON_ENV and _SERVICE_ACCOUNT_JSON_ENV.strip().startswith("{"):
    _sa_path = "/tmp/service-account.json"
    with open(_sa_path, "w") as f:
        f.write(_SERVICE_ACCOUNT_JSON_ENV)
    os.environ["SERVICE_ACCOUNT_FILE"] = _sa_path
    logger.info("Service account criada a partir de GOOGLE_SERVICE_ACCOUNT_JSON.")

def _find_service_account():
    candidates = [
        os.getenv("SERVICE_ACCOUNT_FILE", ""),
        os.getenv("GOOGLE_APPLICATION_CREDENTIALS", ""),
        "./service-account.json",
        "./src/service-account.json",
        "/opt/render/project/src/service-account.json",
        "/opt/render/project/service-account.json",
        "/etc/secrets/service-account.json",
    ]
    for cand in candidates:
        if not cand or cand.startswith("AIza"):
            continue  # ignora API key usada como valor da env var
        if os.path.exists(cand):
            return cand
    return "./service-account.json"

SERVICE_ACCOUNT_FILE = _find_service_account()

# --- PATCH MEM-01 ---
try:
    import psutil as _psutil
    _HAS_PSUTIL = True
except Exception:
    _HAS_PSUTIL = False

MAX_PAGINAS_PDF_ABSOLUTO = int(os.getenv("MAX_PAGINAS_PDF_ABSOLUTO", "40"))
MAX_DIM_IMAGEM = int(os.getenv("MAX_DIM_IMAGEM", "1800"))
LOTE_OCR_PADRAO = int(os.getenv("LOTE_OCR_PADRAO", "3"))


def _rss_mb():
    if not _HAS_PSUTIL:
        return -1.0
    try:
        return round(_psutil.Process().memory_info().rss / 1024 / 1024, 1)
    except Exception:
        return -1.0


def _log_mem(etapa):
    logger.info("[MEM] %s: %s MB" % (etapa, _rss_mb()))


class PdfGrandeDemais(Exception):
    def __init__(self, motivo, detalhe, paginas=0):
        self.motivo = motivo
        self.detalhe = detalhe
        self.paginas = paginas
        super().__init__(detalhe)


SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]
SHEET_ID = os.getenv("SHEET_ID", "1ETms0jR61Idqxbfr0nBdTXJGOHeGWFBomQGIZHPUJTM")
DRIVE_FOLDER_ID = os.getenv("DRIVE_FOLDER_ID", "1iwc59VnBEhjuYtW-OoOYg-UKioQ81ZfN")

# Chaves Vision: tenta em ordem ate uma funcionar
VISION_KEYS = [k for k in [
    os.getenv("GOOGLE_VISION_API_KEY", ""),
    os.getenv("VISION_KEY", ""),
    "AIzaSyCKXbsF8UNL0WSoE4FAh4yVXJ1f9Y2tiSU",   # chave da aba Config
    "AIzaSyB-45eklgCjDOI9XXTqNRFkZtQmCOywgYM",   # chave antiga hardcoded
] if k]

# HEADER REAL da aba Auditoria (A-W)
ULTIMA_QUALIDADE_IMAGEM = None
HEADER = [
    "DATA_PROCESSAMENTO", "NOME_ARQUIVO", "STATUS", "QUALIDADE_SCORE",
    "NOME", "NOME_MAE", "NASCIMENTO", "IDADE_ANOS", "DATA_OBITO", "HORA_OBITO",
    "CIDADE_OBITO", "UF_OBITO", "CAUSA_MORTE", "CAUSA_BASICA", "CID_BASICA",
    "TIPO_OBITO", "DO_NUMERO", "MEDICO_ATESTANTE", "CRM_MEDICO",
    "PARTE_II", "INTERVALO_DOENCA_MORTE", "ERROS", "HASH_ARQUIVO", "QUALIDADE_IMAGEM",
    "PASTA_ORIGEM"
    "CID_AUTOMATICO"
]
if "PASTA_ORIGEM" not in HEADER:
    HEADER.append("PASTA_ORIGEM")

FORM_JUNK = [
    "nome do falecido", "data de nascimento", "data do Ã³bito", "data do obito",
    "endereÃ§o do local do acidente", "descriÃ§Ã£o sumÃ¡ria do evento",
    "complexo hospitalar de clÃ­nicas", "identificaÃ§Ã£o", "cartÃ³rio",
    "municÃ­pio de residÃªncia", "municÃ­pio de ocorrÃªncia", "local de ocorrÃªncia",
    "nome do mÃ©dico", "situaÃ§Ã£o conjugal", "raÃ§a/cor", "ocupaÃ§Ã£o habitual",
    "logradouro (rua", "bairro/distrito", "nome do pai", "nome da mÃ£e",
    "data do atestado", "assistÃªncia mÃ©dica", "parte ii", "causas da morte",
    "condiÃ§Ãµes e causas", "causas externas", "fetal ou menor",
    "preenchimento exclusivo", "republica federativa", "ministerio da saude",
    "declaracao de obito", "declaraÃ§Ã£o de Ã³bito", "seqÃ¼Ãªncia de causas",
    "sequencia de causas", "preencha o estado", "anote a cadeia",
    "anote somente", "devido ou como consequÃªncia", "tempo aproximado entre",
    "que contribuÃ­ram", "outras condiÃ§Ãµes significativas",
    "nascidos vivos", "nÃºmero de filhos", "tipo de gravidez", "tipo de parto",
    "peso ao nascer", "cartÃ£o sus", "naturalidade", "escolaridade",
    "meio de contato", "morte em relaÃ§Ã£o", "Ã³bito de mulher",
]

CITY_OCR_FIX = {
    "sÃ£o cantando do sul": "SÃ£o Caetano do Sul",
    "sÃ£o cenÃ¡rio do sul": "SÃ£o Caetano do Sul",
    "sÃ£o caetano sul": "SÃ£o Caetano do Sul",
    "caetano do sul": "SÃ£o Caetano do Sul",
    "sÃ£o carlos do sul": "SÃ£o Caetano do Sul",
    "sÃ£o gabriel do sul": "SÃ£o Caetano do Sul",
    "sÃ£o bernardo do sul": "SÃ£o Caetano do Sul",
    "sÃ£o lourenÃ§o do sul": "SÃ£o Caetano do Sul",
    "santo antÃ´nio do sul": "SÃ£o Caetano do Sul",
    "santa paula": "SÃ£o Caetano do Sul",
    "sÃ£o paulo - sp": "SÃ£o Paulo",
}

VALID_UFS = {"AC","AL","AP","AM","BA","CE","DF","ES","GO","MA","MT","MS","MG",
             "PA","PB","PR","PE","PI","RJ","RN","RS","RO","RR","SC","SP","SE","TO"}

CRITICAL_FIELDS = ["NOME", "NOME_MAE", "NASCIMENTO", "DATA_OBITO",
                   "CIDADE_OBITO", "UF_OBITO", "CAUSA_MORTE"]

# Ã¢â€â‚¬Ã¢â€â‚¬ Google API Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

def _get_credentials():
    return service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE, scopes=SCOPES
    )

def _get_drive_service():
    """Servico do Drive reaproveitado no processo inteiro."""
    global _SVC_DRIVE
    if _SVC_DRIVE is None:
        _SVC_DRIVE = build(
            "drive", "v3",
            credentials=_get_credentials(),
            cache_discovery=False,
        )
    return _SVC_DRIVE
def _get_duplicates_folder_id(drive):
    global _DUP_FOLDER_ID
    if _DUP_FOLDER_ID:
        return _DUP_FOLDER_ID
    q = "mimeType='application/vnd.google-apps.folder' and name='Duplicados' and trashed=false"
    try:
        res = drive.files().list(q=q, spaces="drive", fields="files(id)").execute()
        fl = res.get("files", [])
        if fl:
            _DUP_FOLDER_ID = fl[0]["id"]
        else:
            body = {"name": "Duplicados", "mimeType": "application/vnd.google-apps.folder",
                    "parents": [DRIVE_FOLDER_ID]}
            _DUP_FOLDER_ID = drive.files().create(body=body, fields="id").execute()["id"]
        logger.info(f"Pasta Duplicados: {_DUP_FOLDER_ID}")
    except Exception as e:
        logger.warning(f"Falha ao localizar/criar pasta Duplicados: {e}")
        _DUP_FOLDER_ID = None
    return _DUP_FOLDER_ID

def _move_to_duplicates(file_id, file_name):
    try:
        drive = _get_drive_service()
        folder_id = _get_duplicates_folder_id(drive)
        if not folder_id:
            logger.warning(f"{file_name}: sem pasta Duplicados, nao movendo")
            return
        parents = drive.files().get(fileId=file_id, fields="parents").execute().get("parents", [])
        up = {"addParents": folder_id, "fields": "id, parents"}
        if parents:
            up["removeParents"] = ",".join(parents)
        drive.files().update(fileId=file_id, body=up).execute()
        logger.info(f"{file_name}: movido para Duplicados")
    except Exception as e:
        logger.warning(f"{file_name}: falha ao mover para Duplicados: {e}")


_SVC_SHEETS = None
_SVC_DRIVE = None


def _get_sheets_service():
    """Servico do Sheets reaproveitado no processo inteiro."""
    global _SVC_SHEETS
    if _SVC_SHEETS is None:
        _SVC_SHEETS = build(
            "sheets", "v4",
            credentials=_get_credentials(),
            cache_discovery=False,
        )
    return _SVC_SHEETS


def _get_drive_service():
    """Servico do Drive reaproveitado no processo inteiro."""
    global _SVC_DRIVE
    if _SVC_DRIVE is None:
        _SVC_DRIVE = build(
            "drive", "v3",
            credentials=_get_credentials(),
            cache_discovery=False,
        )
    return _SVC_DRIVE
def _p55_col_letter(n):
    """Indice 1-based para letra de coluna (1 -> A, 25 -> Y)."""
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _ler_auditoria(linha_inicial):
    """Uma leitura de B<linha>:Y devolve (nomes, hashes, indice)."""
    nomes, hashes, indice = set(), {}, {}
    try:
        res = _get_sheets_service().spreadsheets().values().get(
            spreadsheetId=SHEET_ID,
            range="Auditoria_Unica!B%d:Y" % linha_inicial,
        ).execute()
        linhas = res.get("values", [])
        for i, row in enumerate(linhas, start=linha_inicial):
            if not row:
                continue
            nome = str(row[0]).strip() if len(row) > 0 else ""
            h = str(row[21]).strip() if len(row) > 21 else ""
            pasta = str(row[23]).strip() if len(row) > 23 else ""
            if nome and nome != "NOME_ARQUIVO":
                nomes.add(nome)
                chave = _comp_key(pasta, _norm_name(nome))
                if chave:
                    indice[chave] = i
            if h and h != "HASH_ARQUIVO":
                hashes[h] = True
        logger.info(
            "[PATCH55] Auditoria lida: %d linhas, %d nomes, %d hashes."
            % (len(linhas), len(nomes), len(hashes))
        )
    except Exception as e:
        logger.warning(f"Falha ao ler Auditoria: {e}")
    return nomes, hashes, indice


def _get_existing_data():
    """Mesma assinatura e mesmo retorno de antes."""
    nomes, hashes, _ = _ler_auditoria(1)
    return {"hashes": hashes, "names": nomes}


def _build_name_index() -> dict:
    """Mesma assinatura e mesmo retorno de antes."""
    _, _, indice = _ler_auditoria(2)
    return indice


def _ensure_sheet_header():
    try:
        svc = _get_sheets_service()
        res = svc.spreadsheets().values().get(
            spreadsheetId=SHEET_ID, range="Auditoria_Unica!1:1"
        ).execute()
        vals = res.get("values", [])
        linha = vals[0] if vals else []
        cabecalho = [str(c).strip() for c in linha if str(c).strip()]

        if cabecalho:
            logger.info("Cabecalho ja existe na planilha.")
            if "PASTA_ORIGEM" not in cabecalho:
                col = _p55_col_letter(len(cabecalho) + 1)
                svc.spreadsheets().values().update(
                    spreadsheetId=SHEET_ID,
                    range="Auditoria_Unica!%s1" % col,
                    valueInputOption="USER_ENTERED",
                    body={"values": [["PASTA_ORIGEM"]]},
                ).execute()
                logger.info("Coluna PASTA_ORIGEM adicionada (%s1)." % col)
            return True

        svc.spreadsheets().values().update(
            spreadsheetId=SHEET_ID,
            range="Auditoria_Unica!A1",
            valueInputOption="USER_ENTERED",
            body={"values": [HEADER]},
        ).execute()
        logger.info("Cabecalho escrito na planilha!")
        return True
    except Exception as e:
        logger.error(f"Erro ao garantir cabecalho: {e}")
        return False
def _norm_name(name) -> str:
    return " ".join(str(name).strip().lower().split())

def _comp_key(pasta, nome) -> str:
    pasta = (pasta or "").strip()
    nome = _norm_name(nome)
    return (nome) if pasta else nome


def _col_to_letter(idx: int) -> str:
    s, idx = "", idx + 1
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s

def _norm_do(do: str) -> str:
    import re as _re
    return _re.sub(r"[^A-Za-z0-9]", "", do.upper())

def _upsert_rows_to_sheet(rows, name_index=None):
    if not rows:
        return None
    if name_index is None:
        name_index = _build_name_index()
    try:
        sheets = _get_sheets_service()
        b_idx = HEADER.index("NOME_ARQUIVO") if "NOME_ARQUIVO" in HEADER else 1
        rows = [r + [""] * (len(HEADER) - len(r)) if len(r) < len(HEADER) else r for r in rows]
        to_append, last = [], None
        for row in rows:
            key = _norm_name(row[b_idx]) if len(row) > b_idx else ""
            _pasta_col = HEADER.index("PASTA_ORIGEM") if "PASTA_ORIGEM" in HEADER else -1
            _pasta_row = str(row[_pasta_col]).strip() if (_pasta_col >= 0 and len(row) > _pasta_col) else ""
            key = _comp_key(_pasta_row, key)
            if key and key in name_index:
                rownum = name_index[key]
                end_col = _col_to_letter(len(row) - 1)
                _rng = f"Auditoria_Unica!A{rownum}:{end_col}{rownum}"
                _ex = sheets.spreadsheets().values().get(
                    spreadsheetId=SHEET_ID, range=_rng
                ).execute().get("values", [])
                _old = _ex[0] if _ex else []
                def _score(r):
                    _crit = 0; _tot = 0
                    for _ci, _cn in enumerate(HEADER):
                        _v = r[_ci] if _ci < len(r) else ""
                        if isinstance(_v, str) and _v.strip():
                            _tot += 1
                            if _cn in CRITICAL_FIELDS:
                                _crit += 1
                    return (_crit, _tot)
                _sn, _so = _score(row), _score(_old)
                _st_id = HEADER.index("STATUS") if "STATUS" in HEADER else -1
                _is_verso = _st_id >= 0 and len(row) > _st_id and str(row[_st_id]).strip() == "VERSO"
                _old_verso = _st_id >= 0 and len(_old) > _st_id and str(_old[_st_id]).strip() == "VERSO"
                if _is_verso:
                    logger.info(f"{row[b_idx]}: VERSO forca sobrescrita (limpa contaminacao de Ressalva)")
                elif _old_verso:
                    # VERSO pegajoso: so sai se a nova linha for uma FRENTE real.
                    # Frente real = (NOME + DATA_OBITO) OU (MEDICO_ATESTANTE + CRM_MEDICO + DO_NUMERO)
                    _n_id = HEADER.index("NOME") if "NOME" in HEADER else -1
                    _d_id = HEADER.index("DATA_OBITO") if "DATA_OBITO" in HEADER else -1
                    _m_id = HEADER.index("MEDICO_ATESTANTE") if "MEDICO_ATESTANTE" in HEADER else -1
                    _c_id = HEADER.index("CRM_MEDICO") if "CRM_MEDICO" in HEADER else -1
                    _o_id = HEADER.index("DO_NUMERO") if "DO_NUMERO" in HEADER else -1
                    _nd = (_n_id >= 0 and len(row) > _n_id and str(row[_n_id]).strip()
                           and _d_id >= 0 and len(row) > _d_id and str(row[_d_id]).strip())
                    _med = (_m_id >= 0 and len(row) > _m_id and str(row[_m_id]).strip()
                            and _c_id >= 0 and len(row) > _c_id and str(row[_c_id]).strip()
                            and _o_id >= 0 and len(row) > _o_id and str(row[_o_id]).strip())
                    _frente_real = _nd or _med
                    if _frente_real:
                        logger.info(f"{row[b_idx]}: frente real substitui VERSO anterior")
                    else:
                        logger.info(f"{row[b_idx]}: mantendo VERSO (nova linha sem dados reais de frente)")
                        last = True
                        continue
                elif _so > _sn:
                    logger.info(f"{row[b_idx]}: mantendo dado existente (novo incompleto {_sn} vs existente {_so})")
                    last = True
                    continue
                last = sheets.spreadsheets().values().update(
                    spreadsheetId=SHEET_ID,
                    range=_rng,
                    valueInputOption="USER_ENTERED",
                    body={"values": [row]},
                ).execute()
                logger.info(f"Linha atualizada (upsert): {row[b_idx]}")
            else:
                to_append.append(row)
        if to_append:
            last = sheets.spreadsheets().values().append(
                spreadsheetId=SHEET_ID,
                range="Auditoria_Unica!A:A",
                valueInputOption="USER_ENTERED",
                insertDataOption="INSERT_ROWS",
                body={"values": to_append},
            ).execute()
        name_index.clear()
        name_index.update(_build_name_index())
        return last
    except Exception as e:
        logger.error(f"Erro no upsert da planilha: {e}")
        return None


def _append_rows_to_sheet(rows):
    try:
        sheets = _get_sheets_service()
        return sheets.spreadsheets().values().append(
            spreadsheetId=SHEET_ID,
            range="Auditoria_Unica!A:A",
            valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS",
            body={"values": rows},
        ).execute()
    except Exception as e:
        logger.error(f"Erro ao inserir na planilha: {e}")
        return None

def _download_image_bytes(file_id):
    drive = _get_drive_service()
    request = drive.files().get_media(fileId=file_id)
    fh = io.BytesIO()
    downloader = MediaIoBaseDownload(fh, request)
    done = False
    while not done:
        status, done = downloader.next_chunk()
    metadata = drive.files().get(fileId=file_id, fields="mimeType,name").execute()
    # Downscale para reduzir memoria (plano free ~512MB). Fallback seguro se Pillow ausente.
    try:
        from PIL import Image
        import io as _io
        _img = Image.open(_io.BytesIO(fh.getvalue()))
        _img = _img.convert("RGB")
        _img = _img.convert("L")
        _max_side = 2600
        _w, _h = _img.size
        if max(_w, _h) > _max_side:
            _ratio = _max_side / float(max(_w, _h))
            _img = _img.resize((int(_w * _ratio), int(_h * _ratio)), Image.LANCZOS)
        _out = _io.BytesIO()
        _img.save(_out, format="JPEG", quality=92)
        return _out.getvalue(), "image/jpeg"
    except Exception:
        return fh.getvalue(), metadata.get("mimeType", "image/jpeg")

# Ã¢â€â‚¬Ã¢â€â‚¬ Busca recursiva em subpastas Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

def _list_all_files_recursive(folder_id, drive, root_name=None):
    files = []
    page_token = None
    query = (f"'{folder_id}' in parents and "
             f"(mimeType contains 'image/' or mimeType='application/pdf') "
             f"and trashed=false")
    while True:
        response = drive.files().list(
            q=query, spaces="drive",
            fields="nextPageToken, files(id, name, mimeType, createdTime)",
            pageToken=page_token, orderBy="createdTime desc",
        ).execute()
        for _f in response.get("files", []):
            _f["folder"] = root_name or ""
            files.append(_f)
        page_token = response.get("nextPageToken")
        if not page_token:
            break
    page_token = None
    query_folders = (f"'{folder_id}' in parents and "
                     f"mimeType='application/vnd.google-apps.folder' and trashed=false")
    while True:
        response = drive.files().list(
            q=query_folders, spaces="drive",
            fields="nextPageToken, files(id, name)",
            pageToken=page_token,
        ).execute()
        for sub in response.get("files", []):
            if sub.get("name", "") == "Duplicados":
                logger.info(f"  -> Pulando pasta: {sub.get('name','unknown')}")
                continue
            logger.info(f"  -> Explorando subpasta: {sub.get('name','unknown')}")
            child_root = sub.get("name", "") if root_name is None else root_name
            files.extend(_list_all_files_recursive(sub["id"], drive, child_root))
        page_token = response.get("nextPageToken")
        if not page_token:
            break
    return files

def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _preprocess_image(image_bytes, max_dim=2600):
    """Pre-processa a imagem para melhorar a leitura OCR:
    upscale de imagens pequenas, autocontraste, nitidez e deskew leve (memoria controlada)."""
    from PIL import Image, ImageOps, ImageFilter
    import io as _io
    _has_cv = False
    try:
        import cv2
        import numpy as np
        _has_cv = True
    except Exception:
        _has_cv = False
    img = Image.open(_io.BytesIO(image_bytes))
    orig_w, orig_h = img.size
    if max(orig_w, orig_h) < 1800:
        _scale = 2000.0 / max(orig_w, orig_h)
        img = img.resize((int(orig_w * _scale), int(orig_h * _scale)), Image.LANCZOS)
    img = ImageOps.autocontrast(img, cutoff=1)
    img = img.filter(ImageFilter.SHARPEN)
    if _has_cv:
        try:
            _w, _h = img.size
            _small_w = 800
            _small_h = max(1, int(_h * _small_w / _w))
            _small = img.convert("L").resize((_small_w, _small_h), Image.LANCZOS)
            _arr = np.array(_small)
            _coords = np.column_stack(np.where(_arr > 128))
            if len(_coords) > 100:
                _angle = cv2.minAreaRect(_coords)[-1]
                if _angle < -45:
                    _angle = 90 + _angle
                if abs(_angle) > 0.3:
                    _gray = np.array(img.convert("L"))
                    (_gh, _gw) = _gray.shape
                    _center = (_gw // 2, _gh // 2)
                    _M = cv2.getRotationMatrix2D(_center, _angle, 1.0)
                    _rot = cv2.warpAffine(_gray, _M, (_gw, _gh), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
                    img = Image.fromarray(_rot).convert("RGB")
        except Exception:
            pass
    if max(img.size) > max_dim:
        img.thumbnail((max_dim, max_dim), Image.LANCZOS)
    _buf = _io.BytesIO()
    img.save(_buf, format="JPEG", quality=92)
    return _buf.getvalue()

def _downscale_image(image_bytes, max_dim=2600):
    """Reduz a imagem para no maximo max_dim px no maior lado (mantem proporcao).
    Reduz drasticamente a memoria e o payload enviado ao Gemini."""
    try:
        from PIL import Image
        logger.info(f"[DOWNLOAD] original {len(image_bytes)} bytes")
        import io as _io
        img = Image.open(_io.BytesIO(image_bytes))
        img = img.convert("L")
        w, h = img.size
        if max(w, h) > max_dim:
            ratio = max_dim / float(max(w, h))
            img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
        buf = _io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        out = buf.getvalue()
        buf.close()
        img.close()
        import gc; gc.collect()
        return out
        logger.info(f"[DOWNSCALE] imagem {w}x{h} -> {img.size[0]}x{img.size[1]} ({len(image_bytes)} bytes)")
    except Exception as e:
        logger.warning(f"[DOWNSCALE] nao aplicado: {e}")
        return image_bytes

# Ã¢â€â‚¬Ã¢â€â‚¬ OCR via Google Cloud Vision REST API (multi-chave) Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬



def _salvage_json_text(txt):
    """Extrai pares CHAVE:valor de um JSON truncado."""
    import re as _re
    _out = {}
    for _m in _re.finditer(r'"([A-Z_]+)"\s*:\s*"((?:[^"\]|\.)*)"', txt):
        _out[_m.group(1)] = _m.group(2)
    return _out

def _assess_image_quality(image_bytes):
    """Mede qualidade objetiva da imagem (sem visao humana): nitidez, resolucao, contraste, ocupacao de tinta."""
    try:
        from PIL import Image
        import io as _io
        img = Image.open(_io.BytesIO(image_bytes)).convert("L")
        w, h = img.size
        res = min(w, h)
        motivos = []
        score = 0
        if res >= 1200: score += 40
        elif res >= 800: score += 25
        else: motivos.append("baixa resolucao")
        try:
            import numpy as _np
            import cv2 as _cv
            arr = _np.array(img)
            lap = _cv.Laplacian(arr, _cv.CV_64F).var()
            contraste = arr.std()
            tinta = float((arr < 128).mean()) * 100
        except Exception:
            lap = 0; contraste = 0; tinta = 50
            motivos.append("sem_cv")
        if lap >= 100: score += 30
        elif lap >= 40: score += 15
        else: motivos.append("borrada")
        if contraste >= 40: score += 20
        elif contraste >= 20: score += 10
        else: motivos.append("contraste baixo")
        if 5 <= tinta <= 60: score += 10
        else: motivos.append("tinta anormal")
        return min(score, 100), ", ".join(motivos) if motivos else "OK"
    except Exception:
        return None, "erro_medicao"


def _is_verso_obito(raw_text):
    """VERSO = verso da DO sem NENHUM dado preenchido da frente.
    Principio de seguranca: em duvida, NAO e verso (evita perder dados bons)."""
    if not raw_text:
        return False
    tl = raw_text.lower()
    verso_ok = ("defini" in tl and ("legisla" in tl or "capitulo ix" in tl or "art. 77" in tl))
    if not verso_ok:
        return False
    import re as _re
    # Qualquer sinal de dado REAL da frente -> NAO e verso
    if _re.search(r"\d{1,2}[/\s.\-]\d{1,2}[/\s.\-]\d{2,4}", raw_text):
        return False
    if _re.search(r"crm[^\d]{0,12}\d{3,}", tl):
        return False
    if _re.search(r"(?:dr|dra)\.", tl):
        return False
    if _re.search(r"[a-d]\)\s*[a-zÃ¡Ã Ã¢Ã£Ã©ÃªÃ­Ã³Ã´ÃµÃº]", tl):
        return False
    if _re.search(r"do\s*(?:n[Âºo]|n[Ãºu]mero|[.#])[:]?\s*\d{4,}", tl) or        _re.search(r"d\.o\.[^\d]{0,15}\d{6,}", tl):
        return False
    # Decisao de VERSO 100% pelo texto bruto (antes do JSON).
    # O JSON e gerado pelo modelo a partir do proprio texto e sempre herda a Ressalva,
    # entao nao pode influenciar a classificacao verso vs frente.
    return True


def _extract_structured_from_image(image_bytes, mime_type="image/jpeg"):
    """Extracao estruturada dos campos da DO via modelo (JSON)."""
    import json as _json
    image_bytes = _preprocess_image(image_bytes)
    _q, _qm = _assess_image_quality(image_bytes)
    logger.info(f"[QUALIDADE] score={_q}/100 ({_qm})")
    global ULTIMA_QUALIDADE_IMAGEM
    ULTIMA_QUALIDADE_IMAGEM = _q
    gemini_key = os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", "")
    if not gemini_key:
        return {}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent?key={gemini_key}"
    prompt = (
        "Voce recebera a imagem de uma Declaracao de Obito (DO) brasileira, possivelmente preenchida a mao. "
        "Extraia os campos e responda SOMENTE com um objeto JSON valido, sem markdown e sem comentarios. "
        "Use string vazia para campo ilegivel ou ausente. Datas no formato DD/MM/AAAA e hora HH:MM. "
        'Campos: {"NOME": "", "NOME_MAE": "", "NASCIMENTO": "", "DATA_OBITO": "", "HORA_OBITO": "", '
        '"CIDADE_OBITO": "", "UF_OBITO": "", "TIPO_OBITO": "", "CAUSA_MORTE": "", "CAUSA_MORTE_2": "", '
        '"CAUSA_MORTE_3": "", "CAUSA_MORTE_4": "", "CAUSA_BASICA": "", "MEDICO_ATESTANTE": "", '
        '"CRM_MEDICO": "", "DO_NUMERO": ""}'
    )
    payload = {
        "contents": [{"parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image_bytes).decode("utf-8")}},
        ]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 4096, "responseMimeType": "application/json"},
    }
    try:
        resp = requests.post(url, json=payload, timeout=120)
        if resp.status_code != 200:
            logger.error(f"[OCR JSON] HTTP {resp.status_code}")
            return {}
        data = resp.json()
        cand = data.get("candidates", [{}])[0]
        parts = cand.get("content", {}).get("parts", [])
        txt = "".join(x.get("text", "") for x in parts).strip()
        _fence = chr(96) * 3
        txt = txt.strip()
        if txt.startswith(_fence):
            txt = txt[len(_fence):]
            if txt[:4].lower() == "json":
                txt = txt[4:]
        if txt.endswith(_fence):
            txt = txt[:-len(_fence)]
        txt = txt.strip()
        try:
            obj = _json.loads(txt)
        except Exception:
            obj = _salvage_json_text(txt)
        if not isinstance(obj, dict) or not obj:
            return {}
        preenchidos = [k for k, v in obj.items() if isinstance(v, str) and v.strip()]
        logger.info(f"[OCR JSON] campos preenchidos: {preenchidos}")
        return obj
    except Exception as e:
        logger.error(f"[OCR JSON] erro: {e}")
        return {}

def _ocr_image_from_bytes(image_bytes, mime_type="image/jpeg"):
    return _ocr_tiled(image_bytes, mime_type)

def _ocr_tiled(image_bytes, mime_type="image/jpeg", faixas=3):
    """OCR em faixas horizontais para garantir a leitura do rodape (causas, medico)."""
    image_bytes = _preprocess_image(image_bytes)
    gemini_key = os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", "")
    if not gemini_key:
        logger.error("[OCR] GEMINI_API_KEY nao configurada")
        return "", 0.0
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent?key={gemini_key}"
    prompt = (
        "Copie TODO o texto desta Declaracao de Obito EXATAMENTE como aparece, "
        "sem resumir, sem bullets, sem markdown, sem marcar campos como [Blank]. "
        "Transcreva cada rotulo e cada valor preenchido a mao, na ordem em que aparecem. "
        "NAO omita nenhuma linha. Inclua nome do falecido, data de nascimento, data do obito, municipio, UF e todas as causas da morte. Responda apenas com o texto transcrito, sem comentarios."
    )
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(image_bytes))
        w, h = img.size
        texts = []
        for i in range(faixas):
            top = int(h * i / faixas)
            bot = int(h * (i + 1) / faixas)
            faixa = img.crop((0, top, w, bot))
            buf = io.BytesIO()
            faixa.save(buf, format="JPEG", quality=92)
            img_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
            payload = {
                "contents": [{
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": "image/jpeg", "data": img_b64}},
                    ]
                }],
                "generationConfig": {"temperature": 0.1, "maxOutputTokens": 8192},
            }
            try:
                resp = requests.post(url, json=payload, timeout=90)
                if resp.status_code == 200:
                    data = resp.json()
                    _cand = data.get("candidates", [{}])[0]
                    parts = _cand.get("content", {}).get("parts", [])
                    _fr = _cand.get("finishReason", "?")
                    t = "".join(p.get("text", "") for p in parts).strip()
                    logger.info(f"[OCR FAIXA {i+1}/{faixas}] finishReason={_fr} | chars={len(t)}")
                    texts.append(t)
                else:
                    logger.error(f"[OCR FAIXA {i+1}] HTTP {resp.status_code}")
            except Exception as e:
                logger.error(f"[OCR FAIXA {i+1}] erro: {e}")
        img.close()
        full = "\n".join(x for x in texts if x)
        logger.info(f"[OCR GEMINI] OK - texto total: {len(full)} chars")
        try:
            import json as _json
            _jf = _extract_structured_from_image(image_bytes, mime_type)
            if _jf:
                full = full + "\n<FIELDS_JSON>" + _json.dumps(_jf, ensure_ascii=False)
        except Exception as _e:
            logger.error(f"[OCR JSON] merge erro: {_e}")
        return full, 1.0
    except Exception as e:
        logger.error(f"[OCR GEMINI] erro tiling: {e}")
        return "", 0.0

def _ocr_structured_fields(ocr_text):
    """Leitura estruturada (JSON Schema): extrai campos-chave da DO quando faltam."""
    import json as _json
    gemini_key = os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", "")
    if not gemini_key:
        return {}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent?key={gemini_key}"
    prompt = (
        "Abaixo esta o texto transcrito de uma Declaracao de Obito. Extraia os campos e devolva APENAS um JSON valido "
        "(sem markdown, sem comentarios), com as chaves exatas: NOME, NOME_MAE, NASCIMENTO "
        "(dd/mm/aaaa), DATA_OBITO (dd/mm/aaaa), HORA_OBITO (HH:MM), CIDADE_OBITO, UF_OBITO, "
        "CAUSA_MORTE (causa imediata, linha a da Parte I, SEM prefixo de letra), CAUSA_BASICA "
        "(linha d / causa basica, SEM prefixo), MEDICO_ATESTANTE, CRM_MEDICO, NUMERO_DO. "
        "Se um campo nao estiver visivel, use string vazia. "
        "Transcreva nomes e causas EXATAMENTE como escritos, sem abreviar."
    )
    payload = {
        "contents": [{"parts": [{"text": prompt + "\n\n" + ocr_text}]}],
        "generationConfig": {
            "temperature": 0.0,
            "maxOutputTokens": 1024,
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "properties": {
                    "NOME": {"type": "STRING"},
                    "NOME_MAE": {"type": "STRING"},
                    "NASCIMENTO": {"type": "STRING"},
                    "DATA_OBITO": {"type": "STRING"},
                    "HORA_OBITO": {"type": "STRING"},
                    "CIDADE_OBITO": {"type": "STRING"},
                    "UF_OBITO": {"type": "STRING"},
                    "CAUSA_MORTE": {"type": "STRING"},
                    "CAUSA_BASICA": {"type": "STRING"},
                    "MEDICO_ATESTANTE": {"type": "STRING"},
                    "CRM_MEDICO": {"type": "STRING"},
                    "NUMERO_DO": {"type": "STRING"}
                }
            }
        },
    }
    try:
        resp = requests.post(url, json=payload, timeout=90)
        if resp.status_code != 200:
            logger.error(f"[OCR JSON] HTTP {resp.status_code}")
            return {}
        data = resp.json()
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        txt = "".join(p.get("text", "") for p in parts).strip()
        try:
            return _json.loads(txt)
        except Exception:
            m = re.search(r"\{.*\}", txt, re.DOTALL)
            if m:
                try:
                    return _json.loads(m.group(0))
                except Exception:
                    return {}
            return {}
    except Exception as e:
        logger.error(f"[OCR JSON] erro: {e}")
        return {}

def _ocr_image_retry(image_bytes, mime_type="image/jpeg"):
    """Segunda leitura do OCR com prompt direcionado p/ imagens de baixa qualidade."""
    image_bytes = _preprocess_image(image_bytes)
    img_b64 = base64.b64encode(image_bytes).decode("utf-8")
    gemini_key = os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", "")
    if not gemini_key:
        return "", 0.0
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent?key={gemini_key}"
    prompt = (
        "Esta imagem pode ter QUALIDADE RUIM (torta, borrada ou com baixo contraste). "
        "Examine com atencao redobrada TODA a Declaracao de Obito e transcreva campo a campo, "
        "na ordem: Nome do falecido; Nome da mae; Data de nascimento; Data do obito e hora; "
        "Municipio e UF de ocorrencia; Tipo de obito; Causas da morte (Parte I e Parte II, na ordem a/b/c/d); "
        "CID se visivel; Nome e CRM do medico atestante; Numero da Declaracao. "
        "Escreva apenas o texto transcrito, sem comentarios, sem markdown."
    )
    payload = {
        "contents": [{"parts": [{"text": prompt},
                                {"inline_data": {"mime_type": mime_type, "data": img_b64}}]}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 4096},
    }
    try:
        resp = requests.post(url, json=payload, timeout=120)
        if resp.status_code != 200:
            return "", 0.0
        data = resp.json()
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        logger.info(f"[OCR GEMINI RETRY] OK - texto: {len(text)} chars")
        return text, 1.0
    except Exception as e:
        logger.error(f"[OCR GEMINI RETRY] erro: {e}")
        return "", 0.0
# Validacao / limpeza

def _is_valid_obito(ocr_text: str) -> bool:
    if not ocr_text or len(ocr_text.strip()) < 50:
        return False
    t = ocr_text.lower()
    if ("definiÃƒÆ’Â§ÃƒÆ’Âµes" in t or "definicoes" in t) and ("cid-10" in t or "nascimento vivo" in t):
        return False
    strong = ["declaraÃ§Ã£o de Ã³bito", "declaracao de obito", "atestado de Ã³bito",
              "nome do falecido", "causas da morte", "tipo de Ã³bito",
              "tipo de obito", "parte i", "parte ii"]
    if any(k in t for k in strong):
        return True
    if len(ocr_text.strip()) > 400 and ("Ã³bito" in t or "obito" in t):
        return True
    return False

def _clean_field(value: str) -> str:
    if not value:
        return ""
    v = str(value).strip()
    v = re.sub(r'\([^)]*\)', '', v).strip()
    if re.fullmatch(r'\d{4,}', v):
        return ""
    v = re.sub(r'(\D)\d{3,}\s*$', r'\1', v).strip()
    return v.strip()

def _collapse_repeats(text: str) -> str:
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r'\b([A-ZÃÃƒâ€°ÃÃƒâ€œÃƒÅ¡Ãƒâ€šÃƒÅ Ãƒâ€ÃƒÆ’Ãƒâ€¢Ãƒâ€¡][A-Za-zÃÃƒâ€°ÃÃƒâ€œÃƒÅ¡Ãƒâ€šÃƒÅ Ãƒâ€ÃƒÆ’Ãƒâ€¢Ãƒâ€¡]{8,})\s+\1\b', r'\1', text)
    return text

def _sanitize_person_name(value: str) -> str:
    if not value:
        return ""
    v = str(value).strip().rstrip("|.,;:")
    v = re.sub(r'\s*Munic[iÃ­]pio\s*/\s*UF\s*\(se\s+estrangeiro\s+informar\s+Pa[iÃ­]s\)[:.\s]*$', '', v, flags=re.IGNORECASE)
    v = re.sub(r'^Munic[iÃ­]pio\s*/\s*UF\s*\(se\s+estrangeiro\s+informar\s+Pa[iÃ­]s\)[:.\s]*', '', v, flags=re.IGNORECASE)
    v = re.sub(r'^(nome do falecido|nome do\(a\)|falecido|nome|data de nascimento'
               r'|nome do pai|nome da mae|nome da mÃ£e)\s*[:\-]?\s*', '', v, flags=re.IGNORECASE)
    if re.match(r'^\d{1,2}\s+[A-Za-zÃƒâ‚¬-Ã¿]', v):
        v = re.sub(r'^\d{1,2}\s+', '', v)
    v = re.sub(r'\s+(IdentificaÃ§Ã£o|CartÃ³rio|MÃ©dico|Nome do Pai|Nome da MÃ£e).*$',
               '', v, flags=re.IGNORECASE)
    v = _collapse_repeats(v).strip()
    low = v.lower()
    if any(j in low for j in FORM_JUNK):
        return ""
    if re.fullmatch(r'\d+', v) or len(v) < 5:
        return ""
    return v

def _clean_causa(value: str) -> str:
    if not value:
        return ""
    v = str(value).strip()
    v = re.sub(r'^\(?(?:a\s+)?\w+?\s+ou\s+estado\s+\w+?\s+que\s+causou\s+diretamente\s+a(?:\s+\w+)?\)?[: ]*', '', v, flags=re.IGNORECASE)
    v = re.sub(r'^[\u2022\u00b7\-\*]\s*', '', v).strip()
    v = re.sub(r'^99\s*ignorado(\s*99\s*ignorado)?', '', v, flags=re.IGNORECASE).strip()
    v = re.sub(r'^(?:causa\s+imediata|imediata)\s*[: ]*', '', v, flags=re.IGNORECASE).strip()
    v = re.sub(r'^a\s+(?=[A-Z\u00c0-\u00da])', '', v).strip()
    v = re.sub(r'^(?:parte\s+[iv]+)\s*[: ]*', '', v, flags=re.IGNORECASE).strip()
    v = re.sub(r'^\(?\d{2,3}\)?\s*\d{4,5}-?\d{4}\s*$', '', v).strip()
    v = re.sub(r'^99\s*[-.]?\s*ignorado(\s*99\s*[-.]?\s*ignorado)?', '', v, flags=re.IGNORECASE).strip()
    v = re.sub(r'^hoque\s+septico', 'choque septico', v, flags=re.IGNORECASE).strip()

    v = re.sub(r'^\(?a doenÃ§a ou estado mÃ³rbido que causou diretamente a morte\)?[: ]*',
               '', v, flags=re.IGNORECASE)
    v = re.sub(r'^(seqÃ¼Ãªncia|sequencia) de causas[^:]*[: ]*', '', v, flags=re.IGNORECASE)
    v = re.sub(r'^(devido ou como consequÃªncia de)[: ]*', '', v, flags=re.IGNORECASE)
    v = re.sub(r'^(causa bÃ¡sica|causa basica)[: ]*', '', v, flags=re.IGNORECASE)
    v = v.strip()
    if re.fullmatch(r'\d+\s*(anos?|meses?|dias?|horas?|min\w*)?', v, re.IGNORECASE):
        return ""
    low = v.lower()
    if any(j in low for j in FORM_JUNK):
        return ""
    return v

def _excel_serial_to_date(value):
    """Converte serial de data (Excel/planilha, ex.: 19665) para dd/mm/aaaa."""
    try:
        s = str(value).strip().replace(".", "").replace(",", "")
        if not re.fullmatch(r"\d{4,6}", s):
            return ""
        n = int(s)
        if n < 1:
            return ""
        _dt_conv = datetime(1899, 12, 30) + timedelta(days=n)
        if 1900 <= _dt_conv.year <= datetime.now().year + 1:
            return _dt_conv.strftime("%d/%m/%Y")
        return ""
    except Exception:
        return ""

def _normalize_date_ocr(raw: str) -> str:
    if not raw or not raw.strip():
        return ""
    raw = raw.strip()
    raw = re.sub(r"\s+", "", raw)
    raw = raw.replace(",", "/").replace("-", "/").replace(".", "/")
    partes = [p for p in raw.split("/") if p.strip()]
    if len(partes) != 3:
        nums = re.findall(r"\d+", raw)
        for n in nums:
            if len(n) == 8:
                d, m, a = int(n[0:2]), int(n[2:4]), int(n[4:8])
                if 1 <= d <= 31 and 1 <= m <= 12 and 1900 <= a <= 2100:
                    return f"{d:02d}/{m:02d}/{a}"
        return ""
    p1, p2, p3 = partes[0].strip(), partes[1].strip(), partes[2].strip()
    if not (p1.isdigit() and p2.isdigit() and p3.isdigit()):
        return ""
    d, m, y = int(p1), int(p2), int(p3)
    if len(p3) == 2:
        y += 2000 if y < 50 else 1900
    if 1 <= d <= 31 and 1 <= m <= 12 and 1900 <= y <= 2100:
        return f"{d:02d}/{m:02d}/{y}"
    return ""

def _forcar_ano_obito(valor: str) -> str:
    """DO sao sempre de 2026: corrige o ano lido errado pelo OCR."""
    if not valor:
        return valor
    m = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", str(valor))
    if not m:
        return valor
    return f"{int(m.group(1)):02d}/{int(m.group(2)):02d}/2026"

def _normalize_date(raw: str) -> str:
    if not raw or not raw.strip():
        return ""
    raw = re.sub(r'\([^)]*\)', '', raw.strip())
    raw = re.sub(r'[.\s]+', '/', raw)
    try:
        datetime.strptime(raw, "%d/%m/%Y")
        return raw
    except ValueError:
        pass
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            dt = datetime.strptime(raw, fmt)
            if 1900 <= dt.year <= datetime.now().year + 1:
                return dt.strftime("%d/%m/%Y")
        except ValueError:
            continue
    return ""

def _normalize_hora(raw: str) -> str:
    if not raw:
        return ""
    m = re.search(r'(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)', str(raw))
    if not m:
        m = re.search(r'(?<!\d)([01]?\d|2[0-3])[hH]([0-5]\d)(?!\d)', str(raw))
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    return ""

def _normalize_cidade(value: str) -> str:
    if not value:
        return ""
    v = str(value).strip().rstrip("|.,;:")
    v = re.sub(r'\s*Munic[iÃ­]pio\s*/\s*UF\s*\(se\s+estrangeiro\s+informar\s+Pa[iÃ­]s\)[:.\s]*$', '', v, flags=re.IGNORECASE)
    v = re.sub(r'^Munic[iÃ­]pio\s*/\s*UF\s*\(se\s+estrangeiro\s+informar\s+Pa[iÃ­]s\)[:.\s]*', '', v, flags=re.IGNORECASE)
    v = re.sub(r'\s*c.digo(?:\s+\d+)?(?:\s*UF\s*[A-Z]{2})?\s*$', '', v, flags=re.IGNORECASE)
    v = re.sub(r'^[.\-:;,\s]+', '', v)
    v = re.sub(r'\s*c.digo(?:\s+\d+)?(?:\s*UF\s*[A-Z]{2})?\s*$', '', v, flags=re.IGNORECASE)
    v = re.sub(r'^[.\-:;,\s]+', '', v)
    v = re.sub(r'\s*c.digo(?:\s+\d+)?(?:\s*UF\s*[A-Z]{2})?\s*$', '', v, flags=re.IGNORECASE)
    v = re.sub(r'^[.\-:;,\s]+', '', v)
    low = v.lower()
    if low in CITY_OCR_FIX:
        return CITY_OCR_FIX[low]
    if v.upper() in {"UF", "CEP", "MÃƒâ€°DICO", "MEDICO", "CARTÃƒâ€œRIO", "LOCAL DE OCORRÃƒÅ NCIA"}:
        return ""
    if re.fullmatch(r'\d+', v) or len(v) < 3:
        return ""
    if any(j in low for j in FORM_JUNK):
        return ""
    return v

def _normalize_uf(value: str) -> str:
    if not value:
        return ""
    uf = str(value).strip().upper()
    uf = {"IC": "SP"}.get(uf, uf)
    return uf if uf in VALID_UFS else ""

# Ã¢â€â‚¬Ã¢â€â‚¬ Parser da DO Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

def _find_block_value(text: str, labels: list, stop_labels: list = None) -> str:
    if stop_labels is None:
        stop_labels = []
    skip_headers = {
        "identificacao", "residencia", "ocorrencia", "cartorio", "medico",
        "causas externas", "condicoes e causas do obito",
        "fetal ou menor que 1 ano", "declaracao de obito",
        "republica federativa do brasil", "ministerio da saude",
        "hora", "1a via secretaria de saude", "via secretaria de saude",
        "tipo de obito", "data do obito", "nome do falecido",
        "nome do pai", "nome da mae", "cartao sus", "naturalidade",
    }
    lines = text.split("\n")
    for i, line in enumerate(lines):
        line_clean = line.strip()
        for label in labels:
            idx = line_clean.lower().find(label.lower())
            if idx == -1:
                continue
            resto = line_clean[idx + len(label):].strip().rstrip(":")
            if resto and not any(sl.lower() in resto.lower() for sl in stop_labels):
                if ":" in resto:
                    resto = resto.split(":")[-1].strip()
                val = _clean_field(resto)
                if val and len(val) > 1:
                    return val
            for j in range(i + 1, min(i + 25, len(lines))):
                candidate = lines[j].strip()
                if not candidate or len(candidate) < 2:
                    continue
                if re.match(r"^\d+\s+[A-ZÃÃƒâ€°ÃÃƒâ€œÃƒÅ¡Ãƒâ€šÃƒÅ Ãƒâ€ÃƒÆ’Ãƒâ€¢Ãƒâ€¡]", candidate):
                    continue
                cand_lower = candidate.lower().strip("|.,;:")
                if cand_lower in skip_headers:
                    continue
                if any(junk in cand_lower for junk in FORM_JUNK):
                    continue
                if len(candidate.split()) <= 1 and len(candidate) < 5:
                    continue
                if any(sl.lower() in candidate.lower() for sl in stop_labels):
                    break
                val = _clean_field(candidate)
                if val:
                    return val
            break
    return ""

def _find_name_fallback(text: str) -> str:
    lines = text.split("\n")
    candidates = []
    for line in lines:
        line = line.strip().rstrip("|.,;:")
        if not line or len(line) < 10:
            continue
        if re.match(r"^\d+\s", line):
            continue
        low = line.lower()
        if any(j in low for j in FORM_JUNK):
            continue
        if sum(1 for c in line if not c.isalpha() and not c.isspace()) > len(line) * 0.3:
            continue
        words = line.split()
        if len(words) < 2:
            continue
        parts = {"de", "da", "do", "das", "dos", "e", "van", "von"}
        caps = 0
        ok = True
        for w in words:
            wc = w.strip(".,;:")
            if not wc:
                continue
            if wc[0].isupper() or wc.lower() in parts:
                if wc[0].isupper():
                    caps += 1
            else:
                ok = False
                break
        if ok and caps >= 2:
            candidates.append(" ".join(w.strip("|.,;:") for w in words))
    if not candidates:
        return ""
    best = max(candidates, key=len)
    return _sanitize_person_name(best)

def _parsed_do_form(lines: list) -> dict:
    field_map = {1: "TIPO_OBITO", 2: "DATA_HORA_OBITO", 3: "CARTAO_SUS",
                 4: "NATURALIDADE", 5: "NOME", 6: "NOME_PAI", 7: "NOME_MAE"}
    field_values = {}
    current_field = None
    current_lines = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^(\d{1,2})\s+[A-Za-zÃƒâ‚¬-Ã¿]", line)
        if m:
            if current_field and current_lines:
                field_values[current_field] = "\n".join(current_lines)
            num = int(m.group(1))
            if num in field_map:
                current_field = num
                current_lines = []
                continue
        if current_field:
            current_lines.append(line)
    if current_field and current_lines:
        field_values[current_field] = "\n".join(current_lines)
    result = {}
    if 2 in field_values:
        txt = field_values[2]
        dm = re.search(r"(\d{2})(\d{2})(\d{4})", txt)
        if dm and 1 <= int(dm.group(2)) <= 12 and 1 <= int(dm.group(1)) <= 31:
            result["DATA_OBITO"] = _forcar_ano_obito(f"{int(dm.group(1)):02d}/{int(dm.group(2)):02d}/{dm.group(3)}")
        hm = re.search(r"(\d{1,2}):(\d{2})", txt)
        if hm:
            hora = _normalize_hora(f"{hm.group(1)}:{hm.group(2)}")
            if hora:
                result["HORA_OBITO"] = hora
    if 5 in field_values:
        nome = _sanitize_person_name(field_values[5].replace("\n", " "))
        if nome:
            result["NOME"] = nome
    if 7 in field_values:
        mae = _sanitize_person_name(field_values[7].replace("\n", " "))
        if mae:
            result["NOME_MAE"] = mae
    return result

def _detect_obito_type(text: str) -> str:
    if re.search(r'X\s*(Nao|NÃ£o)\s*fetal', text, re.IGNORECASE):
        return "NÃ£o Fetal"
    if re.search(r'X\s*Fetal', text) and not re.search(r'X\s*(Nao|NÃ£o)\s*fetal', text, re.IGNORECASE):
        return "Fetal"
    if re.search(r'\bFatal\b', text, re.IGNORECASE):
        return "NÃ£o Fetal"
    if re.search(r'\b(Nao|NÃ£o)\s*fetal\b', text, re.IGNORECASE):
        return "NÃ£o Fetal"
    if re.search(r'\bFetal\b', text, re.IGNORECASE):
        return "Fetal"
    return ""

def _extract_uf_ocorrencia(text: str) -> str:
    if not text:
        return ""
    ocorrencia_match = re.search(
        r'Local de ocorrÃªncia do Ã³bito[:\s]*\n?(.*?)(?:III[\)\.\s]|PREENCHEMENTO|IV[\)\.\s]|$)',
        text, re.DOTALL | re.IGNORECASE
    )
    if ocorrencia_match:
        uf_match = re.search(r'UF\s*[:\s]*([A-Z]{2})', ocorrencia_match.group(1))
        if uf_match:
            return _normalize_uf(uf_match.group(1))
    ufs = re.findall(r'(?<!MunicÃ­pio\s.*)UF\s*[:\s]*([A-Z]{2})', text)
    if ufs:
        return _normalize_uf(ufs[-1])
    return ""

def _parse_parte_i(text: str) -> dict:
    result = {"CAUSA_MORTE": "", "CAUSA_MORTE_2": "", "CAUSA_MORTE_3": "",
              "CAUSA_MORTE_4": "", "CAUSA_BASICA": ""}
    parte_i_match = re.search(
        r'PARTE\s+I[:\s]*\n?(.*?)(?:PARTE\s+II|Intervalo|PREENCHEMENTO|$)',
        text, re.DOTALL | re.IGNORECASE
    )
    if not parte_i_match:
        parte_i_match = re.search(
            r'Causas?\s+da?\s+morte[:\s]*\n?(.*?)(?:PARTE\s+II|Outras condiÃ§Ãµes|'
            r'Nome do mÃ©dico|CRM|$)',
            text, re.DOTALL | re.IGNORECASE
        )
    if not parte_i_match:
        return result

    bloco = parte_i_match.group(1)
    marcador = re.compile(r'^(?:\d+[\)\.]\s*|[a-dA-D][\)\.]\s*|[IVXivx]+[\)\.]\s*)(.*)$')
    rotulo = re.compile(
        r'^\s*(?:tempo aproximado|cid da causa|causa bÃ¡sica|causa basica|'
        r'data do atestado|ocorr[eÃª]ncia|assinatura|atestante|m[eÃ©]dico|medico)',
        re.IGNORECASE
    )
    causas = []
    for linha in bloco.splitlines():
        linha = linha.strip()
        if not linha:
            continue
        m = marcador.match(linha)
        if m:
            c = _clean_causa(m.group(1))
            if c and len(c) >= 3:
                causas.append(c)
        elif causas and not rotulo.match(linha):
            c = _clean_causa(linha)
            if c and len(c) >= 3:
                causas[-1] = f"{causas[-1]} {c}".strip()

    if not causas:
        linhas = re.findall(
            r'(?:\d[\)\.]\s*|[a-dA-D][\)\.]\s*|I[\)\.]\s*|II[\)\.]\s*|III[\)\.]\s*|IV[\)\.]\s*)'
            r'(.+?)(?=(?:\d[\)\.]\s*|[a-dA-D][\)\.]\s*|I[\)\.]\s*|II[\)\.]\s*|III[\)\.]\s*|IV[\)\.]\s*|$))',
            bloco
        )
        for l in linhas:
            c = _clean_causa(l)
            if c and len(c) >= 3:
                causas.append(c)

    if not causas:
        return result
    result["CAUSA_MORTE"] = causas[0]
    result["CAUSA_BASICA"] = causas[-1]
    if len(causas) > 1:
        result["CAUSA_MORTE_2"] = causas[1]
    if len(causas) > 2:
        result["CAUSA_MORTE_3"] = causas[2]
    if len(causas) > 3:
        result["CAUSA_MORTE_4"] = causas[3]
    return result

def parse_obito(text: str) -> dict:
    import json as _json
    import traceback as _tb
    _jf = {}
    if "<FIELDS_JSON>" in text:
        _raw = text.split("<FIELDS_JSON>", 1)[1].strip()
        logger.info("[PARSE] FIELDS_JSON encontrado, raw len=" + str(len(_raw)))
        try:
            _jf = _json.loads(_raw)
            logger.info("[PARSE] JSON parse OK, campos=" + str(sorted(_jf.keys())))
            _jf_pre = {k: v for k, v in _jf.items() if isinstance(v, str) and v.strip()}
            logger.info("[PARSE] JSON preenchidos: " + str(_jf_pre))
        except Exception as _e:
            logger.error("[PARSE] JSON parse FALHOU: " + str(_e) + " | raw=" + _raw[:200])
            _jf = {}
        text = text.split("<FIELDS_JSON>", 1)[0]
    _res = _parse_obito_regex(text)
    _aplicados = []
    for _k, _v in (_jf or {}).items():
        if _k in _res and isinstance(_v, str) and _v.strip():
            _res[_k] = _v.strip()
            _aplicados.append(_k)
    if _aplicados:
        logger.info("[PARSE] campos JSON aplicados: " + str(_aplicados))
    try:
        if _res.get("NASCIMENTO"):
            _res["NASCIMENTO"] = _normalize_date(_normalize_date_ocr(_res["NASCIMENTO"])) or _res["NASCIMENTO"]
        if _res.get("DATA_OBITO"):
            _res["DATA_OBITO"] = _forcar_ano_obito(_normalize_date(_normalize_date_ocr(_res["DATA_OBITO"]))) or _res["DATA_OBITO"]
        if _res.get("UF_OBITO"):
            _res["UF_OBITO"] = _normalize_uf(_res["UF_OBITO"]) or _res["UF_OBITO"]
        if _res.get("TIPO_OBITO") and _res["TIPO_OBITO"] not in ("Fetal", "Nao Fetal", "Nao fetal"):
            _res["TIPO_OBITO"] = ""
    except Exception as _e:
        logger.error("[PARSE] normalizacao falhou: " + str(_e) + " | " + _tb.format_exc())
    return _res

def _parse_obito_regex(text: str) -> dict:
    structured = {k: "" for k in HEADER}

    nome = _sanitize_person_name(_find_block_value(text, [
        "Nome do Falecido", "Nome do falecido", "Falecido", "Nome",
    ], stop_labels=["Nome do Pai", "Nome da MÃ£e", "Nome do pai", "Nome da mÃ£e"]))
    if not nome:
        nome = _sanitize_person_name(_parsed_do_form(text.split("\n")).get("NOME", ""))
    if not nome:
        nome = _find_name_fallback(text)
    structured["NOME"] = nome
    # --- Ponto 1a: limpar nome poluido com labels do formulario ---
    if nome and any(j in nome.lower() for j in FORM_JUNK):
        _labels = re.compile(
            r'descri[Ã§c][Ã£a]o sum[Ã¡a]ria|endere[Ã§c]o|logradouro|n[uÃº]mero|bairro|'
            r'munic[iÃ­]pio|c[oÃ³]digo|registro|complemento|cart[oÃ³]rio|'
            r'ocupa[Ã§c][Ã£a]o habitual|situa[Ã§c][Ã£a]o conjugal|ra[Ã§c]a/cor|'
            r'naturalidade|escolaridade|meio de contato|identifica[Ã§c][Ã£a]o', re.IGNORECASE)
        _partes = [p.strip().rstrip("|.,;:") for p in _labels.split(nome) if p.strip()]
        _nome_limpo = ""
        for _p in reversed(_partes):
            if len(_p.split()) >= 2 and not re.fullmatch(r'\d+', _p) \
               and not any(j in _p.lower() for j in FORM_JUNK):
                _nome_limpo = _p
                break
        structured["NOME"] = _sanitize_person_name(_nome_limpo) if _nome_limpo else ""

    mae = _sanitize_person_name(_find_block_value(text, [
        "Nome da MÃ£e", "Nome da mÃ£e", "Nome da Mae", "Nome da mae",
    ], stop_labels=["Nome do Pai", "Nome do pai", "EndereÃ§o", "Logradouro"]))
    if not mae:
        mae = _sanitize_person_name(_parsed_do_form(text.split("\n")).get("NOME_MAE", ""))
    structured["NOME_MAE"] = mae

    _raw_nasc = _find_block_value(text, [
        "Data de nascimento", "Data de Nascimento", "Nascimento", "Nasc.",
    ], stop_labels=["Data do Ã³bito", "Data do obito", "Idade"])
    structured["NASCIMENTO"] = _normalize_date(_normalize_date_ocr(_raw_nasc))
    if not structured["NASCIMENTO"]:
        _lines_t = text.split("\n")
        for i, line in enumerate(_lines_t):
            if "data de nascimento" in line.lower():
                for j in range(i, min(i + 4, len(_lines_t))):
                    cand = _lines_t[j].replace(" ", "")
                    for d in re.findall(r"\d{2}/\d{2}/\d{4}", cand):
                        parsed = _normalize_date(d)
                        if parsed:
                            structured["NASCIMENTO"] = parsed
                            break
                    if structured["NASCIMENTO"]:
                        break
            if structured["NASCIMENTO"]:
                break

        _raw_data_obito = ""
    for label in ["Data do Ã³bito", "Data de Ã³bito", "Data do obito", "Data de obito"]:
        for line in text.split('\n'):
            if label.lower() in line.lower():
                resto = line[line.lower().index(label.lower()) + len(label):].strip()
                m = re.search(r'(\d{1,2})[/\s](\d{1,2})[/\s](\d{2,4})', resto)
                if m:
                    _raw_data_obito = f"{m.group(1)} {m.group(2)} {m.group(3)}"
                hm = re.search(r'(\d{1,2}):(\d{2})', resto)
                if hm:
                    structured["HORA_OBITO"] = _normalize_hora(f"{hm.group(1)}:{hm.group(2)}")
                break
        if _raw_data_obito:
            break
    structured["DATA_OBITO"] = _forcar_ano_obito(_normalize_date(_normalize_date_ocr(_raw_data_obito)))
    if not structured.get("DATA_OBITO"):
        _m2 = re.search(r'Data\s+(?:do|de)\s+\S*?bito[^\n]*\n\s*([\d\s]{8,})', text, flags=re.IGNORECASE)
        if _m2:
            _dig2 = re.sub(r'\D', '', _m2.group(1))
            if re.fullmatch(r'\d{8}', _dig2):
                _dd, _mm, _yyyy = _dig2[0:2], _dig2[2:4], _dig2[4:8]
                if 1 <= int(_mm) <= 12 and 1 <= int(_dd) <= 31:
                    structured["DATA_OBITO"] = _forcar_ano_obito(f"{_dd}/{_mm}/{_yyyy}")

    _raw_hora = _find_block_value(text, [
        "Hora do Ã³bito", "Hora do obito", "Hora",
    ], stop_labels=["Data do Ã³bito", "Data do obito", "Local do Ã³bito", "Local do obito"])
    if _raw_hora:
        hora = _normalize_hora(_raw_hora)
        if hora:
            structured["HORA_OBITO"] = hora

    structured["CIDADE_OBITO"] = _normalize_cidade(_find_block_value(text, [
        "MunicÃ­pio de ocorrÃªncia", "Municipio de ocorrencia", "MunicÃ­pio de OcorrÃªncia",
    ]))
    structured["UF_OBITO"] = _normalize_uf(_extract_uf_ocorrencia(text))
    if not structured["UF_OBITO"]:
        structured["UF_OBITO"] = _normalize_uf(_find_block_value(text, ["UF"]))

    structured["TIPO_OBITO"] = _detect_obito_type(text)
    if structured["TIPO_OBITO"] not in ("Fetal", "NÃ£o Fetal", ""):
        structured["TIPO_OBITO"] = ""

    causas = _parse_parte_i(text)
    structured["CAUSA_MORTE"] = causas.get("CAUSA_MORTE", "")
    structured["CAUSA_MORTE_2"] = causas.get("CAUSA_MORTE_2", "")
    structured["CAUSA_MORTE_3"] = causas.get("CAUSA_MORTE_3", "")
    structured["CAUSA_MORTE_4"] = causas.get("CAUSA_MORTE_4", "")
    structured["CAUSA_BASICA"] = causas.get("CAUSA_BASICA", "")
    # --- Ponto 1b: deduplicar causas iguais em campos consecutivos ---
    _causas_seq = []
    for _k in ["CAUSA_MORTE", "CAUSA_MORTE_2", "CAUSA_MORTE_3", "CAUSA_MORTE_4"]:
        _v = _clean_causa(structured.get(_k, ""))
        _v = re.sub(r'^[a-z]\s+(?=[A-ZÃƒâ‚¬-ÃƒÅ¡])', '', _v, flags=re.IGNORECASE).strip()
        if _v:
            _causas_seq.append(_v)
    _causas_dedup = []
    for _c in _causas_seq:
        if not _causas_dedup or _c.lower() != _causas_dedup[-1].lower():
            _causas_dedup.append(_c)
    for _idx, _k in enumerate(["CAUSA_MORTE", "CAUSA_MORTE_2", "CAUSA_MORTE_3", "CAUSA_MORTE_4"]):
        structured[_k] = _causas_dedup[_idx] if _idx < len(_causas_dedup) else ""
    # --- 1b.3: CAUSA_BASICA duplicada da CAUSA_MORTE ---
    try:
        if (structured.get("CAUSA_MORTE") and structured.get("CAUSA_BASICA")
                and str(structured["CAUSA_BASICA"]).strip().lower() == str(structured["CAUSA_MORTE"]).strip().lower()):
            structured["CAUSA_BASICA"] = ""
    except Exception:
        pass
    structured["CAUSA_BASICA"] = _clean_causa(structured.get("CAUSA_BASICA", ""))

    structured["MEDICO_ATESTANTE"] = _clean_field(_find_block_value(text, [
        "MÃ©dico", "Medico", "Nome do MÃ©dico", "Nome do medico",
    ], stop_labels=["CRM"]))
    structured["CRM_MEDICO"] = _clean_field(_find_block_value(text, ["CRM"]))

    do_match = re.search(r'DeclaraÃ§Ã£o\s+de\s+Ãƒâ€œbito\s+(\d+(?:-\d+)?)', text, re.IGNORECASE)
    if do_match:
        structured["DO_NUMERO"] = do_match.group(1)

    parte_ii_match = re.search(
        r'PARTE\s+II[:\s]*\n?(.*?)(?:Outros episÃ³dios|Nome do mÃ©dico|CRM|$)',
        text, re.DOTALL | re.IGNORECASE
    )
    if parte_ii_match:
        p2 = re.sub(r'^que contribuÃ­ram para a morte[^:]*[: ]*', '',
                    parte_ii_match.group(1).strip(), flags=re.IGNORECASE)
        p2 = re.sub(r'^outras condiÃ§Ãµes significativas[^:]*[: ]*', '', p2, flags=re.IGNORECASE)
        p2 = _clean_field(p2[:200])
        if p2 and not any(j in p2.lower() for j in FORM_JUNK):
            structured["PARTE_II"] = p2
            structured["INTERVALO_DOENCA_MORTE"] = p2

    idade_raw = _find_block_value(text, ["Idade", "IDADE"])
    if idade_raw:
        nums = re.findall(r'\d+', idade_raw)
        if nums:
            structured["IDADE_ANOS"] = nums[0]

    return structured

# Ã¢â€â‚¬Ã¢â€â‚¬ Validacao Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

def validate_obito(structured: dict) -> None:
    # --- Limpeza da causa antes de validar (aumenta aprovados) ---

    # --- Deteccao de poluicao em campos criticos ---
    _padroes_lixo = re.compile(r'(?:data do atestado|descri[cÃ§][aÃ£]o sum[aÃ¡]ria|logradouro|n[uÃº]mero|bairro|munic[iÃ­]pio|c[oÃ³]digo|registro|ocupa[cÃ§][aÃ£]o habitual|tempo aproximado|parte\s*i{1,2}|devido ou como|m[eÃ©]dico|cremesp|crm[- ]?sp|uf[: ]|anos completos|menores de 1 ano|necr[oÃ³]psia|assistente|ocorr[eÃª]ncia|diagn[oÃ³]stico confirmado|fetal ou menor)', re.IGNORECASE)
    _poluido = []
    for _f in ("NOME", "NOME_MAE", "CAUSA_MORTE", "CAUSA_BASICA", "MEDICO_ATESTANTE", "CRM_MEDICO"):
        _v = str(structured.get(_f, "") or "").strip()
        if not _v:
            continue
        if _padroes_lixo.search(_v):
            _poluido.append(f"{_f} contem texto do formulario")
    if structured.get("CAUSA_MORTE") and re.search(r'^\s*(?:[bBaA](?:\)|\.)?|[Ã¢â‚¬Â¢])\s*[:.\-]?\s*', str(structured["CAUSA_MORTE"])):
        _poluido.append("CAUSA_MORTE com prefixo de marcador")
    if _poluido:
        structured["STATUS"] = "REVISAR"
        structured["ERROS"] = ((structured.get("ERROS", "") + " | ") if structured.get("ERROS") else "") + " | ".join(_poluido)

    _causa = str(structured.get("CAUSA_MORTE", "") or "").strip()
    if _causa:
        _causa = re.sub(r'^\s*(?:[a-dA-D](?:\)|\.)?|[.\-\u2022])\s*[:.\-]?\s*', '', _causa)
        _causa = re.sub(r'^(?:causa\s+(?:imediata|b[aÃ¡]sica|antecedente)|devido\s+ou\s+como\s+consequ[eÃª]ncia\s+de|tempo\s+aproximado\s+entre\s+o\s+in[iÃ­]cio|parte\s+ii?[:\s]*)[:\s\-]*', '', _causa, flags=re.IGNORECASE).strip()
        if re.search(r'\b(?:data do atestado|m[eÃ©]dico|ocorr[eÃª]ncia|assistente|diagn[oÃ³]stico confirmado)\b', _causa, flags=re.IGNORECASE) or re.fullmatch(r'[\d.\s]+', _causa):
            _causa = ""
        structured["CAUSA_MORTE"] = _causa
    if not structured.get("CAUSA_MORTE") and structured.get("CAUSA_BASICA"):
        structured["CAUSA_MORTE"] = str(structured.get("CAUSA_BASICA", "")).strip()
        structured["CAUSA_BASICA"] = ""
    missing = [f for f in CRITICAL_FIELDS if not structured.get(f)]
    score = round((len(CRITICAL_FIELDS) - len(missing)) / len(CRITICAL_FIELDS) * 100, 1)
    structured["QUALIDADE_SCORE"] = str(score)
    structured["QUALIDADE_IMAGEM"] = str(ULTIMA_QUALIDADE_IMAGEM) if ULTIMA_QUALIDADE_IMAGEM is not None else ""
    # --- Ponto 2: regras de consistencia cruzada ---
    _erros_extra = []
    _nome = structured.get("NOME", "")
    if _nome and any(j in _nome.lower() for j in FORM_JUNK):
        _erros_extra.append("Nome contem texto do formulario")
    _nasc = structured.get("NASCIMENTO", "")
    _dob = structured.get("DATA_OBITO", "")
    _idade = structured.get("IDADE_ANOS", "")
    if _nasc and _dob and _idade and _idade.isdigit():
        try:
            from datetime import datetime, timedelta as _dt
            _calc = (_dt.strptime(_dob, "%d/%m/%Y") - _dt.strptime(_nasc, "%d/%m/%Y")).days // 365
            if abs(_calc - int(_idade)) > 5:
                _erros_extra.append(f"Idade inconsistente com datas (calculada ~{_calc})")
        except Exception:
            pass
    if structured.get("TIPO_OBITO") == "Fetal" and not structured.get("CAUSA_MORTE"):
        _erros_extra.append("Obito fetal sem causa de morte")
    if _erros_extra:
        structured["STATUS"] = "REVISAR"
        structured["ERROS"] = ((structured.get("ERROS", "") + " | ") if structured.get("ERROS") else "") + " | ".join(_erros_extra)
    if missing:
        structured["STATUS"] = "REVISAR"
        structured["ERROS"] = " | ".join(f"Campo critico ausente: {f}" for f in missing)
    else:
        structured["STATUS"] = "OK"
        structured["ERROS"] = ""

# Ã¢â€â‚¬Ã¢â€â‚¬ Processamento individual (com dedup) Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

def _process_single_image(file_id, file_name, existing):
    logger.info(f"Processando: {file_name} ({file_id})")
    try:
        image_bytes, mime_type = _download_image_bytes(file_id)
    except Exception as e:
        return {"NOME_ARQUIVO": file_name, "STATUS": "ERRO_DRIVE", "ERROS": str(e)}
    h = _sha256_bytes(image_bytes)
    if h in existing["hashes"]:
        logger.info(f"{file_name}: hash ja existente, pulando")
        _move_to_duplicates(file_id, file_name)
        return {"NOME_ARQUIVO": file_name, "STATUS": "DUPLICADO", "ERROS": ""}
    try:
        raw_text, confidence = _ocr_image_from_bytes(image_bytes, mime_type)
        for _ci in range(0, len(raw_text), 500):
            logger.info(f"[OCR FULL {_ci//500+1}] " + raw_text[_ci:_ci+500])
        if raw_text:
            logger.info(f"[OCR RESPONSE] {file_name}: {raw_text[:300]}")
    except Exception as e:
        return {"NOME_ARQUIVO": file_name, "STATUS": "ERRO_OCR", "ERROS": str(e)}

    # --- Deteccao de VERSO (pagina de tras da DO) ---
    if _is_verso_obito(raw_text):
        logger.warning(f"{file_name}: verso da DO detectado, STATUS=VERSO (sem campos da frente)")
        return {"NOME_ARQUIVO": file_name, "STATUS": "VERSO",
                "ERROS": "Imagem e o verso da DO (instrucoes/legislacao/ressalva)"}

    try:
        del image_bytes
    except Exception:
        pass
    gc.collect()
    if not _is_valid_obito(raw_text):
        logger.warning(f"{file_name}: nao reconhecido como DO, pulando")
        return {"NOME_ARQUIVO": file_name, "STATUS": "REJEITADO",
                "ERROS": "Imagem nao contem uma Declaracao de Obito valida"}
    try:
        structured = parse_obito(raw_text)
    except Exception as e:
        structured = {k: "" for k in HEADER}
        structured["ERROS"] = f"Erro no parser: {e}"
    structured["HASH_ARQUIVO"] = h
    structured["HASH_CONTEUDO"] = _sha256_text(raw_text)

    # --- JSON estruturado: fonte autoritativa ---
    if "<FIELDS_JSON>" in raw_text:
        import json as _jmod
        _rawj = raw_text.split("<FIELDS_JSON>", 1)[1].strip()
        try:
            _jf2 = _jmod.loads(_rawj)
            _aplic2 = []
            for _k in ("NOME", "NOME_MAE", "NASCIMENTO", "DATA_OBITO", "HORA_OBITO",
                       "CIDADE_OBITO", "UF_OBITO", "TIPO_OBITO", "CAUSA_MORTE",
                       "CAUSA_MORTE_2", "CAUSA_MORTE_3", "CAUSA_MORTE_4", "CAUSA_BASICA",
                       "MEDICO_ATESTANTE", "CRM_MEDICO", "DO_NUMERO"):
                _v2 = _jf2.get(_k)
                if isinstance(_v2, str) and _v2.strip():
                    _val2 = _v2.strip()
                    if _k == "DATA_OBITO" and structured.get("DATA_OBITO"):
                        continue
                    if _k in ("NASCIMENTO", "DATA_OBITO"):
                        _norm2 = _normalize_date(_normalize_date_ocr(_val2))
                        if not _norm2:
                            _norm2 = _excel_serial_to_date(_val2)
                        _val2 = _norm2 or _val2
                        if _k == "DATA_OBITO":
                            _val2 = _forcar_ano_obito(_val2) or _val2
                    elif _k == "HORA_OBITO":
                        _val2 = _normalize_hora(_val2) or _val2
                    elif _k == "UF_OBITO":
                        _val2 = _normalize_uf(_val2) or _val2
                    if _val2:
                        structured[_k] = _val2
                        _aplic2.append(_k)
            if _aplic2:
                logger.info("[JSON APLICADO] " + file_name + ": " + str(_aplic2))
            else:
                logger.warning("[JSON APLICADO] " + file_name + ": nenhum valor preenchido no JSON")
        except Exception as _e2:
            logger.error("[JSON APLICADO] " + file_name + ": erro " + str(_e2))

    # --- Recuperacao estruturada (JSON Schema): so quando faltam campos criticos ---
    _missing_crit = [f for f in CRITICAL_FIELDS if not structured.get(f)]
    if _missing_crit and raw_text and "<FIELDS_JSON>" not in raw_text:
        try:
            _json_fields = _ocr_structured_fields(raw_text)
            if _json_fields:
                for _k in ("NOME", "NOME_MAE", "NASCIMENTO", "DATA_OBITO", "HORA_OBITO",
                           "CIDADE_OBITO", "UF_OBITO", "CAUSA_MORTE", "CAUSA_BASICA",
                           "MEDICO_ATESTANTE", "CRM_MEDICO"):
                    if not structured.get(_k) and _json_fields.get(_k):
                        _v = str(_json_fields[_k]).strip()
                        if _k in ("NASCIMENTO", "DATA_OBITO"):
                            _norm = _normalize_date(_normalize_date_ocr(_v))
                            if not _norm:
                                _norm = _excel_serial_to_date(_v)
                            _v = _norm
                        elif _k == "HORA_OBITO":
                            _v = _normalize_hora(_v)
                        if _v:
                            structured[_k] = _v
        except Exception:
            pass


    try:
        del raw_text
    except Exception:
        pass
    gc.collect()
    validate_obito(structured)
    structured["DATA_PROCESSAMENTO"] = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    structured["NOME_ARQUIVO"] = file_name
    return structured

# Ã¢â€â‚¬Ã¢â€â‚¬ Batch Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

STOP_REQUESTED = False
_BATCH_INFO = {"active": False, "current": "", "processed": 0, "duplicates": 0,
               "rejected": 0, "failed": 0, "total": 0, "stop_pending": False}

def _run_batch(limit: int, reprocess: bool = False, min_score: float = None, files: str = None, folder: str = None) -> dict:
    logger.info(f"Iniciando {'reprocessamento' if reprocess else 'batch'} com limit={limit}")
    try:
        drive = _get_drive_service()
        logger.info(f"Listando arquivos recursivamente de {DRIVE_FOLDER_ID}...")
        all_files = _list_all_files_recursive(DRIVE_FOLDER_ID, drive)
        total = len(all_files)
        logger.info(f"Total de arquivos no Drive: {total}")
        # Filtro por min_score (reprocessar so as de score baixo) ou files (nomes especificos)
        if reprocess and (min_score is not None or files):
            low_names = set()
            if min_score is not None:
                try:
                    sheets = _get_sheets_service()
                    res = sheets.spreadsheets().values().get(
                        spreadsheetId=SHEET_ID, range="Auditoria_Unica!B:D"
                    ).execute()
                    for r in res.get("values", []):
                        if len(r) < 3:
                            continue
                        fname = str(r[0]).strip()
                        try:
                            sc = float(r[2])
                        except Exception:
                            continue
                        if fname and fname != "NOME_ARQUIVO" and fname != "STATUS" and sc < min_score:
                            low_names.add(fname)
                except Exception as e:
                    logger.warning(f"Falha ao ler scores da planilha: {e}")
            if files:
                if isinstance(files, str):
                    _lista = files.split(",")
                else:
                    _lista = files
                for f in _lista:
                    f = f.strip()
                    if f:
                        low_names.add(f)
            if low_names:
                to_process = [img for img in all_files if img.get("name", "") in low_names]
                logger.info(f"Filtro aplicado: {len(to_process)} arquivos (min_score={min_score}, files={files})")
                if min_score is not None and not files:
                    to_process = to_process[:limit]
            else:
                to_process = all_files[:limit]
        else:
            to_process = all_files[:limit]
        if folder:
            folder_norm = str(folder).strip().upper()
            _idx_comp = _build_name_index()
            to_process = [
                f for f in all_files
                if (f.get("folder") or "").strip().upper() == folder_norm
                and _comp_key(f.get("folder", ""), f.get("name", "")) not in _idx_comp
            ][:limit]
            logger.info(f"Filtro por pasta {folder_norm}: {len(to_process)} novos para processar")
        existing = {"hashes": {}, "names": set()} if reprocess else _get_existing_data()
        if not reprocess and not folder:
            _ex_names = {_norm_name(n) for n in existing.get("names", set())}
            to_process = [f for f in all_files if _norm_name(f.get("name", "")) not in _ex_names][:limit]
        _NAME_INDEX = _build_name_index()
        rows_to_insert = []
        processed, duplicates, rejected, failed = 0, 0, 0, 0
        duplicate_names, rejected_names, failed_names = [], [], []
        _ensure_sheet_header()
        _BATCH_INFO["active"] = True
        _BATCH_INFO["total"] = len(to_process)
        for img in to_process:
            if STOP_REQUESTED:
                logger.info("Parada solicitada. Encerrando batch de forma graciosa.")
                _BATCH_INFO["active"] = False
                break
            _BATCH_INFO["current"] = img.get("name", "unknown")
            time.sleep(1)
            row = _process_single_image(img["id"], img.get("name", "unknown"), existing)
            if not str(row.get("CID_BASICA", "") or "").strip():
                try:
                    import re as _re30
                    _txt_c = " ".join(str(row.get(f, "") or "") for f in ("CAUSA_MORTE", "CAUSA_BASICA", "PARTE_II", "INTERVALO_DOENCA_MORTE"))
                    if not _re30.search(r"[A-TV-Z][0-9]{2}(\.[0-9]{1,2})?", _txt_c, _re30.I):
                        _u = _re30.sub(r"[^a-z0-9 ]", " ", _txt_c.lower())
                        _corr = {"hoque":"choque","chaque":"choque","sipse":"sepse","sipsis":"sepsis","sepsie":"sepse","sepsse":"sepse","septicemia":"sepse","sipsis":"sepse","aquexia":"caquexia","arcinomatose":"carcinomatose","olangite":"colangite","or pulmonale":"cor pulmonale","noxia":"anoxia","encerfalopatia":"encefalopatia","encelalopatia":"encefalopatia","bronconeumonia":"broncopneumonia","roncopneumonia":"broncopneumonia","ronconeumonia":"broncopneumonia","paroda":"parada","abdomen":"abdome","abdomem":"abdome","bdome":"abdome","cidose":"acidose","infeccao":"infeccao"}
                        _norm = " ".join(_corr.get(w, w) for w in _u.split())
                        _tab = {
                            "choque septico":"R57.2","sepse":"A41.9","sipsis nao especificada":"A41.9","choque hipovolemico":"R57.1","choque hemorragico":"R57.1","choque cardiogenico":"R57.0","choque distributivo":"R57.8","insuficiencia respiratoria":"J96.0","parada cardiorrespiratoria":"I46.9","pneumonia bacteriana":"J15.9","pneumonia viral":"J12.9","pneumonia broncoaspirativa":"J69.0","pneumonia":"J18.9","broncopneumonia":"J18.0","pneumonia adquirida na comunidade":"J18.9","pneumonia nosocomial":"J18.9","infeccao do trato urinario":"N39.0","infeccao trato urinario":"N39.0","infeccao urinaria":"N39.0","insuficiencia renal aguda":"N17.9","insuficiencia renal":"N19","doenca renal cronica":"N18.9","lesao renal aguda":"N17.9","dpoc":"J44.9","doenca pulmonar obstrutiva cronica":"J44.9","insuficiencia cardiaca congestiva":"I50.9","insuficiencia cardiaca":"I50.9","infarto agudo do miocardio":"I21.9","iam":"I21.9","acidente vascular encefalico":"I64","avc":"I64","abdome agudo obstrutivo":"K56.9","abdome agudo vascular":"K55.0","abdome agudo perfurativo":"K65.9","abdome agudo":"R10.0","hemorragia digestiva alta":"K92.2","cirrose hepatica":"K74.6","insuficiencia hepatica":"K72.9","pancreatite aguda":"K85.9","colangite":"K83.0","edema agudo de pulmao":"J81","tromboembolismo pulmonar":"I26.9","te p":"I26.9","caquexia":"R64","demencia vascular":"F01.9","demencia":"F03.9","sindrome da fragilidade do idoso":"R54","sindrome da imobilidade":"R54","alzheimer":"G30.9","parkinson":"G20","diabetes mellitus":"E14.9","hipertensao arterial sistemica":"I10","has":"I10","fibrilacao atrial":"I48","cardiopatia isquemica":"I25.9","sepse neonatal":"P36.9","prematuridade":"P07.3","anoxia ao feto":"P20.9","anoxia cerebral":"G93.1","encefalopatia hepatica":"K72.9","bacteremia":"A49.9","peritonite":"K65.9","neoplasia maligna da mama":"C50.9","neoplasia de mama":"C50.9","neoplasia maligna de pulmao":"C34.9","neoplasia de pulmao":"C34.9","cancer de pulmao":"C34.9","metastase pulmonar":"C78.0","neoplasia de prostata":"C61","carcinoma de esofago":"C15.9","adenocarcinoma gastrico":"C16.9","neoplasia gastrica":"C16.9","carcinoma hepatocelular":"C22.0","neoplasia maligna da bexiga":"C67.9","neoplasia colon sigmoide":"C18.7","neoplasia maligna do colon":"C18.9","neoplasia de colon":"C18.9","adenocarcinoma ductal pancreatico":"C25.9","neoplasia maligna de rim":"C64","neoplasia maligna de ovario":"C56","neoplasia maligna do estomago":"C16.9","neoplasia maligna da orofaringe":"C10.9","neoplasia maligna de glote":"C32.0","mieloma multiplo":"C90.0","leucemia linfoide cronica":"C91.1","neoplasia maligna":"C80.9","neoplasia":"C80.9","septicemia":"A41.9"
                        }
                        for _k, _v in _tab.items():
                            if _k in _norm:
                                row["CID_BASICA"] = _v
                                row["CID_AUTOMATICO"] = "SIM"
                                break
                except Exception:
                    pass
            row["PASTA_ORIGEM"] = img.get("folder", "")
            if not str(row.get("CID_BASICA", "") or "").strip():
                try:
                    import re as _re
                    _cid_pat = _re.compile(r"([A-TV-Z][0-9]{2}(\.[0-9]{1,2})?)", _re.I)
                    _cands = []
                    for _f in ("CAUSA_MORTE", "CAUSA_BASICA", "PARTE_II", "INTERVALO_DOENCA_MORTE", "NOME"):
                        _txt = str(row.get(_f, "") or "")
                        _m = _cid_pat.search(_txt)
                        if _m:
                            _cands.append(_m.group(1).upper())
                    if _cands:
                        row["CID_BASICA"] = _cands[0]
                except Exception:
                    pass
            if not str(row.get("IDADE_ANOS", "") or "").strip():
                try:
                    import datetime as _dt
                    _n = row.get("NASCIMENTO")
                    _d = row.get("DATA_OBITO") or row.get("DATA_PROCESSAMENTO")
                    _base = _dt.date(1899, 12, 30)
                    def _serial(v):
                        if isinstance(v, (int, float)) and v:
                            return float(v)
                        if isinstance(v, str) and v.strip():
                            m = re.match(r'^(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})$', v.strip())
                            if m:
                                dd, mm, yyyy = int(m.group(1)), int(m.group(2)), int(m.group(3))
                                try:
                                    d = _dt.date(yyyy, mm, dd)
                                    return (d - _base).days
                                except Exception:
                                    return None
                        return None
                    _ns = _serial(_n)
                    _ds = _serial(_d)
                    if _ns and _ds:
                        _anos = int((_ds - _ns) / 365.25)
                        if 0 <= _anos <= 120:
                            row["IDADE_ANOS"] = _anos
                except Exception:
                    pass
            if not str(row.get("IDADE_ANOS", "") or "").strip():
                try:
                    _n = row.get("NASCIMENTO")
                    _d = row.get("DATA_OBITO") or row.get("DATA_PROCESSAMENTO")
                    if isinstance(_n, (int, float)) and isinstance(_d, (int, float)) and _n and _d:
                        _anos = int((_d - _n) / 365.25)
                        if 0 <= _anos <= 120:
                            row["IDADE_ANOS"] = _anos
                except Exception:
                    pass
            gc.collect()
            status = row.get("STATUS", "")
            if status == "DUPLICADO":
                duplicates += 1
                duplicate_names.append(img.get("name", "unknown"))
                continue
            if status == "REJEITADO":
                rejected += 1
                rejected_names.append(img.get("name", "unknown"))
                continue
            if status in ("ERRO_DRIVE", "ERRO_OCR"):
                failed += 1
                failed_names.append(img.get("name", "unknown"))
                continue
            processed += 1
            if row.get("HASH_ARQUIVO"):
                existing["hashes"][row["HASH_ARQUIVO"]] = True
            if row.get("NOME_ARQUIVO"):
                existing["names"].add(row["NOME_ARQUIVO"])
            rows_to_insert.append([row.get(h, "") for h in HEADER])
            # Grava incrementalmente a cada imagem (evita perda se o servico reiniciar)
            if len(rows_to_insert) >= 1:
                _res = _upsert_rows_to_sheet(rows_to_insert, _NAME_INDEX)
                if _res:
                    logger.info(f"Linha persistida: {row.get('NOME_ARQUIVO','')}")
                else:
                    logger.error(f"Falha ao persistir linha: {row.get('NOME_ARQUIVO','')}")
                rows_to_insert = []
            _BATCH_INFO["processed"] = processed
            _BATCH_INFO["duplicates"] = duplicates
            _BATCH_INFO["rejected"] = rejected
            _BATCH_INFO["failed"] = failed

        _BATCH_INFO["active"] = False
        _BATCH_INFO["current"] = ""
        if not STOP_REQUESTED:
            _BATCH_INFO["stop_pending"] = False
        msg = (f"{processed} processadas, {duplicates} duplicadas puladas, "
               f"{rejected} rejeitadas, {failed} falhas (total no Drive: {total})")
        return {"success": True, "total": total, "new": len(to_process),
                "processed": processed, "duplicates": duplicates,
                "rejected": rejected, "failed": failed,
                "duplicated_files": duplicate_names,
                "rejected_files": rejected_names,
                "failed_files": failed_names,
                "sheet_id": SHEET_ID, "message": msg, "requestId": str(uuid.uuid4())}
    except Exception as e:
        logger.error(f"Erro no batch: {e}", exc_info=True)
        return {"success": False, "error": str(e), "message": "Erro interno"}

# Ã¢â€â‚¬Ã¢â€â‚¬ Dedupe da aba Auditoria Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

def _dedupe_auditoria(sheet_id: str = SHEET_ID, destino: str = "Auditoria_LIMPA", dry_run: bool = True) -> dict:
    """Remove duplicatas mantendo o melhor registro por NOME_ARQUIVO."""
    sheets = _get_sheets_service()
    result = sheets.spreadsheets().values().get(
        spreadsheetId=sheet_id, range="Auditoria_Unica!A1:Z"
    ).execute()
    rows = result.get("values", [])
    if not rows:
        return {"success": False, "message": "Aba Auditoria_Unica vazia"}
    header = rows[0]
    if "QUALIDADE_IMAGEM" not in header:
        logger.warning("[PATCH65] cabecalho sem QUALIDADE_IMAGEM; linha 1 de Auditoria_Unica nao sera reescrita")
    data = rows[1:]

    def _idx(col, padrao):
        try:
            return header.index(col)
        except ValueError:
            return padrao

    i_name = _idx("NOME_ARQUIVO", 1)
    i_status = _idx("STATUS", 2)
    i_score = _idx("QUALIDADE_SCORE", 3)
    i_hash = _idx("HASH_ARQUIVO", -1)
    i_pasta = _idx("PASTA_ORIGEM", -1)

    def _score(row):
        if len(row) <= i_score:
            return -1.0
        try:
            return float(str(row[i_score]).replace(",", "."))
        except Exception:
            return -1.0

    def _key(row):
        nome = _norm_name(row[i_name]) if len(row) > i_name else ""
        pasta = str(row[i_pasta]).strip() if (i_pasta >= 0 and len(row) > i_pasta) else ""
        if nome:
            return _comp_key(pasta, nome)
        if i_hash >= 0 and len(row) > i_hash and str(row[i_hash]).strip():
            return "hash:" + str(row[i_hash]).strip()
        return "row:" + "|".join(str(c) for c in row[:3])

    def _eh_ok(row):
        return len(row) > i_status and str(row[i_status]).strip().upper() == "OK"

    def _complet(r):
        _cr = ["NOME", "DATA_OBITO", "NASCIMENTO"]
        _n = 0
        for _c in _cr:
            _j = _idx(_c, -1)
            if _j >= 0 and len(r) > _j and str(r[_j]).strip():
                _n += 1
        return _n

    def _tem_qimg(r):
        _j = _idx("QUALIDADE_IMAGEM", -1)
        return 1 if (_j >= 0 and len(r) > _j and str(r[_j]).strip()) else 0

    def _tem_hash(r):
        _j = _idx("HASH_ARQUIVO", -1)
        return 1 if (_j >= 0 and len(r) > _j and str(r[_j]).strip()) else 0



    def _prio(r):
        _st = str(r[i_status]).strip().upper() if len(r) > i_status else ""
        if _st == "OK":
            return 4
        if _st == "VERSO":
            return 3
        if _st == "REVISAR":
            return 2
        if _st == "REJEITADO":
            return 1
        return 0

    melhores = {}
    for row in data:
        if not row or not any(str(c).strip() for c in row):
            continue
        k = _key(row)
        atual = melhores.get(k)
        if atual is None or (_complet(row), _prio(row), _tem_qimg(row), _tem_hash(row), _score(row)) > (_complet(atual), _prio(atual), _tem_qimg(atual), _tem_hash(atual), _score(atual)):
            melhores[k] = row
    limpos = list(melhores.values())
    if dry_run:
        _dups = len(data) - len(limpos)
        _exemplos = []
        for _r in limpos[:5]:
            try:
                _exemplos.append(str(_r[i_name]))
            except Exception:
                _exemplos.append("")
        return {"success": True, "dry_run": True, "aba_origem": "Auditoria_Unica",
                "destino": destino, "linhas_lidas": len(data),
                "linhas_unicas": len(limpos), "duplicatas": _dups,
                "candidatas": _dups, "exemplos": _exemplos}
    # --- Preserva colunas extras do destino (ex.: CAPITULO_CID/GRUPO) por chave ---
    try:
        _dst = sheets.spreadsheets().values().get(
            spreadsheetId=sheet_id, range=destino + "!A1:AB"
        ).execute()
        _dst_rows = _dst.get("values", [])
    except Exception:
        _dst_rows = []
    _extra = []
    if _dst_rows:
        _hdr_dst = _dst_rows[0]
        if len(_hdr_dst) > len(header):
            _extra = _hdr_dst[len(header):]
    _map_extra = {}
    if _extra:
        for _r in _dst_rows[1:]:
            if not _r or not any(str(c).strip() for c in _r):
                continue
            try:
                _k = _key(_r)
            except Exception:
                _k = None
            if _k:
                _map_extra.setdefault(_k, {})
                for _j, _c in enumerate(_extra):
                    _map_extra[_k][_c] = _r[len(header) + _j] if len(_r) > len(header) + _j else ""
    if _extra:
        _novas = []
        for _r in limpos:
            _k2 = _key(_r)
            _vals = []
            for _c in _extra:
                _vals.append((_map_extra.get(_k2) or {}).get(_c, ""))
            _novas.append(_r + _vals)
        limpos = _novas
        header = header + _extra

    try:
        sheets.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={"requests": [{"addSheet": {"properties": {"title": destino}}}]},
        ).execute()
    except Exception:
        pass

    sheets.spreadsheets().values().clear(
        spreadsheetId=sheet_id, range=destino,
    ).execute()
    sheets.spreadsheets().values().update(
        spreadsheetId=sheet_id, range=destino + "!A1",
        valueInputOption="USER_ENTERED",
        body={"values": [header] + limpos},
    ).execute()
    return {"success": True, "originais": len(data), "unicos": len(limpos),
            "removidos": len(data) - len(limpos), "aba": destino}

from fastapi.responses import HTMLResponse

_HTML_APP = r'''<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>OCR DO â€” Processamento</title>
<style>
  :root{--azul:#0e7490;--azul2:#164e63;--teal:#14b8a6;--ok:#16a34a;--ambar:#d97706;--cinza:#64748b;--borda:#e2e8f0;--fundo:#f1f5f9}
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:Segoe UI,system-ui,sans-serif;background:var(--fundo);color:#0f172a;padding:24px;line-height:1.5}
  .wrap{max-width:960px;margin:0 auto}
  h1{font-size:1.4rem;color:var(--azul2)}
  .sub{color:var(--cinza);font-size:.85rem;margin-bottom:18px}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px;margin-bottom:18px}
  .card{background:#fff;border:1px solid var(--borda);border-radius:12px;padding:16px;box-shadow:0 1px 3px rgba(0,0,0,.05)}
  .card h2{font-size:.95rem;color:var(--azul2);margin-bottom:10px;display:flex;align-items:center;gap:8px}
  label{display:block;font-size:.8rem;color:var(--cinza);margin:8px 0 4px}
  input,select{width:100%;padding:8px 10px;border:1px solid var(--borda);border-radius:8px;font-size:.9rem}
  input[type=checkbox]{width:auto;margin-right:6px}
  .row{display:flex;align-items:center;gap:8px}
  button{margin-top:12px;width:100%;padding:10px;border:none;border-radius:8px;font-size:.9rem;font-weight:600;cursor:pointer;background:var(--azul);color:#fff}
  button:disabled{opacity:.55;cursor:not-allowed}
  button.ambar{background:var(--ambar)}
  button.verde{background:var(--ok)}
  button.cinza{background:var(--cinza)}
  pre{background:#0f172a;color:#a5f3fc;border-radius:8px;padding:12px;font-size:.75rem;overflow:auto;max-height:280px;margin-top:10px;white-space:pre-wrap;word-break:break-all}
  .status{font-size:.8rem;color:var(--ambar);margin-top:8px;min-height:1.2em}
  .status.ok{color:var(--ok)}
  .links a{display:block;padding:8px;border:1px solid var(--borda);border-radius:8px;text-decoration:none;color:var(--azul2);font-size:.85rem;margin-bottom:6px}
  .links a:hover{background:#f0fdfa}
  footer{margin-top:20px;font-size:.75rem;color:var(--cinza)}
</style>
</head>
<body>
<div class="wrap">
  <h1>OCR de DeclaraÃ§Ãµes de Ã“bito</h1>
  <div class="sub">Processamento em lote Â· SÃ£o Caetano do Sul/SP Â· 22/09/2026</div>

  <div class="grid">
    <div class="card">
      <h2>&#128272; SessÃ£o</h2>
      <label>Chave da API (Bearer)</label>
      <div class="row">
        <input type="password" id="key" placeholder="Digite a chave..." autocomplete="off">
        <button style="width:auto;margin-top:0" onclick="salvaChave()">Salvar</button>
      </div>
      <div id="keyStatus" class="status"></div>
    </div>

    <div class="card">
      <h2>&#9889; Processamento em lote</h2>
      <label>Quantidade de arquivos (limite)</label>
      <input type="number" id="limit" value="10" min="1">
      <label class="row"><input type="checkbox" id="force"> ForÃ§ar reprocessamento (ignora jÃ¡ processados)</label>
      <button id="btnBatch" onclick="processaBatch()">Iniciar processamento</button>
      <div id="batchStatus" class="status"></div>
      <pre id="batchRes" style="display:none"></pre>
    </div>

    <div class="card">
      <h2>&#128196; Arquivos especÃ­ficos</h2>
      <label>Nomes separados por vÃ­rgula</label>
      <input type="text" id="files" placeholder="ex.: img53 (1).jpg,img116.jpg">
      <button class="ambar" onclick="reprocessaArquivos()">Reprocessar arquivos</button>
      <div id="filesStatus" class="status"></div>
      <pre id="filesRes" style="display:none"></pre>
    </div>

    <div class="card">
      <h2>&#128269; Dedupe</h2>
      <p style="font-size:.8rem;color:var(--cinza)">Consolida duplicatas da aba Auditoria e grava a Auditoria_LIMPA.</p>
      <button class="verde" onclick="dedupe()">Gerar Auditoria_LIMPA</button>
      <div id="dedupeStatus" class="status"></div>
      <pre id="dedupeRes" style="display:none"></pre>
    </div>

    <div class="card links">
      <h2>&#128279; Links rÃ¡pidos</h2>
      <a href="https://skip-artifacts-snapshots.application.production.adapta.tools/user_346erRS8bnjxCWFUtT0nbfMBoHk/pzit7njtpryt3ukvjewd3pg3ca/revisions/d4b19ccc-c507-4d48-bf50-a751ffb66a5a/index.html" target="_blank" rel="noopener">Abrir dashboard de resultados</a>
      <a href="https://docs.google.com/spreadsheets/d/1ETms0jR61Idqxbfr0nBdTXJGOHeGWFBomQGIZHPUJTM" target="_blank" rel="noopener">Abrir planilha Auditoria_LIMPA</a>
    </div>
  </div>

  <footer>Chave armazenada apenas no seu navegador (sessionStorage). Imagens entram pela pasta do Google Drive. Qualidade da imagem (QUALIDADE_IMAGEM) disponÃ­vel para arquivos novos.</footer>
</div>

<script>
  var KEY = "";
  window.addEventListener("load", function(){ KEY = sessionStorage.getItem("ocr_key") || ""; if(KEY){ document.getElementById("key").value = KEY; document.getElementById("keyStatus").textContent = "Chave ja salva neste navegador."; document.getElementById("keyStatus").classList.add("ok");} });
  function salvaChave(){ KEY = document.getElementById("key").value.trim(); if(!KEY){ document.getElementById("keyStatus").textContent = "Informe a chave."; return;} sessionStorage.setItem("ocr_key", KEY); document.getElementById("keyStatus").textContent = "Chave salva nesta sessao."; document.getElementById("keyStatus").classList.add("ok"); }
  function confereChave(){ if(!KEY){ KEY = document.getElementById("key").value.trim(); if(!KEY){ alert("Informe e salve a chave primeiro."); return false;} sessionStorage.setItem("ocr_key", KEY);} return true; }
  function mostra(el, data){ el.style.display = "block"; el.textContent = typeof data === "string" ? data : JSON.stringify(data, null, 2); }
  async function posta(url, body){ var r = await fetch(url, { method:"POST", headers:{ "Authorization":"Bearer "+KEY, "Content-Type":"application/json" }, body: body ? JSON.stringify(body) : "{}" }); var t = await r.text(); try { return JSON.parse(t); } catch(e){ return t; } }
  async function poll(parado, statusEl){
    var ini = Date.now();
    return new Promise(function(res){
      var iv = setInterval(async function(){
        statusEl.textContent = "Consultando status...";
        try {
          var r = await fetch("/batch/status");
          var d = await r.json();
          if (d && typeof d === "object") {
            var proc = d.processed || d.total_processados || d.processados || "";
            var tot = d.total || d.total_arquivos || "";
            var fase = d.status || d.etapa || d.message || "";
            statusEl.textContent = "Processando " + proc + (tot ? " de " + tot : "") + (fase ? " â€” " + fase : "") + "...";
          }
        } catch(e) {}
        if (parado() || Date.now() - ini > 600000) { clearInterval(iv); res(); }
      }, 2000);
    });
  }
  async function processaBatch(){
    if(!confereChave()) return;
    var btn = document.getElementById("btnBatch"); btn.disabled = true;
    var lim = parseInt(document.getElementById("limit").value) || 10;
    var force = document.getElementById("force").checked;
    var st = document.getElementById("batchStatus"); var pre = document.getElementById("batchRes");
    st.textContent = "Iniciando lote de " + lim + " arquivo(s)..."; st.classList.remove("ok"); pre.style.display = "none";
    var done = false;
    var p = posta("/batch/process", { limit: lim, force_reprocess: force }).then(function(d){ done = true; return d; });
    await poll(function(){ return done; }, st);
    var d = await p;
    st.textContent = "Lote concluido."; st.classList.add("ok"); btn.disabled = false; mostra(pre, d);
  }
  async function reprocessaArquivos(){
    if(!confereChave()) return;
    var fl = document.getElementById("files").value.trim(); if(!fl){ alert("Informe ao menos um nome."); return; }
    var st = document.getElementById("filesStatus"); var pre = document.getElementById("filesRes");
    st.textContent = "Reprocessando arquivos..."; pre.style.display = "none";
    var d = await posta("/batch/reprocess?files=" + encodeURIComponent(fl), {});
    st.textContent = "Concluido."; st.classList.add("ok"); mostra(pre, d);
  }
  async function dedupe(){
    if(!confereChave()) return;
    var st = document.getElementById("dedupeStatus"); var pre = document.getElementById("dedupeRes");
    st.textContent = "Rodando dedupe..."; pre.style.display = "none";
    var d = await posta("/admin/dedupe", {});
    st.textContent = "Dedupe concluido."; st.classList.add("ok"); mostra(pre, d);
  }
</script>
</body>
</html>'''

app = FastAPI(title="Obito OCR Service", version="3.1")

class BatchRequest(BaseModel):
    limit: int = 3
    reprocess: bool = False
    force_reprocess: bool = False
    folder: str = None

@app.get("/")
def root():
    return {"status": "running", "service": "Obito OCR Service", "version": "3.1"}

@app.get("/batch/status")
def batch_status():
    _BATCH_INFO["stop_pending"] = STOP_REQUESTED
    return _BATCH_INFO

@app.post("/batch/stop")
def batch_stop(authorization: str = Header(default="")):
    if not _p56_autorizado(authorization):
        raise _EX56(status_code=403, detail="Token invalido.")
    global STOP_REQUESTED
    STOP_REQUESTED = True
    _BATCH_INFO["stop_pending"] = True
    return {"ok": True, "message": "Parada solicitada. O batch sera encerrado apos a imagem atual."}

# ── PATCH 56 — autenticacao e teto de lote no /batch/process ─────────
import os as _os56
from fastapi import Header as _H56
from fastapi import HTTPException as _EX56


import hashlib as _h58


def _p56_tokens():
    """Todas as variaveis de token presentes, na ordem de preferencia."""
    out = []
    for _n in ("OCR_TOKEN", "ENDPOINT_AUTH_TOKEN", "ENDPOINT_TOKEN"):
        _v = (_os56.getenv(_n) or "").strip().strip('"').strip("'")
        if _v:
            out.append((_n, _v))
    return out


def _p56_token():
    _t = _p56_tokens()
    return _t[0][1] if _t else ""


def _p56_teto():
    try:
        return max(1, int(_os56.getenv("MAX_LIMITE_BATCH", "3")))
    except Exception:
        return 3


def _p56_autorizado(authorization):
    """Aceita o token se conferir com QUALQUER variavel presente."""
    candidatos = _p56_tokens()
    if not candidatos:
        return True   # nenhuma variavel definida: guard inativo
    recebido = (authorization or "").replace("Bearer", "").strip().strip('"').strip("'")
    if recebido:
        for _nome, _valor in candidatos:
            if recebido == _valor:
                return True
    _det = ", ".join(
        "%s(len=%d, sha=%s)" % (_n, len(_v), _h58.sha256(_v.encode()).hexdigest()[:8])
        for _n, _v in candidatos
    )
    logger.warning("[PATCH58] 403. recebido_len=%d | variaveis: %s" % (len(recebido), _det))
    return False

@app.post("/batch/process")
def batch_process(request: BatchRequest, authorization: str = _H56(default="")):
    if not _p56_autorizado(authorization):
        raise _EX56(status_code=403, detail="Token invalido.")
    reprocess = request.reprocess or request.force_reprocess
    limite = min(int(request.limit or 1), _p56_teto())
    if limite < int(request.limit or 0):
        logger.warning(f"[PATCH56] limit reduzido de {request.limit} para {limite}")
    return _run_batch(limit=limite, reprocess=reprocess, folder=request.folder)

@app.post("/batch/reprocess")
def batch_reprocess(limit: int = LOTE_OCR_PADRAO, min_score: float = None, files: str = None, authorization: str = Header(default="")):
    if not _p56_autorizado(authorization):
        raise _EX56(status_code=403, detail="Token invalido.")
    return _run_batch(limit=limit, reprocess=True, min_score=min_score, files=files)



@app.post("/admin/tag_pasta")
def admin_tag_pasta(folder: str = "AGOSTO", desde: str = "2026-09-19", dry_run: bool = True, excluir: str = "", authorization: str = Header(default="")):
    if not _p56_autorizado(authorization):
        raise _EX56(status_code=403, detail="Token invalido.")
    """Etiqueta retroativamente PASTA_ORIGEM nas linhas do lote mensal (coluna Y vazia)."""
    from datetime import datetime
    base = datetime(1899, 12, 30)
    try:
        serial_min = (datetime.strptime(desde, "%Y-%m-%d") - base).days
    except Exception:
        return {"success": False, "error": "desde deve estar em YYYY-MM-DD"}
    excls = {x.strip() for x in excluir.split(",") if x.strip()}
    try:
        sheets = _get_sheets_service()
        res = sheets.spreadsheets().values().get(spreadsheetId=SHEET_ID, range="Auditoria_Unica!A2:Y").execute()
        rows = res.get("values", [])
    except Exception as e:
        return {"success": False, "error": str(e)}
    alvos = []
    for i, r in enumerate(rows, start=2):
        if len(r) >= 25 and str(r[24]).strip():
            continue
        try:
            ts = float(r[0])
        except Exception:
            continue
        if ts < serial_min:
            continue
        nome = str(r[1]).strip()
        if not nome or nome in excls:
            continue
        alvos.append((i, nome))
    if dry_run:
        return {"success": True, "dry_run": True, "candidatas": len(alvos),
                "exemplos": [f"row {i}: {n}" for i, n in alvos[:30]]}
    updates = [{"range": f"Auditoria_Unica!Y{i}", "values": [[folder]]} for i, _ in alvos]
    for k in range(0, len(updates), 100):
        body = {"valueInputOption": "USER_ENTERED", "data": updates[k:k + 100]}
        sheets.spreadsheets().values().batchUpdate(spreadsheetId=SHEET_ID, body=body).execute()
    return {"success": True, "etiquetadas": len(alvos)}

@app.post("/admin/dedupe")
def admin_dedupe(aba: str = "Auditoria_LIMPA", dry_run: bool = True, authorization: str = Header(default="")):
    if not _p56_autorizado(authorization):
        raise _EX56(status_code=403, detail="Token invalido.")
    """Remove duplicatas da aba Auditoria_Unica e grava na aba indicada (simulacao por padrao)."""
    try:
        return _dedupe_auditoria(destino=aba, dry_run=dry_run)
    except Exception as e:
        logger.error(f"Erro no dedupe: {e}", exc_info=True)
        return {"success": False, "error": str(e)}
# deploy touch 28/08/2026 09:59:39

@app.get("/app")
def app_page():
    return HTMLResponse(_HTML_APP)

# â”€â”€ Patch 25: Dashboard dinamico â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
import time as _time

_API_KEY = os.getenv("OCR_API_KEY", "scs2026")
_DRIVE_LINKS_CACHE = {"ts": 0.0, "map": {}}

def _check_auth(authorization: str = "") -> bool:
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    return bool(token) and token == _API_KEY

def _get_drive_link_map() -> dict:
    now = _time.time()
    if now - _DRIVE_LINKS_CACHE["ts"] < 300 and _DRIVE_LINKS_CACHE["map"]:
        return _DRIVE_LINKS_CACHE["map"]
    mapa = {}
    try:
        drive = _get_drive_service()
        for f in _list_all_files_recursive(DRIVE_FOLDER_ID, drive):
            mapa[f["name"]] = "https://drive.google.com/file/d/" + f["id"] + "/view"
        _DRIVE_LINKS_CACHE.update({"ts": now, "map": mapa})
    except Exception as e:
        logger.warning("Falha ao resolver links do Drive: %s", e)
    return mapa

_CAMPOS_CRITICOS = ["NOME", "NOME_MAE", "NASCIMENTO", "DATA_OBITO", "CIDADE_OBITO", "UF_OBITO", "CAUSA_MORTE"]

def _motivo_revisao(row, header):
    ausentes = []
    for c in _CAMPOS_CRITICOS:
        try:
            i = header.index(c)
        except ValueError:
            continue
        val = str(row[i]).strip() if len(row) > i else ""
        if not val:
            ausentes.append(c)
    if ausentes:
        return "Campo critico ausente: " + ", ".join(ausentes)
    return "Revisao manual"

# [LIMPEZA] endpoint /api/auditoria antigo removido - vigora o CENTRAL VIVA (Auditoria_Unica)
    header = rows[0]

    def v(row, col):
        try:
            i = header.index(col)
        except ValueError:
            return ""
        return str(row[i]).strip() if len(row) > i else ""

    links = _get_drive_link_map()
    contagem = {"OK": 0, "REVISAR": 0, "VERSO": 0, "REJEITADO": 0}
    registros = []
    for row in rows[1:]:
        if not row or not any(str(c).strip() for c in row):
            continue
        nome = v(row, "NOME_ARQUIVO")
        status = (v(row, "STATUS") or "SEM_STATUS").upper()
        contagem[status] = contagem.get(status, 0) + 1
        reg = {
            "arquivo": nome,
            "status": status,
            "nome": v(row, "NOME"),
            "data_obito": v(row, "DATA_OBITO"),
            "nascimento": v(row, "NASCIMENTO"),
            "medico": v(row, "MEDICO_ATESTANTE"),
            "crm": v(row, "CRM_MEDICO"),
            "do": v(row, "DO_NUMERO"),
            "causa": v(row, "CAUSA_MORTE"),
            "qimg": v(row, "QUALIDADE_IMAGEM"),
            "link": links.get(nome, ""),
        }
        if status == "REVISAR":
            reg["motivo"] = _motivo_revisao(row, header)
        registros.append(reg)

    return {
        "success": True,
        "atualizado_em": _time.strftime("%d/%m/%Y %H:%M:%S"),
        "total": len(registros),
        "contagem": contagem,
        "registros": registros,
    }

_DASH_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Dashboard Auditoria DO - OCR (dinamico)</title>
<style>
  :root{--azul:#0e7490;--azul2:#164e63;--ok:#16a34a;--ambar:#d97706;--cinza:#64748b;--borda:#e2e8f0;--fundo:#f1f5f9}
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:Segoe UI,system-ui,sans-serif;background:var(--fundo);color:#0f172a;padding:24px;line-height:1.5}
  .wrap{max-width:1100px;margin:0 auto}
  h1{font-size:1.4rem;color:var(--azul2)}
  .sub{color:var(--cinza);font-size:.85rem;margin-bottom:18px}
  .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px;margin-bottom:18px}
  .kpi{background:#fff;border:1px solid var(--borda);border-radius:12px;padding:18px;box-shadow:0 1px 3px rgba(0,0,0,.05)}
  .kpi .num{font-size:1.9rem;font-weight:700}
  .kpi .lbl{font-size:.8rem;color:var(--cinza);margin-top:4px}
  .kpi.ok .num{color:var(--ok)} .kpi.rev .num{color:var(--ambar)} .kpi.ver .num{color:var(--cinza)}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:18px}
  .card{background:#fff;border:1px solid var(--borda);border-radius:12px;padding:16px}
  .card h2{font-size:.95rem;color:var(--azul2);margin-bottom:10px}
  .bar-row{display:flex;align-items:center;gap:10px;margin:8px 0}.bar-label{width:90px;font-size:.8rem;font-weight:600;color:var(--azul2)}.bar-track{flex:1;height:20px;background:#e2e8f0;border-radius:6px;overflow:hidden}.bar-fill{height:100%;border-radius:6px;min-width:2px}.bar-val{width:110px;font-size:.8rem;color:var(--cinza);text-align:right}
  .motivo{display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px dashed var(--borda);font-size:.83rem}
  .motivo b{color:var(--ambar)}
  table{width:100%;border-collapse:collapse;font-size:.82rem}
  th,td{padding:8px 10px;border:1px solid var(--borda);text-align:left;vertical-align:top}
  th{background:#f8fafc;color:var(--azul2)}
  tr:nth-child(even){background:#f8fafc}
  a.ver{display:inline-block;padding:4px 10px;border-radius:6px;background:var(--azul);color:#fff;text-decoration:none;font-size:.75rem;font-weight:600}
  a.ver:hover{background:var(--azul2)}
  .chip{display:inline-block;margin:4px;padding:6px 12px;border:1px solid var(--borda);border-radius:999px;background:#fff;font-size:.78rem;cursor:pointer;text-decoration:none;color:var(--azul2)}
  .chip:hover{background:#f0fdfa}
  .status{font-size:.8rem;color:var(--ambar);margin-top:8px;min-height:1.2em}
  .status.ok{color:var(--ok)}
  input[type=password]{padding:8px 10px;border:1px solid var(--borda);border-radius:8px;font-size:.9rem;width:260px}
  button{padding:8px 16px;border:none;border-radius:8px;font-size:.85rem;font-weight:600;cursor:pointer;background:var(--azul);color:#fff;margin-left:6px}
  footer{margin-top:18px;font-size:.75rem;color:var(--cinza)}
  @media(max-width:760px){.grid{grid-template-columns:1fr}}
</style>
</head>
<body>
<div class="wrap">
  <h1>Dashboard Auditoria de Declaracoes de Obito</h1>
  <div class="sub">Consolidado em tempo real da aba Auditoria_LIMPA - Sao Caetano do Sul/SP</div>
  <div style="margin-bottom:14px">
    <input type="password" id="key" placeholder="Chave da API..." autocomplete="off">
    <button onclick="entrar()">Carregar</button>
    <button onclick="atualizar()">Atualizar</button>
    <span id="upd" class="status" style="display:inline;margin-left:10px"></span>
  </div>

  <div class="kpis" id="kpis"></div>

  <div class="grid">
    <div class="card"><h2>Distribuicao por status</h2><div id="barras"></div></div>
    <div class="card"><h2>Motivos de revisao (mais frequentes)</h2><div id="motivos"></div></div>
  </div>

  <div class="card" style="margin-bottom:18px">
    <h2>Fila de revisao manual</h2>
    <input type="text" id="filtro" placeholder="Filtrar por arquivo/nome..." style="padding:8px;border:1px solid var(--borda);border-radius:8px;width:100%;margin-bottom:10px;font-size:.85rem" oninput="renderTabela()">
    <div style="overflow-x:auto"><table id="tab" style="min-width:780px"></table></div>
  </div>

  <div class="card">
    <h2>Versos identificados (fora da fila)</h2>
    <div id="versos"></div>
  </div>

  <footer id="rodape"></footer>
</div>

<script>
var CHAVE = "";
var DADOS = null;

window.addEventListener("load", function(){
  CHAVE = sessionStorage.getItem("ocr_key") || "";
  if (CHAVE) { document.getElementById("key").value = CHAVE; atualizar(); }
});

function entrar(){
  CHAVE = document.getElementById("key").value.trim();
  if (!CHAVE) { upd("Informe a chave."); return; }
  sessionStorage.setItem("ocr_key", CHAVE);
  atualizar();
}

function upd(msg, ok){ var el = document.getElementById("upd"); el.textContent = msg; el.className = "status" + (ok ? " ok" : ""); }

async function atualizar(){
  upd("Carregando dados...");
  try {
    var r = await fetch("/api/auditoria", { headers: { "Authorization": "Bearer " + CHAVE } });
    var d = await r.json();
  } catch(e) { upd("Falha de rede ao consultar a API."); return; }
  if (!d || d.success === false) { upd((d && d.message) || "Nao autorizado. Confira a chave."); return; }
  DADOS = d;
  renderKpis(d); renderBarras(d); renderMotivos(d); renderTabela(); renderVersos(d);
  upd("Atualizado em " + d.atualizado_em + " - " + d.total + " registros", true);
  document.getElementById("rodape").textContent = "Fonte: Auditoria_LIMPA via API do proprio servico. Clique em qualquer imagem para abrir no Google Drive. Chave armazenada apenas no seu navegador.";
}

function renderKpis(d){
  var c = d.contagem;
  var el = document.getElementById("kpis");
  el.innerHTML = [
    kpi("total", d.total, "Registros unicos"),
    kpi("ok", c.OK || 0, "OK (frentes processadas)"),
    kpi("rev", c.REVISAR || 0, "REVISAR (fila manual)"),
    kpi("ver", c.VERSO || 0, "VERSO (fora da fila)")
  ].join("");
}
function kpi(tipo, num, lbl){
  var cls = tipo === "ok" ? "ok" : (tipo === "rev" ? "rev" : (tipo === "ver" ? "ver" : ""));
  return '<div class="kpi ' + cls + '"><div class="num">' + num + '</div><div class="lbl">' + lbl + '</div></div>';
}

function renderBarras(d){
  var c = d.contagem; var total = d.total || 1;
  var el = document.getElementById("barras"); el.innerHTML = "";
  var itens = [["OK", c.OK || 0, "#16a34a"], ["REVISAR", c.REVISAR || 0, "#d97706"], ["VERSO", c.VERSO || 0, "#64748b"], ["REJEITADO", c.REJEITADO || 0, "#dc2626"]];
  itens.forEach(function(x){
    var pct = Math.round(x[1] / total * 100);
    var row = document.createElement("div");
    row.className = "bar-row";
    var lbl = document.createElement("span");
    lbl.className = "bar-label"; lbl.textContent = x[0];
    var track = document.createElement("div");
    track.className = "bar-track";
    var fill = document.createElement("div");
    fill.className = "bar-fill";
    fill.style.width = (pct || 0) + "%";
    fill.style.background = x[2];
    track.appendChild(fill);
    var val = document.createElement("span");
    val.className = "bar-val"; val.textContent = x[1] + " (" + pct + "%)";
    row.appendChild(lbl); row.appendChild(track); row.appendChild(val);
    el.appendChild(row);
  });
}

function renderMotivos(d){
  var map = {};
  (d.registros || []).forEach(function(r){ if (r.status === "REVISAR" && r.motivo) map[r.motivo] = (map[r.motivo] || 0) + 1; });
  var arr = Object.keys(map).map(function(k){ return { m: k, n: map[k] }; }).sort(function(a,b){ return b.n - a.n; });
  var el = document.getElementById("motivos");
  if (!arr.length) { el.innerHTML = '<div style="color:var(--cinza);font-size:.83rem">Nenhum registro em revisao.</div>'; return; }
  el.innerHTML = arr.map(function(x){ return '<div class="motivo"><span>' + x.m + '</span><b>' + x.n + '</b></div>'; }).join("");
}

function renderTabela(){
  var f = (document.getElementById("filtro").value || "").toLowerCase();
  var rows = (DADOS ? DADOS.registros : []).filter(function(r){ return r.status === "REVISAR"; })
    .filter(function(r){ return !f || (r.arquivo + " " + r.nome + " " + (r.motivo || "")).toLowerCase().indexOf(f) >= 0; });
  var t = document.getElementById("tab");
  var th = "<thead><tr><th>Arquivo</th><th>Motivo</th><th>Nome</th><th>Data obito</th><th>Medico / CRM</th><th>DO</th><th>Imagem</th></tr></thead>";
  var body = rows.map(function(r){
    var link = r.link ? '<a class="ver" href="' + r.link + '" target="_blank" rel="noopener">Ver imagem</a>' : '<span style="color:var(--cinza)">sem arquivo</span>';
    return "<tr><td><b>" + r.arquivo + "</b></td><td>" + (r.motivo || "â€”") + "</td><td>" + (r.nome || "") + "</td><td>" + (r.data_obito || "") + "</td><td>" + (r.medico || "") + (r.crm ? " / " + r.crm : "") + "</td><td>" + (r.do || "") + "</td><td>" + link + "</td></tr>";
  }).join("");
  t.innerHTML = th + "<tbody>" + (body || '<tr><td colspan="7" style="color:var(--cinza)">Nenhum registro em revisao.</td></tr>') + "</tbody>";
}

function renderVersos(d){
  var rows = (d.registros || []).filter(function(r){ return r.status === "VERSO"; });
  var el = document.getElementById("versos");
  if (!rows.length) { el.innerHTML = '<span style="color:var(--cinza);font-size:.83rem">Nenhum verso identificado.</span>'; return; }
  el.innerHTML = rows.map(function(r){
    var inner = r.arquivo;
    return r.link ? '<a class="chip" href="' + r.link + '" target="_blank" rel="noopener">' + inner + "</a>" : '<span class="chip">' + inner + "</span>";
  }).join("");
}
</script>
</body>
</html>"""

@app.get("/dashboard")
def dashboard_page():
    return HTMLResponse(_DASH_HTML)

# ============================================================
# [CENTRAL VIVA] Endpoint JSON de auditoria (patch automacao)
# ============================================================
import json as _json
import datetime as _dtmod
import re as _re
from datetime import datetime as _dt
from fastapi import Header as _Hdr, HTTPException as _HTTPExc
from fastapi.middleware.cors import CORSMiddleware as _CORS

app.add_middleware(_CORS, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

def _central_le_planilha(nome_aba):
    from google.oauth2 import service_account as _sa
    from googleapiclient.discovery import build as _build
    _info = _json.loads(os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") or os.getenv("DRIVE_SERVICE_ACCOUNT_JSON") or "{}")
    if not _info:
        return []
    _creds = _sa.Credentials.from_service_account_info(
        _info, scopes=["https://www.googleapis.com/auth/spreadsheets"]
    )
    _svc = _build("sheets", "v4", credentials=_creds, cache_discovery=False)
    _resp = _svc.spreadsheets().values().get(
        spreadsheetId=SHEET_ID, range=nome_aba
    ).execute()
    return _resp.get("values", [])

def _central_parse_data(s):
    # 1) Serial do Excel (ex.: 46273) -> yyyy-mm
    if isinstance(s, (int, float)):
        try:
            from datetime import timedelta
            base = _dt(1899, 12, 30) + timedelta(days=float(s))
            return base.strftime("%Y-%m")
        except Exception:
            return None
    t = str(s or "").strip()
    if not t:
        return None
    # 2) dd/mm/yyyy
    m = _re.match(r"^(\d{2})/(\d{2})/(\d{4})$", t)
    if m:
        return "%s-%s" % (m.group(3), m.group(2))
    # 3) yyyy/mm/dd ou yyyy-mm-dd
    m = _re.match(r"^(\d{4})[-/](\d{2})[-/](\d{2})", t)
    if m:
        return "%s-%s" % (m.group(1), m.group(2))
    return None

def _central_score(r):
    try:
        return float((r.get("QUALIDADE_SCORE") or 0) or 0)
    except Exception:
        return 0.0

@app.get("/api/auditoria")
def api_auditoria(authorization: str = _Hdr(default="")):
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    try:
        values = _central_le_planilha("Auditoria_Unica")
    except Exception as e:
        raise _HTTPExc(status_code=500, detail="Erro ao ler planilha: %s" % e)
    if not values:
        return {"atualizado_em": None, "total": 0, "resumo": {}, "cid_automatico": 0,
                "score_medio": 0, "por_mes": [], "registros": []}
    header = values[0]
    registros = []
    for row in values[1:]:
        d = {}
        for idx, col in enumerate(header):
            d[col] = row[idx] if idx < len(row) else ""
        registros.append(d)
    status_counts = {}
    cid_auto = 0
    mes_counts = {}
    for r in registros:
        st = (r.get("STATUS") or "").strip() or "(vazio)"
        status_counts[st] = status_counts.get(st, 0) + 1
        if (r.get("CID_AUTOMATICO") or "").strip() == "SIM":
            cid_auto += 1
        raw_obito = (r.get("DATA_OBITO") or "").strip()
        dt_obito = None
        for _s in ("/", "-"):
            if _s in raw_obito:
                _p = raw_obito.split(_s)
                if len(_p) == 3:
                    try:
                        if len(_p[0]) == 4:
                            dt_obito = _dtmod.date(int(_p[0]), int(_p[1]), int(_p[2]))
                        else:
                            dt_obito = _dtmod.date(int(_p[2]), int(_p[1]), int(_p[0]))
                    except Exception:
                        dt_obito = None
                    break
        if dt_obito is None:
            try:
                _n = float(raw_obito)
                if _n > 1000:
                    dt_obito = (_dtmod.datetime(1899, 12, 30) + _dtmod.timedelta(days=_n)).date()
            except Exception:
                pass
        hoje_br = _dtmod.datetime.now(_dtmod.timezone(_dtmod.timedelta(hours=-3))).date()
        mes = _central_parse_data(r.get("DATA_OBITO"))
        if mes and dt_obito is not None and dt_obito.year == 2026 and dt_obito <= hoje_br:
            mes_counts[mes] = mes_counts.get(mes, 0) + 1
    por_mes = [{"mes": k, "total": v} for k, v in sorted(mes_counts.items())]
    return {
        "atualizado_em": _dt.now(_dtmod.timezone(_dtmod.timedelta(hours=-3))).strftime("%d/%m/%Y %H:%M"),
        "total": len(registros),
        "resumo": status_counts,
        "cid_automatico": cid_auto,
        "score_medio": round(sum(_central_score(r) for r in registros) / len(registros), 1) if registros else 0,
        "por_mes": por_mes,
        "registros": registros,
    }
# ============================================================

# ============================================================
# [SANEAMENTO] Endpoint /api/sanear - revalida REVISAR e deriva NASCIMENTO
# ============================================================
import json as _json
import re as _re

_CAMPOS_CRITICOS = ["NOME", "NOME_MAE", "NASCIMENTO", "DATA_OBITO", "CIDADE_OBITO", "UF_OBITO", "CAUSA_MORTE"]

def _central_campo_preenchido(v):
    if v is None:
        return False
    s = str(v).strip()
    if not s:
        return False
    if s.lower() in ("nao informado", "n/a", "-", "â€”"):
        return False
    return True

def _central_col_letra(idx):
    s = ""
    while idx > 0:
        idx, r = divmod(idx - 1, 26)
        s = chr(65 + r) + s
    return s

def _central_deriva_nascimento(r):
    from datetime import datetime as _d, timedelta as _t
    if _central_campo_preenchido(r.get("NASCIMENTO")):
        return None, False
    if not _central_campo_preenchido(r.get("DATA_OBITO")) or not _central_campo_preenchido(r.get("IDADE_ANOS")):
        return None, False
    try:
        idade = float(r.get("IDADE_ANOS"))
    except Exception:
        return None, False
    dob = None
    try:
        num = float(r.get("DATA_OBITO"))
        if num > 1000:
            dob = _d(1899, 12, 30) + _t(days=num)
    except Exception:
        pass
    if dob is None:
        try:
            m = _re.match(r"^(\d{2})/(\d{2})/(\d{4})$", str(r.get("DATA_OBITO")).strip())
            if m:
                dob = _d(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except Exception:
            dob = None
    if dob is None:
        return None, False
    try:
        nasc = dob - _t(days=int(round(idade * 365.25)))
        return nasc.strftime("%d/%m/%Y"), True
    except Exception:
        return None, False

def _central_escreve_celulas(updates, aba="Auditoria_Unica"):
    from google.oauth2 import service_account as _sa
    from googleapiclient.discovery import build as _build
    _info = _json.loads(os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") or os.getenv("DRIVE_SERVICE_ACCOUNT_JSON") or "{}")
    if not _info:
        return 0
    _creds = _sa.Credentials.from_service_account_info(_info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    _svc = _build("sheets", "v4", credentials=_creds, cache_discovery=False)
    data = [{"range": "%s!%s%d" % (aba, _central_col_letra(col), linha), "values": [[val]]} for linha, col, val in updates]
    resp = _svc.spreadsheets().values().batchUpdate(
        spreadsheetId=SHEET_ID,
        body={"valueInputOption": "USER_ENTERED", "data": data}
    ).execute()
    return resp.get("totalUpdatedCells", 0)

@app.post("/api/sanear")
def api_sanear(authorization: str = _Hdr(default=""), dry_run: bool = False):
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    try:
        values = _central_le_planilha("Auditoria_Unica")
    except Exception as e:
        raise _HTTPExc(status_code=500, detail="Erro ao ler planilha: %s" % e)
    if not values:
        return {"sucesso": True, "mensagem": "Planilha vazia", "dry_run": dry_run, "detalhes": []}
    header = values[0]
    updates = []
    detalhes = []
    revisar_antes = 0
    convertidos_ok = 0
    nasc_deriv = 0
    for i, row in enumerate(values[1:], start=2):
        d = {}
        for idx, col in enumerate(header):
            d[col] = row[idx] if idx < len(row) else ""
        if (d.get("STATUS") or "").strip() != "REVISAR":
            continue
        revisar_antes += 1
        nasc, derivou = _central_deriva_nascimento(d)
        if derivou and nasc:
            nasc_deriv += 1
            d["NASCIMENTO"] = nasc
            updates.append((i, header.index("NASCIMENTO") + 1, nasc))
        faltando = [c for c in _CAMPOS_CRITICOS if not _central_campo_preenchido(d.get(c))]
        novo_status = "REVISAR"
        if not faltando:
            convertidos_ok += 1
            novo_status = "OK"
            updates.append((i, header.index("STATUS") + 1, "OK"))
            updates.append((i, header.index("ERROS") + 1, ""))
            updates.append((i, header.index("QUALIDADE_SCORE") + 1, 100))
        detalhes.append({
            "linha": i,
            "arquivo": d.get("NOME_ARQUIVO"),
            "nome": d.get("NOME"),
            "nascimento_derivado": bool(derivou),
            "status_novo": novo_status,
            "faltando_apos": faltando,
        })
    celulas = 0
    if not dry_run and updates:
        try:
            celulas = _central_escreve_celulas(updates)
        except Exception as e:
            raise _HTTPExc(status_code=500, detail="Erro ao gravar: %s" % e)
    return {
        "sucesso": True,
        "dry_run": dry_run,
        "revisar_antes": revisar_antes,
        "convertidos_ok": convertidos_ok,
        "nascimentos_derivados": nasc_deriv,
        "celulas_gravadas": celulas,
        "detalhes": detalhes,
    }
# ============================================================

# ============================================================
# [NOME-LIXO] Endpoint /api/sanear_nomelixo - recupera dados de campos NOME com lixo de OCR
# ============================================================

def _central_parse_nome_lixo(valor):
    import datetime as _dtm
    s = str(valor or "").strip()
    if not s:
        return None
    m = _re.match(r'^(\d{8}-\d{1})$', s)
    if m:
        return ("DO", m.group(1))
    m = _re.match(r'^(\d{1,2})[^\d]{0,2}(\d{1,2})[^\d]{0,2}(20\d{2}|\d{2})(?:[^\d]{0,2}(\d{1,2}))?(?:[:.](\d{2}))?$', s)
    if m:
        dia_s, mes_s, ano_s, hor_s, min_s = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
        dia, mes = int(dia_s), int(mes_s)
        ano = int(ano_s)
        if ano < 100:
            ano += 2000
        if not (1 <= dia <= 31 and 1 <= mes <= 12 and 1900 <= ano <= 2100):
            return ("LIXO", None)
        try:
            _dtm.datetime(ano, mes, dia)
        except Exception:
            return ("LIXO", None)
        hora = None
        if hor_s and min_s:
            try:
                h, mn = int(hor_s), int(min_s)
                if 0 <= h <= 23 and 0 <= mn <= 59:
                    hora = round((h * 3600 + mn * 60) / 86400.0, 8)
            except Exception:
                hora = None
        if hora is None and hor_s and not min_s:
            try:
                h = int(hor_s)
                if 0 <= h <= 23:
                    hora = round(h / 24.0, 8)
            except Exception:
                hora = None
        return ("DATA", "%02d/%02d/%04d" % (dia, mes, ano), hora)
    if _re.match(r'^[\d\W_]+$', s):
        return ("LIXO", None)
    return None

@app.post("/api/sanear_nomelixo")
def api_sanear_nomelixo(authorization: str = _Hdr(default=""), dry_run: bool = False):
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    try:
        values = _central_le_planilha("Auditoria_Unica")
    except Exception as e:
        raise _HTTPExc(status_code=500, detail="Erro ao ler planilha: %s" % e)
    if not values:
        return {"sucesso": True, "mensagem": "Planilha vazia", "dry_run": dry_run, "detalhes": []}
    header = values[0]
    updates = []
    detalhes = []
    for i, row in enumerate(values[1:], start=2):
        d = {}
        for idx, col in enumerate(header):
            d[col] = row[idx] if idx < len(row) else ""
        if (d.get("STATUS") or "").strip() != "REVISAR":
            continue
        nome = (d.get("NOME") or "").strip()
        if not nome:
            continue
        acao = []
        parsed = _central_parse_nome_lixo(nome)
        if parsed is None:
            continue
        if parsed[0] == "DO":
            if not _central_campo_preenchido(d.get("DO_NUMERO")):
                updates.append((i, header.index("DO_NUMERO") + 1, parsed[1]))
                acao.append("DO_NUMERO movido do NOME")
            updates.append((i, header.index("NOME") + 1, ""))
            acao.append("NOME limpo (era numero de DO)")
            updates.append((i, header.index("ERROS") + 1, "NOME continha numero de DO â€” movido para DO_NUMERO. Conferir imagem para recuperar o nome real."))
        elif parsed[0] == "DATA":
            data, hora = parsed[1], parsed[2]
            if not _central_campo_preenchido(d.get("DATA_OBITO")):
                updates.append((i, header.index("DATA_OBITO") + 1, data))
                acao.append("DATA_OBITO preenchida: " + data)
            if hora is not None and not _central_campo_preenchido(d.get("HORA_OBITO")):
                updates.append((i, header.index("HORA_OBITO") + 1, hora))
                acao.append("HORA_OBITO preenchida")
            updates.append((i, header.index("NOME") + 1, ""))
            acao.append("NOME limpo (era data/hora)")
            updates.append((i, header.index("ERROS") + 1, "NOME continha data/hora de obito â€” movido para DATA_OBITO. Conferir imagem para recuperar o nome real."))
        else:
            updates.append((i, header.index("ERROS") + 1, "NOME contem valor nao-nome (provalvel inversao de leitura). Conferir imagem."))
            acao.append("NOME marcado como nao-nome")
        if acao:
            detalhes.append({
                "linha": i,
                "arquivo": d.get("NOME_ARQUIVO"),
                "nome_original": nome,
                "acao": " | ".join(acao),
            })
    celulas = 0
    if not dry_run and updates:
        try:
            celulas = _central_escreve_celulas(updates)
        except Exception as e:
            raise _HTTPExc(status_code=500, detail="Erro ao gravar: %s" % e)
    return {
        "sucesso": True,
        "dry_run": dry_run,
        "registros_tocados": len(detalhes),
        "celulas_gravadas": celulas,
        "detalhes": detalhes,
    }
# ============================================================

# ============================================================
# [RECUPERAR] Endpoint /api/recuperar - 2a passada OCR com variantes de pre-processamento
# ============================================================

_CAMPOS_RECUPERAVEIS = ["NASCIMENTO", "DATA_OBITO", "HORA_OBITO", "CIDADE_OBITO", "UF_OBITO",
                        "CAUSA_MORTE", "CAUSA_BASICA", "CID_BASICA", "NOME", "NOME_MAE", "DO_NUMERO"]
_PASTA_IMAGENS_ID = "1iwc59VnBEhjuYtW-OoOYg-UKioQ81ZfN"
_PASTA_INBOX_ID   = "1R0ULeLVTvE67kONQLOawmb1zLyRK0X-j"

def _central_valor_util(campo, txt):
    if not txt:
        return False
    if len(txt) > 120:
        return False
    baixo = txt.lower().strip()
    if baixo in ("lugar", "nÃºmero", "numero", "anos completos", "do pai", "nÃ£o informado", "nao informado", "none", "n/a", "-", "â€”"):
        return False
    if baixo.startswith("campo critico"):
        return False
    if baixo.startswith("assinatura"):
        return False
    return True

def _central_nome_de(item):
    if item is None:
        return ""
    if isinstance(item, dict):
        return str(item.get("name") or item.get("title") or "")
    return str(getattr(item, "name", "") or getattr(item, "title", "") or "")

def _central_id_de(item):
    if item is None:
        return None
    if isinstance(item, dict):
        return item.get("id")
    return getattr(item, "id", None)

def _central_acha_arquivo(drive, nome_alvo, folder_id):
    if not nome_alvo:
        return None
    try:
        itens = _list_all_files_recursive(folder_id, drive, root_name=None)
    except Exception:
        return None
    alvo = str(nome_alvo).strip().lower()
    for it in (itens or []):
        if _central_nome_de(it).strip().lower() == alvo:
            return it
    return None

def _central_variantes_imagem(image_bytes):
    import io as _io
    import numpy as _np
    import cv2 as _cv2
    from PIL import Image as _PIL, ImageEnhance as _Enh, ImageOps as _Ops
    variantes = {}
    try:
        img = _PIL.open(_io.BytesIO(image_bytes)).convert("RGB")
    except Exception:
        return {"original": image_bytes}
    variantes["original"] = image_bytes
    try:
        arr = _np.array(img)
        lab = _cv2.cvtColor(arr, _cv2.COLOR_RGB2LAB)
        l, a, b = _cv2.split(lab)
        l2 = _cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(l)
        lab2 = _cv2.merge((l2, a, b))
        arr2 = _cv2.cvtColor(lab2, _cv2.COLOR_LAB2RGB)
        ok, buf = _cv2.imencode(".jpg", _cv2.cvtColor(arr2, _cv2.COLOR_RGB2BGR))
        if ok:
            variantes["clahe"] = buf.tobytes()
    except Exception:
        pass
    try:
        gray = _np.array(img.convert("L"))
        _, th = _cv2.threshold(gray, 0, 255, _cv2.THRESH_BINARY + _cv2.THRESH_OTSU)
        ok, buf = _cv2.imencode(".jpg", th)
        if ok:
            variantes["otsu"] = buf.tobytes()
    except Exception:
        pass
    try:
        en = _Enh.Contrast(_Enh.Brightness(img).enhance(1.08)).enhance(1.35)
        buf = _io.BytesIO()
        en.save(buf, format="JPEG", quality=92)
        variantes["brilho"] = buf.getvalue()
    except Exception:
        pass
    return variantes

def _central_tenta_recuperar(image_bytes):
    campos = {}
    variantes = _central_variantes_imagem(image_bytes)
    for nome_var, bytes_var in variantes.items():
        struct = None
        try:
            struct = _extract_structured_from_image(bytes_var, mime_type="image/jpeg")
        except Exception:
            pass
        if not isinstance(struct, dict):
            try:
                struct = _ocr_image_retry(bytes_var, mime_type="image/jpeg")
            except Exception:
                struct = None
        if not isinstance(struct, dict):
            continue
        for campo in _CAMPOS_RECUPERAVEIS:
            val = struct.get(campo)
            if val is None:
                continue
            txt = str(val).strip()
            if not _central_valor_util(campo, txt):
                continue
            if campo not in campos:
                campos[campo] = txt
    return campos

@app.post("/api/recuperar")
def api_recuperar(authorization: str = _Hdr(default=""), dry_run: bool = False,
                  limite: int = 50, arquivo: str = ""):
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    limite = min(max(int(limite), 1), 100)
    if arquivo:
        limite = 1
    try:
        values = _central_le_planilha("Auditoria_Unica")
    except Exception as e:
        raise _HTTPExc(status_code=500, detail="Erro ao ler planilha: %s" % e)
    if not values:
        return {"sucesso": True, "mensagem": "Planilha vazia", "dry_run": dry_run, "detalhes": []}
    header = values[0]
    drive = None
    updates = []
    detalhes = []
    processados = 0
    for i, row in enumerate(values[1:], start=2):
        if processados >= limite:
            break
        d = {}
        for idx, col in enumerate(header):
            d[col] = row[idx] if idx < len(row) else ""
        if (d.get("STATUS") or "").strip() != "REVISAR":
            continue
        if arquivo and (d.get("NOME_ARQUIVO") or "").strip() != arquivo:
            continue
        faltando = [c for c in ["NOME","NOME_MAE","NASCIMENTO","DATA_OBITO","CIDADE_OBITO","UF_OBITO","CAUSA_MORTE"] if not _central_campo_preenchido(d.get(c))]
        if not faltando:
            continue
        processados += 1
        try:
            if drive is None:
                drive = _get_drive_service()
            item = _central_acha_arquivo(drive, d.get("NOME_ARQUIVO"), _PASTA_IMAGENS_ID)
            if item is None:
                item = _central_acha_arquivo(drive, d.get("NOME_ARQUIVO"), _PASTA_INBOX_ID)
            if item is None:
                detalhes.append({"linha": i, "arquivo": d.get("NOME_ARQUIVO"), "status": "arquivo_nao_encontrado"})
                continue
            fbytes = _download_image_bytes(_central_id_de(item))
            campos = _central_tenta_recuperar(fbytes)
            acoes = []
            for campo in _CAMPOS_RECUPERAVEIS:
                if campo not in campos:
                    continue
                if _central_campo_preenchido(d.get(campo)):
                    continue
                if campo not in header:
                    continue
                updates.append((i, header.index(campo) + 1, campos[campo]))
                d[campo] = campos[campo]
                acoes.append("%s=%s" % (campo, campos[campo][:40]))
            if acoes:
                detalhes.append({"linha": i, "arquivo": d.get("NOME_ARQUIVO"), "status": "recuperado",
                                 "campos": acoes, "score_antes": d.get("QUALIDADE_SCORE")})
            else:
                detalhes.append({"linha": i, "arquivo": d.get("NOME_ARQUIVO"), "status": "sem_melhora"})
        except Exception as e:
            detalhes.append({"linha": i, "arquivo": d.get("NOME_ARQUIVO"), "status": "erro",
                             "mensagem": str(e)[:120]})
    celulas = 0
    if not dry_run and updates:
        try:
            celulas = _central_escreve_celulas(updates)
        except Exception as e:
            raise _HTTPExc(status_code=500, detail="Erro ao gravar: %s" % e)
    return {"sucesso": True, "dry_run": dry_run, "processados": processados,
            "recuperados": sum(1 for x in detalhes if x.get("status") == "recuperado"),
            "celulas_gravadas": celulas, "detalhes": detalhes}
# ============================================================

# ============================================================
# [DIAGNOSTICO] Endpoint /api/diagnostico_ocr - mostra o texto cru do OCR por REVISAR
# ============================================================
@app.post("/api/diagnostico_ocr")
def api_diagnostico_ocr(authorization: str = _Hdr(default=""), limite: int = 5, arquivo: str = ""):
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    limite = min(max(int(limite), 1), 20)
    if arquivo:
        limite = 1
    try:
        values = _central_le_planilha("Auditoria_Unica")
    except Exception as e:
        raise _HTTPExc(status_code=500, detail="Erro ao ler planilha: %s" % e)
    if not values:
        return {"sucesso": True, "mensagem": "Planilha vazia", "detalhes": []}
    header = values[0]
    drive = None
    detalhes = []
    processados = 0
    for i, row in enumerate(values[1:], start=2):
        if processados >= limite:
            break
        d = {}
        for idx, col in enumerate(header):
            d[col] = row[idx] if idx < len(row) else ""
        if (d.get("STATUS") or "").strip() != "REVISAR":
            continue
        if arquivo and (d.get("NOME_ARQUIVO") or "").strip() != arquivo:
            continue
        faltando = [c for c in ["NOME","NOME_MAE","NASCIMENTO","DATA_OBITO","CIDADE_OBITO","UF_OBITO","CAUSA_MORTE"] if not _central_campo_preenchido(d.get(c))]
        if not faltando:
            continue
        processados += 1
        raw = ""
        try:
            if drive is None:
                drive = _get_drive_service()
            item = _central_acha_arquivo(drive, d.get("NOME_ARQUIVO"), _PASTA_IMAGENS_ID)
            if item is None:
                item = _central_acha_arquivo(drive, d.get("NOME_ARQUIVO"), _PASTA_INBOX_ID)
            if item is None:
                detalhes.append({"linha": i, "arquivo": d.get("NOME_ARQUIVO"), "status": "arquivo_nao_encontrado"})
                continue
            fbytes = _download_image_bytes(_central_id_de(item))
            try:
                raw = str(_ocr_image_from_bytes(fbytes, mime_type="image/jpeg") or "")
            except Exception:
                try:
                    raw = str(_ocr_tiled(fbytes, mime_type="image/jpeg") or "")
                except Exception:
                    raw = ""
        except Exception as e:
            detalhes.append({"linha": i, "arquivo": d.get("NOME_ARQUIVO"), "status": "erro", "mensagem": str(e)[:120]})
            continue
        import re as _re2
        datas = sorted(set(_re2.findall(r"\b\d{1,2}[\/\.]\d{1,2}[\/\.]\d{4}\b", raw)))
        tem_causas = bool(_re2.search(r"CAUSA|Parte\s*I|Imediata|DoenÃ§a ou estado|Condi[Ã§c]Ãµe", raw, _re2.IGNORECASE))
        tem_nome = bool(_re2.search(r"Nome\s*[:\d]|Falecid|Falecimento", raw, _re2.IGNORECASE))
        detalhes.append({
            "linha": i,
            "arquivo": d.get("NOME_ARQUIVO"),
            "faltando": faltando,
            "status": "ok" if raw else "ocr_vazio",
            "datas_detectadas": datas[:5],
            "tem_secao_causas": tem_causas,
            "tem_bloco_nome": tem_nome,
            "ocr_preview": raw[:900],
        })
    return {"sucesso": True, "processados": processados, "detalhes": detalhes}
# ============================================================

# ============================================================
# [ANO] Endpoint /api/sanear_ano - sinaliza DATA_OBITO fora do ano auditado (2026) ou futura
# ============================================================
@app.post("/api/sanear_ano")
def api_sanear_ano(authorization: str = _Hdr(default=""), dry_run: bool = False,
                   ano: int = 2026):
    import datetime as _d
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    ano = int(ano)
    try:
        values = _central_le_planilha("Auditoria_Unica")
    except Exception as e:
        raise _HTTPExc(status_code=500, detail="Erro ao ler planilha: %s" % e)
    if not values:
        return {"sucesso": True, "mensagem": "Planilha vazia", "dry_run": dry_run, "detalhes": []}
    header = values[0]
    hoje = _d.datetime.now().date()
    updates = []
    detalhes = []
    for i, row in enumerate(values[1:], start=2):
        d = {}
        for idx, col in enumerate(header):
            d[col] = row[idx] if idx < len(row) else ""
        raw = (d.get("DATA_OBITO") or "").strip()
        if not raw:
            continue
        dt = None
        try:
            num = float(raw)
            if num > 1000:
                dt = (_d.datetime(1899, 12, 30) + _d.timedelta(days=num)).date()
        except Exception:
            pass
        if dt is None:
            m = _re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", raw)
            if m:
                try:
                    dt = _d.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                except Exception:
                    dt = None
        if dt is None:
            m2 = _re.match(r"^(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})$", raw)
            if m2:
                try:
                    dt = _d.date(int(m2.group(1)), int(m2.group(2)), int(m2.group(3)))
                except Exception:
                    dt = None
        if dt is None:
            continue
        motivo = None
        if dt.year != ano:
            motivo = "DATA_OBITO ano %d (fora de %d)" % (dt.year, ano)
        elif dt > hoje:
            motivo = "DATA_OBITO futura %s" % dt.isoformat()
        if not motivo:
            continue
        acoes = []
        if (d.get("STATUS") or "").strip() == "OK":
            updates.append((i, header.index("STATUS") + 1, "REVISAR"))
            acoes.append("STATUS OK->REVISAR")
        notas = (d.get("ERROS") or "").strip()
        nova_nota = "Sinalizado: %s - conferir imagem e corrigir data." % motivo
        if notas and nova_nota not in notas:
            nova_nota = notas + " | " + nova_nota
        updates.append((i, header.index("ERROS") + 1, nova_nota))
        acoes.append("ERROS atualizado")
        detalhes.append({"linha": i, "arquivo": d.get("NOME_ARQUIVO"),
                         "nome": d.get("NOME"), "data_original": raw,
                         "data_parseada": dt.isoformat(), "motivo": motivo,
                         "acoes": acoes})
    celulas = 0
    if not dry_run and updates:
        try:
            celulas = _central_escreve_celulas(updates)
        except Exception as e:
            raise _HTTPExc(status_code=500, detail="Erro ao gravar: %s" % e)
    celulas_hist = 0
    if not dry_run and detalhes:
        try:
            hist_values = _central_le_planilha("Auditoria")
            if hist_values:
                _hdr = hist_values[0]
                _i_st = _hdr.index("STATUS") if "STATUS" in _hdr else -1
                _i_er = _hdr.index("ERROS") if "ERROS" in _hdr else -1
                _i_nm = _hdr.index("NOME_ARQUIVO") if "NOME_ARQUIVO" in _hdr else -1
                _por_nome = {}
                for _r, _row in enumerate(hist_values[1:], start=2):
                    _nome = str(_row[_i_nm]).strip() if (_i_nm >= 0 and len(_row) > _i_nm) else ""
                    if _nome:
                        _por_nome.setdefault(_nome, []).append(_r)
                _upd_hist = []
                for _det in detalhes:
                    _nome_alvo = (_det.get("arquivo") or "").strip()
                    if not _nome_alvo or _nome_alvo not in _por_nome:
                        continue
                    _nota_h = "Sinalizado: %s - conferir imagem e corrigir data." % (_det.get("motivo") or "")
                    for _r in _por_nome[_nome_alvo]:
                        _row_h = hist_values[_r - 1]
                        if _i_st >= 0:
                            _val_st = str(_row_h[_i_st]).strip() if len(_row_h) > _i_st else ""
                            if _val_st == "OK":
                                _upd_hist.append((_r, _i_st + 1, "REVISAR"))
                        if _i_er >= 0:
                            _val_er = str(_row_h[_i_er]).strip() if len(_row_h) > _i_er else ""
                            _nova = _nota_h
                            if _val_er and _nova not in _val_er:
                                _nova = _val_er + " | " + _nova
                            _upd_hist.append((_r, _i_er + 1, _nova))
                if _upd_hist:
                    celulas_hist = _central_escreve_celulas(_upd_hist, aba="Auditoria")
        except Exception as e:
            logger.warning("api_sanear_ano: falha ao replicar no historico: %s" % e, exc_info=True)
    return {"sucesso": True, "dry_run": dry_run, "ano": ano,
            "sinalizados": len(detalhes), "celulas_gravadas": celulas,
            "celulas_gravadas_historico": celulas_hist, "detalhes": detalhes}
# ============================================================

# ============================================================
# Patch 40: Upload de DO pela Central (/api/upload)
# Salva a imagem na INBOX do Drive e dispara o OCR imediato.
# ============================================================
from fastapi import UploadFile as _UpFile
from fastapi import File as _FUp
from googleapiclient.http import MediaIoBaseUpload as _MediaUp
import io as _iou
def _get_drive_owner_service():
    from google.oauth2.credentials import Credentials as _Creds
    from googleapiclient.discovery import build as _Build
    _cid = os.getenv("DRIVE_OWNER_CLIENT_ID") or ""
    _csec = os.getenv("DRIVE_OWNER_CLIENT_SECRET") or ""
    _rt = os.getenv("DRIVE_OWNER_REFRESH_TOKEN") or ""
    if not (_cid and _csec and _rt):
        raise RuntimeError("Faltam DRIVE_OWNER_* no ambiente")
    _cred = _Creds(token=None, token_uri="https://oauth2.googleapis.com/token",
                   refresh_token=_rt, client_id=_cid, client_secret=_csec)
    return _Build("drive", "v3", credentials=_cred, cache_discovery=False)

def _drive_create_fallback(drive, corpo, media):
    try:
        return drive.files().create(body=corpo, media_body=media, fields="id, name, size").execute()
    except Exception as _ec:
        logger.warning("Upload: SA sem quota, tentando OAuth do dono: %s" % _ec)
        return _get_drive_owner_service().files().create(body=corpo, media_body=media, fields="id, name, size").execute()

_UPLOAD_EXT_MIME = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".bmp": "image/bmp", ".webp": "image/webp",
    ".tif": "image/tiff", ".tiff": "image/tiff", ".pdf": "application/pdf",
}
_UPLOAD_MAX_BYTES = 20 * 1024 * 1024

@app.post("/api/upload")
def api_upload(authorization: str = _Hdr(default=""), processar: bool = True,
               file: _UpFile = _FUp(...)):
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    nome = os.path.basename((file.filename or "arquivo")).strip()
    ext = os.path.splitext(nome)[1].lower()
    if ext not in _UPLOAD_EXT_MIME:
        raise _HTTPExc(status_code=415, detail="Formato nao suportado (%s). Use imagem ou PDF." % ext)
    dados = file.file.read()
    if not dados:
        raise _HTTPExc(status_code=400, detail="Arquivo vazio")
    if len(dados) > _UPLOAD_MAX_BYTES:
        raise _HTTPExc(status_code=413, detail="Arquivo grande demais (max 20MB)")
    drive = _get_drive_service()
    nome_original = nome
    stem, _, ex = nome.rpartition(".")
    idx = 0
    while True:
        _q = "name='%s' and '%s' in parents and trashed=false" % (nome.replace("'", "\'"), _PASTA_INBOX_ID)
        _exist = drive.files().list(q=_q, spaces="drive", fields="files(id, name)", pageSize=5).execute()
        if not _exist.get("files"):
            break
        idx += 1
        nome = "%s (%d).%s" % (stem, idx, ex)
    if idx:
        logger.info("Upload: '%s' ja existia na INBOX; usando '%s'" % (nome_original, nome))
    media = _MediaUp(_iou.BytesIO(dados), mimetype=_UPLOAD_EXT_MIME[ext], resumable=False)
    corpo = {"name": nome, "parents": [_PASTA_INBOX_ID]}
    criado = _drive_create_fallback(drive, corpo, media)
    id_arquivo = criado.get("id")
    logger.info("Upload OK: %s (%s) -> INBOX" % (nome, id_arquivo))
    resumo = {"sucesso": True, "arquivo": nome, "id_drive": id_arquivo,
              "salvo_em": "INBOX - DOs Novas", "processado_agora": False, "detalhe": ""}
    if idx:
        resumo["nome_original"] = nome_original
        resumo["renomeado"] = True
    if processar:
        try:
            r = _run_batch(limit=1, reprocess=True, files=nome)
            resumo["processado_agora"] = bool(r.get("processed", 0))
            for _k in ("processed", "duplicates", "rejected", "failed", "duplicated_files", "failed_files"):
                if _k in r:
                    resumo[_k] = r[_k]
            if r.get("success") is False and r.get("message"):
                resumo["detalhe"] = r["message"]
            elif not resumo["processado_agora"]:
                resumo["detalhe"] = "Arquivo salvo na INBOX; sera processado na proxima varredura automatica."
        except Exception as _eu:
            logger.warning("Upload: processamento imediato falhou: %s" % _eu, exc_info=True)
            resumo["detalhe"] = "Arquivo salvo na INBOX; processamento imediato falhou, aguarde a varredura automatica."
    return resumo

# ============================================================
# Patch 40: Upload de DO pela Central (/api/upload)
# Salva a imagem na INBOX do Drive e dispara o OCR imediato.
# ============================================================
from fastapi import UploadFile as _UpFile
from fastapi import File as _FUp
from googleapiclient.http import MediaIoBaseUpload as _MediaUp
import io as _iou

_UPLOAD_EXT_MIME = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".bmp": "image/bmp", ".webp": "image/webp",
    ".tif": "image/tiff", ".tiff": "image/tiff", ".pdf": "application/pdf",
}
_UPLOAD_MAX_BYTES = 20 * 1024 * 1024

@app.post("/api/upload")
def api_upload(authorization: str = _Hdr(default=""), processar: bool = True,
               file: _UpFile = _FUp(...)):
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    nome = os.path.basename((file.filename or "arquivo")).strip()
    ext = os.path.splitext(nome)[1].lower()
    if ext not in _UPLOAD_EXT_MIME:
        raise _HTTPExc(status_code=415, detail="Formato nao suportado (%s). Use imagem ou PDF." % ext)
    dados = file.file.read()
    if not dados:
        raise _HTTPExc(status_code=400, detail="Arquivo vazio")
    if len(dados) > _UPLOAD_MAX_BYTES:
        raise _HTTPExc(status_code=413, detail="Arquivo grande demais (max 20MB)")
    drive = _get_drive_service()
    nome_original = nome
    stem, _, ex = nome.rpartition(".")
    idx = 0
    while True:
        _q = "name='%s' and '%s' in parents and trashed=false" % (nome.replace("'", "\'"), _PASTA_INBOX_ID)
        _exist = drive.files().list(q=_q, spaces="drive", fields="files(id, name)", pageSize=5).execute()
        if not _exist.get("files"):
            break
        idx += 1
        nome = "%s (%d).%s" % (stem, idx, ex)
    if idx:
        logger.info("Upload: '%s' ja existia na INBOX; usando '%s'" % (nome_original, nome))
    media = _MediaUp(_iou.BytesIO(dados), mimetype=_UPLOAD_EXT_MIME[ext], resumable=False)
    corpo = {"name": nome, "parents": [_PASTA_INBOX_ID]}
    criado = _drive_create_fallback(drive, corpo, media)
    id_arquivo = criado.get("id")
    logger.info("Upload OK: %s (%s) -> INBOX" % (nome, id_arquivo))
    resumo = {"sucesso": True, "arquivo": nome, "id_drive": id_arquivo,
              "salvo_em": "INBOX - DOs Novas", "processado_agora": False, "detalhe": ""}
    if idx:
        resumo["nome_original"] = nome_original
        resumo["renomeado"] = True
    if processar:
        try:
            r = _run_batch(limit=1, reprocess=True, files=nome)
            resumo["processado_agora"] = bool(r.get("processed", 0))
            for _k in ("processed", "duplicates", "rejected", "failed", "duplicated_files", "failed_files"):
                if _k in r:
                    resumo[_k] = r[_k]
            if r.get("success") is False and r.get("message"):
                resumo["detalhe"] = r["message"]
            elif not resumo["processado_agora"]:
                resumo["detalhe"] = "Arquivo salvo na INBOX; sera processado na proxima varredura automatica."
        except Exception as _eu:
            logger.warning("Upload: processamento imediato falhou: %s" % _eu, exc_info=True)
            resumo["detalhe"] = "Arquivo salvo na INBOX; processamento imediato falhou, aguarde a varredura automatica."
    return resumo
# ============================================================
# Patch 41: Split de PDF em paginas reais + upload (/api/upload_pdf)
# ============================================================
try:
    import fitz  # PyMuPDF
    _HAS_FITZ = True
except Exception:
    _HAS_FITZ = False

import re as _re

def _sanitizar_nome(nome):
    nome = _re.sub(r'[\\/:*?"<>|]+', '', nome or "")
    nome = _re.sub(r'\s+', ' ', nome).strip()
    return nome

def _split_pdf_para_imagens(dados_pdf, dpi=200):
    if not _HAS_FITZ:
        raise RuntimeError("PyMuPDF (fitz) nao instalado no servidor")
    doc = fitz.open(stream=dados_pdf, filetype="pdf")
    if doc.needs_pass:
        doc.close()
        raise RuntimeError("PDF protegido por senha")
    if doc.page_count > MAX_PAGINAS_PDF_ABSOLUTO:
        _n = doc.page_count
        doc.close()
        raise PdfGrandeDemais("paginas_acima_do_limite", "%d paginas (limite %d)" % (_n, MAX_PAGINAS_PDF_ABSOLUTO), _n)
    paginas = []
    _log_mem("pdf inicio")
    try:
        for page in doc:
            mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            paginas.append(pix.tobytes("jpeg", jpg_quality=90))
            del pix
            fitz.TOOLS.store_shrink(100)
            gc.collect()
    finally:
        doc.close()
    return paginas

def _buscar_nome_na_auditoria(nome_arquivo):
    """Busca o NOME extraido na aba Auditoria_Unica para o arquivo."""
    try:
        ss = _get_sheets_service()
        resp = ss.spreadsheets().values().get(
            spreadsheetId=SHEET_ID,
            range="Auditoria_Unica!A1:Z"
        ).execute()
        valores = resp.get("values", [])
        if not valores:
            return ""
        cab = valores[0]
        idx_nome = cab.index("NOME") if "NOME" in cab else 4
        idx_arq = cab.index("NOME_ARQUIVO") if "NOME_ARQUIVO" in cab else 1
        for linha in valores[1:]:
            if len(linha) > idx_arq and linha[idx_arq] == nome_arquivo:
                if len(linha) > idx_nome:
                    return linha[idx_nome]
        return ""
    except Exception as e:
        logger.warning("buscar_nome_na_auditoria falhou: %s" % e)
        return ""

def _atualizar_nome_arquivo_na_planilha(nome_antigo, nome_novo):
    """Atualiza NOME_ARQUIVO na Auditoria e Auditoria_Unica apos renomeio."""
    try:
        ss = _get_sheets_service()
        for aba in ("Auditoria", "Auditoria_Unica"):
            resp = ss.spreadsheets().values().get(
                spreadsheetId=SHEET_ID, range="%s!A1:Z" % aba
            ).execute()
            valores = resp.get("values", [])
            if not valores:
                continue
            cab = valores[0]
            idx_arq = cab.index("NOME_ARQUIVO") if "NOME_ARQUIVO" in cab else 1
            for i, linha in enumerate(valores[1:], start=2):
                if len(linha) > idx_arq and linha[idx_arq] == nome_antigo:
                    col = chr(65 + idx_arq)
                    ss.spreadsheets().values().update(
                        spreadsheetId=SHEET_ID,
                        range="%s!%s%d" % (aba, col, i),
                        valueInputOption="RAW",
                        body={"values": [[nome_novo]]}
                    ).execute()
    except Exception as e:
        logger.warning("atualizar_nome_arquivo_na_planilha falhou: %s" % e)

def _renomear_por_nome_apos_ocr(drive, id_arquivo, nome_atual, data_prefixo, pag_idx):
    nome_paciente = _buscar_nome_na_auditoria(nome_atual)
    if not nome_paciente or nome_paciente.startswith("["):
        return nome_atual
    base = _sanitizar_nome(nome_paciente)
    novo = "DO_%s_%s_pag%d.jpg" % (data_prefixo, base, pag_idx)
    idx = 1
    while True:
        _q = "name='%s' and '%s' in parents and trashed=false" % (novo.replace("'", "\\'"), _PASTA_INBOX_ID)
        _exist = drive.files().list(q=_q, spaces="drive", fields="files(id)", pageSize=5).execute()
        if not _exist.get("files"):
            break
        stem, _, ex = novo.rpartition(".")
        novo = "%s_%d.%s" % (stem, idx, ex)
        idx += 1
    _rename_drive_file(id_arquivo, novo)
    _atualizar_nome_arquivo_na_planilha(nome_atual, novo)
    return novo

@app.post("/api/upload_pdf")
def api_upload_pdf(authorization: str = _Hdr(default=""), processar: bool = True,
                   file: _UpFile = _FUp(...)):
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    nome = os.path.basename((file.filename or "arquivo.pdf")).strip()
    ext = os.path.splitext(nome)[1].lower()
    if ext != ".pdf":
        raise _HTTPExc(status_code=415, detail="Formato nao suportado. Envie um PDF.")
    dados = file.file.read()
    if not dados:
        raise _HTTPExc(status_code=400, detail="Arquivo vazio")
    if len(dados) > _UPLOAD_MAX_BYTES:
        raise _HTTPExc(status_code=413, detail="Arquivo grande demais (max 20MB)")
    try:
        paginas = _split_pdf_para_imagens(dados)
    except PdfGrandeDemais as e:
        raise _HTTPExc(status_code=413, detail=str(e))
    except Exception as e:
        raise _HTTPExc(status_code=400, detail="Falha ao ler PDF: %s" % e)
    if not paginas:
        raise _HTTPExc(status_code=400, detail="PDF sem paginas")
    drive = _get_drive_service()
    data_prefixo = datetime.now().strftime("%Y-%m-%d")
    nomes_gerados = []
    for i, jpg in enumerate(paginas, start=1):
        out_name = "DO_%s_pag%d.jpg" % (data_prefixo, i)
        media = _MediaUp(_iou.BytesIO(jpg), mimetype="image/jpeg", resumable=False)
        corpo = {"name": out_name, "parents": [_PASTA_INBOX_ID]}
        criado = _drive_create_fallback(drive, corpo, media)
        nomes_gerados.append({"nome": out_name, "id": criado.get("id")})
    resumo = {"sucesso": True, "pdf": nome, "paginas": len(paginas),
              "arquivos": nomes_gerados, "processado_agora": False, "detalhe": ""}
    _n_pag = len(paginas)
    del paginas
    gc.collect()                   
    if processar:
        try:
            r = _run_batch(limit=_n_pag, reprocess=True,
                           files=[n["nome"] for n in nomes_gerados])
            resumo["processado_agora"] = bool(r.get("processed", 0))
            for _k in ("processed", "duplicates", "rejected", "failed",
                       "duplicated_files", "failed_files"):
                if _k in r:
                    resumo[_k] = r[_k]
            renomeados = []
            for i, n in enumerate(nomes_gerados, start=1):
                novo_nome = _renomear_por_nome_apos_ocr(
                    drive, n["id"], n["nome"], data_prefixo, i)
                if novo_nome != n["nome"]:
                    renomeados.append({"de": n["nome"], "para": novo_nome})
            resumo["renomeados"] = renomeados
        except Exception as _eu:
            logger.warning("upload_pdf: processamento/renomeio falhou: %s" % _eu, exc_info=True)
            resumo["detalhe"] = "Arquivos salvos; processamento/renomeio falhou, aguarde varredura."
    return resumo
# ============================================================
# Patch 41: Split de PDF em paginas reais + upload (/api/upload_pdf)
# ============================================================
try:
    import fitz  # PyMuPDF
    _HAS_FITZ = True
except Exception:
    _HAS_FITZ = False

import re as _re

def _sanitizar_nome(nome):
    nome = _re.sub(r'[\\/:*?"<>|]+', '', nome or "")
    nome = _re.sub(r'\s+', ' ', nome).strip()
    return nome

def _split_pdf_para_imagens(dados_pdf, dpi=200):
    if not _HAS_FITZ:
        raise RuntimeError("PyMuPDF (fitz) nao instalado no servidor")
    doc = fitz.open(stream=dados_pdf, filetype="pdf")
    if doc.needs_pass:
        doc.close()
        raise RuntimeError("PDF protegido por senha")
    if doc.page_count > MAX_PAGINAS_PDF_ABSOLUTO:
        _n = doc.page_count
        doc.close()
        raise PdfGrandeDemais("paginas_acima_do_limite",
                              "%d paginas (limite %d)" % (_n, MAX_PAGINAS_PDF_ABSOLUTO), _n)
    paginas = []
    _log_mem("pdf inicio")
    try:
        for page in doc:
            mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
            pix = page.get_pixmap(matrix=mat, alpha=False)
            paginas.append(pix.tobytes("jpeg", jpg_quality=90))
            del pix
            fitz.TOOLS.store_shrink(100)
            gc.collect()
    finally:
        doc.close()
    return paginas

def _buscar_nome_na_auditoria(nome_arquivo):
    """Busca o NOME extraido na aba Auditoria_Unica para o arquivo."""
    try:
        ss = _get_sheets_service()
        resp = ss.spreadsheets().values().get(
            spreadsheetId=SHEET_ID,
            range="Auditoria_Unica!A1:Z"
        ).execute()
        valores = resp.get("values", [])
        if not valores:
            return ""
        cab = valores[0]
        idx_nome = cab.index("NOME") if "NOME" in cab else 4
        idx_arq = cab.index("NOME_ARQUIVO") if "NOME_ARQUIVO" in cab else 1
        for linha in valores[1:]:
            if len(linha) > idx_arq and linha[idx_arq] == nome_arquivo:
                if len(linha) > idx_nome:
                    return linha[idx_nome]
        return ""
    except Exception as e:
        logger.warning("buscar_nome_na_auditoria falhou: %s" % e)
        return ""

def _atualizar_nome_arquivo_na_planilha(nome_antigo, nome_novo):
    """Atualiza NOME_ARQUIVO na Auditoria e Auditoria_Unica apos renomeio."""
    try:
        ss = _get_sheets_service()
        for aba in ("Auditoria", "Auditoria_Unica"):
            resp = ss.spreadsheets().values().get(
                spreadsheetId=SHEET_ID, range="%s!A1:Z" % aba
            ).execute()
            valores = resp.get("values", [])
            if not valores:
                continue
            cab = valores[0]
            idx_arq = cab.index("NOME_ARQUIVO") if "NOME_ARQUIVO" in cab else 1
            for i, linha in enumerate(valores[1:], start=2):
                if len(linha) > idx_arq and linha[idx_arq] == nome_antigo:
                    col = chr(65 + idx_arq)
                    ss.spreadsheets().values().update(
                        spreadsheetId=SHEET_ID,
                        range="%s!%s%d" % (aba, col, i),
                        valueInputOption="RAW",
                        body={"values": [[nome_novo]]}
                    ).execute()
    except Exception as e:
        logger.warning("atualizar_nome_arquivo_na_planilha falhou: %s" % e)

def _renomear_por_nome_apos_ocr(drive, id_arquivo, nome_atual, data_prefixo, pag_idx):
    nome_paciente = _buscar_nome_na_auditoria(nome_atual)
    if not nome_paciente or nome_paciente.startswith("["):
        return nome_atual
    base = _sanitizar_nome(nome_paciente)
    novo = "DO_%s_%s_pag%d.jpg" % (data_prefixo, base, pag_idx)
    idx = 1
    while True:
        _q = "name='%s' and '%s' in parents and trashed=false" % (novo.replace("'", "\\'"), _PASTA_INBOX_ID)
        _exist = drive.files().list(q=_q, spaces="drive", fields="files(id)", pageSize=5).execute()
        if not _exist.get("files"):
            break
        stem, _, ex = novo.rpartition(".")
        novo = "%s_%d.%s" % (stem, idx, ex)
        idx += 1
    _rename_drive_file(id_arquivo, novo)
    _atualizar_nome_arquivo_na_planilha(nome_atual, novo)
    return novo

@app.post("/api/upload_pdf")
def api_upload_pdf(authorization: str = _Hdr(default=""), processar: bool = True,
                   file: _UpFile = _FUp(...)):
    esperado = os.getenv("ENDPOINT_AUTH_TOKEN", "")
    if not esperado or authorization != "Bearer %s" % esperado:
        raise _HTTPExc(status_code=401, detail="Nao autorizado")
    nome = os.path.basename((file.filename or "arquivo.pdf")).strip()
    ext = os.path.splitext(nome)[1].lower()
    if ext != ".pdf":
        raise _HTTPExc(status_code=415, detail="Formato nao suportado. Envie um PDF.")
    dados = file.file.read()
    if not dados:
        raise _HTTPExc(status_code=400, detail="Arquivo vazio")
    if len(dados) > _UPLOAD_MAX_BYTES:
        raise _HTTPExc(status_code=413, detail="Arquivo grande demais (max 20MB)")
    try:
        paginas = _split_pdf_para_imagens(dados)
    except PdfGrandeDemais as e:
        raise _HTTPExc(status_code=413, detail=str(e))
    except Exception as e:
        raise _HTTPExc(status_code=400, detail="Falha ao ler PDF: %s" % e)
    if not paginas:
        raise _HTTPExc(status_code=400, detail="PDF sem paginas")
    drive = _get_drive_service()
    data_prefixo = datetime.now().strftime("%Y-%m-%d")
    nomes_gerados = []
    for i, jpg in enumerate(paginas, start=1):
        out_name = "DO_%s_pag%d.jpg" % (data_prefixo, i)
        media = _MediaUp(_iou.BytesIO(jpg), mimetype="image/jpeg", resumable=False)
        corpo = {"name": out_name, "parents": [_PASTA_INBOX_ID]}
        criado = _drive_create_fallback(drive, corpo, media)
        nomes_gerados.append({"nome": out_name, "id": criado.get("id")})
    resumo = {"sucesso": True, "pdf": nome, "paginas": len(paginas),
              "arquivos": nomes_gerados, "processado_agora": False, "detalhe": ""}
    if processar:
        try:
            r = _run_batch(limit=len(paginas), reprocess=True,
                           files=[n["nome"] for n in nomes_gerados])
            resumo["processado_agora"] = bool(r.get("processed", 0))
            for _k in ("processed", "duplicates", "rejected", "failed",
                       "duplicated_files", "failed_files"):
                if _k in r:
                    resumo[_k] = r[_k]
            renomeados = []
            for i, n in enumerate(nomes_gerados, start=1):
                novo_nome = _renomear_por_nome_apos_ocr(
                    drive, n["id"], n["nome"], data_prefixo, i)
                if novo_nome != n["nome"]:
                    renomeados.append({"de": n["nome"], "para": novo_nome})
            resumo["renomeados"] = renomeados
        except Exception as _eu:
            logger.warning("upload_pdf: processamento/renomeio falhou: %s" % _eu, exc_info=True)
            resumo["detalhe"] = "Arquivos salvos; processamento/renomeio falhou, aguarde varredura."
    return resumo
# ============================================================
# Patch 42 - Caminho 2: Migracao para Service Account no Drive
# Corrige 'invalid_grant: Token has been expired or revoked'
# usando a Service Account (DRIVE_SERVICE_ACCOUNT_JSON) em vez
# do OAuth (DRIVE_OWNER_*) expirado, ao criar arquivos no Drive.
# ============================================================
import json as _json
try:
    from google.oauth2 import service_account as _sa
    from googleapiclient.discovery import build as _build_drive
    _HAS_SA = True
except Exception:
    _HAS_SA = False

# Preserva a implementacao original do OAuth para fallback
if "_get_drive_owner_service_original" not in globals():
    try:
        _get_drive_owner_service_original = _get_drive_owner_service
    except NameError:
        _get_drive_owner_service_original = None

def _carregar_service_account_json():
    import base64 as _b64
    for var in ("DRIVE_SERVICE_ACCOUNT_JSON", "GOOGLE_SERVICE_ACCOUNT_JSON"):
        raw = os.getenv(var, "")
        if not raw:
            continue
        try:
            return _json.loads(raw)
        except Exception:
            pass
        try:
            return _json.loads(_b64.b64decode(raw).decode("utf-8"))
        except Exception:
            continue
    caminho = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "")
    if caminho and os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as _f:
                return _json.load(_f)
        except Exception:
            pass
    return None

def _get_drive_owner_service():
    """Sobrescrita: prioriza Service Account; fallback OAuth."""
    if _HAS_SA:
        info = _carregar_service_account_json()
        if info:
            try:
                _creds = _sa.Credentials.from_service_account_info(
                    info, scopes=["https://www.googleapis.com/auth/drive"])
                return _build_drive("drive", "v3", credentials=_creds, cache_discovery=False)
            except Exception as _e:
                logger.warning("Patch 42: Service Account falhou, usando OAuth: %s" % _e)
    if _get_drive_owner_service_original is not None:
        return _get_drive_owner_service_original()
    raise RuntimeError("Patch 42: nenhuma credencial de Drive disponivel")
# ============================================================
# Patch 44 - Proxy Apps Script para Drive (upload e renomeio)
# Prioriza o Web App (APPS_SCRIPT_PROXY_URL) para criar arquivos
# no Drive, eliminando a dependencia do refresh token OAuth
# (DRIVE_OWNER_*) que expirava (invalid_grant). Usa somente a
# biblioteca padrao (urllib).
# ============================================================
import urllib.request as _ur, urllib.parse as _up, json as _json_p, os as _os_p

class _KeepPostRedirect(_ur.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        # Apps Script responde 302 e entrega o JSON no GET do "echo":
        # seguir o redirect como POST gera 405/411 no Google.
        return new

def _proxy_url():
    return _os_p.getenv("APPS_SCRIPT_PROXY_URL", "").strip()

def _proxy_post(payload_bytes, params, mime="application/octet-stream", timeout=120):
    url = _proxy_url()
    if not url:
        raise RuntimeError("APPS_SCRIPT_PROXY_URL nao configurada")
    if _os_p.getenv("APPS_SCRIPT_PROXY_TOKEN", "").strip():
        params = dict(params)
        params["token"] = _os_p.getenv("APPS_SCRIPT_PROXY_TOKEN", "").strip()
    sep = "&" if "?" in url else "?"
    full = url + sep + _up.urlencode(params)
    req = _ur.Request(full, data=payload_bytes, method="POST")
    req.add_header("Content-Type", mime)
    req.add_header("Expect", "")
    opener = _ur.build_opener(_KeepPostRedirect)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    payload = _json_p.loads(raw)
    if not payload.get("success"):
        raise RuntimeError("Proxy Apps Script: %s" % payload.get("error", "erro desconhecido"))
    return payload

def _read_media_bytes(media):
    stream = None
    if hasattr(media, "stream"):
        stream = media.stream()
    elif hasattr(media, "_fd"):
        stream = media._fd
    if stream is not None and hasattr(stream, "read"):
        return stream.read()
    return media

def _drive_create_fallback(drive, corpo, media):
    """Patch 44: usa o Proxy Apps Script quando configurado; senao cai no fluxo original."""
    if _proxy_url():
        nome = corpo.get("name") or "arquivo.jpg"
        mime = media.mimetype() if hasattr(media, "mimetype") else corpo.get("mimeType", "application/octet-stream")
        pasta = corpo.get("parents") or corpo.get("parent")
        folder_id = ""
        if isinstance(pasta, (list, tuple)):
            folder_id = pasta[0] or ""
        elif isinstance(pasta, str):
            folder_id = pasta
        data = _read_media_bytes(media)
        result = _proxy_post(data, {"action": "create", "filename": nome, "folderId": folder_id}, mime=mime)
        return {"id": result.get("id"), "name": result.get("name"), "size": result.get("size")}
    svc = _get_drive_owner_service()
    return svc.files().create(body=corpo, media_body=media, fields="id, name, size").execute()

def _rename_via_proxy(file_id, filename):
    """Helper pronto: renomear arquivo no Drive via Proxy (action=rename)."""
    result = _proxy_post(b"", {"action": "rename", "fileId": file_id, "filename": filename})
    return result.get("id")

# ============================================================
# Patch 45 - Renomeio via Proxy Apps Script (fallback OAuth)
# ============================================================
def _rename_drive_file(file_id, novo):
    """Renomeia via Proxy quando configurado; senao usa o fluxo original."""
    if _proxy_url():
        try:
            return _rename_via_proxy(file_id, novo)
        except Exception as _e:
            logger.warning("Patch 45: proxy rename falhou, usando OAuth: %s" % _e)
    svc = _get_drive_owner_service()
    return svc.files().update(fileId=file_id, body={"name": novo}).execute()# ============================================================
# Patch 47 - Proxy Apps Script via base64 (texto puro)
# Corrige POST binario que o front-end do Google recusava
# (411 e pagina "Nao foi possivel abrir o arquivo"). Codifica
# os bytes em base64 antes de enviar; o Apps Script decodifica.
# ============================================================
def _proxy_post(payload_bytes, params, mime="application/octet-stream", timeout=120):
    import base64 as _b64
    url = _proxy_url()
    if not url:
        raise RuntimeError("APPS_SCRIPT_PROXY_URL nao configurada")
    final = dict(params)
    final["mime"] = mime
    body = b""
    if payload_bytes:
        final["encoding"] = "base64"
        body = _b64.b64encode(payload_bytes)
    if _os_p.getenv("APPS_SCRIPT_PROXY_TOKEN", "").strip():
        final["token"] = _os_p.getenv("APPS_SCRIPT_PROXY_TOKEN", "").strip()
    sep = "&" if "?" in url else "?"
    full = url + sep + _up.urlencode(final)
    req = _ur.Request(full, data=body, method="POST")
    req.add_header("Content-Type", "text/plain; charset=utf-8")
    req.add_header("Expect", "")
    opener = _ur.build_opener(_KeepPostRedirect)
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    payload = _json_p.loads(raw)
    if not payload.get("success"):
        raise RuntimeError("Proxy Apps Script: %s" % payload.get("error", "erro desconhecido"))
    return payload

# ============================================================
# Patch 50 - Transporte confiavel para o Proxy Apps Script
# 1) Leitura robusta dos bytes (seek 0; aceita UploadFile,
#    MediaFileUpload, caminho de arquivo ou bytes)
# 2) POST que segue redirects reenviando o CORPO (Apps Script:
#    /exec -> 302 -> /usercallback exige POST com body)
# ============================================================
def _read_media_bytes(media):
    if isinstance(media, (bytes, bytearray)):
        return bytes(media)
    if isinstance(media, str):
        with open(media, "rb") as fh:
            return fh.read()
    f = None
    if hasattr(media, "file") and hasattr(media.file, "read"):
        f = media.file
    elif hasattr(media, "stream"):
        f = media.stream()
    elif hasattr(media, "read"):
        f = media
    if f is None:
        raise RuntimeError("media sem leitura (tipo: %s)" % type(media).__name__)
    try:
        f.seek(0)
    except Exception:
        pass
    data = f.read()
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not data:
        raise RuntimeError("media vazio apos leitura (stream consumido?)")
    return data

class _NoRedirectSM(_ur.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def _proxy_post(payload_bytes, params, mime="application/octet-stream", timeout=120):
    import base64 as _b64
    url = _proxy_url()
    if not url:
        raise RuntimeError("APPS_SCRIPT_PROXY_URL nao configurada")
    final = dict(params)
    final["mime"] = mime
    body = b""
    if payload_bytes:
        final["encoding"] = "base64"
        body = _b64.b64encode(payload_bytes)
    if _os_p.getenv("APPS_SCRIPT_PROXY_TOKEN", "").strip():
        final["token"] = _os_p.getenv("APPS_SCRIPT_PROXY_TOKEN", "").strip()
    sep = "&" if "?" in url else "?"
    current = url + sep + _up.urlencode(final)
    opener = _ur.build_opener(_NoRedirectSM)
    jumps = []
    for hop in range(6):
        req = _ur.Request(current, data=body, method="POST")
        req.add_header("Content-Type", "text/plain; charset=utf-8")
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
            payload = _json_p.loads(raw)
            if not payload.get("success"):
                raise RuntimeError("Proxy Apps Script: %s" % payload.get("error", "erro desconhecido"))
            return payload
        except _ur.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308):
                loc = e.headers.get("Location")
                if not loc:
                    raise
                current = _up.urljoin(current, loc)
                jumps.append("%s->%s" % (e.code, loc[:70]))
                continue
            raise RuntimeError("Proxy HTTP %s em %s" % (e.code, current))
    raise RuntimeError("Proxy: muitos redirects: %s" % "; ".join(jumps))

# ============================================================
# Patch 51 - Proxy Apps Script: form-urlencoded + redirect padrao
# Envia o base64 no campo "data" (application/x-www-form-urlencoded)
# e segue o 302 do /exec como GET (sem corpo), como o Google exige.
# ============================================================
def _proxy_post(payload_bytes, params, mime="application/octet-stream", timeout=120):
    import base64 as _b64
    url = _proxy_url()
    if not url:
        raise RuntimeError("APPS_SCRIPT_PROXY_URL nao configurada")
    final = dict(params)
    final["mime"] = mime
    if payload_bytes:
        final["data"] = _b64.b64encode(payload_bytes).decode("ascii")
    if _os_p.getenv("APPS_SCRIPT_PROXY_TOKEN", "").strip():
        final["token"] = _os_p.getenv("APPS_SCRIPT_PROXY_TOKEN", "").strip()
    body = _up.urlencode(final).encode("utf-8")
    req = _ur.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("Accept", "application/json")
    req.add_header("Expect", "")
    opener = _ur.build_opener()
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    payload = _json_p.loads(raw)
    if not payload.get("success"):
        raise RuntimeError("Proxy Apps Script: %s" % payload.get("error", "erro desconhecido"))
    return payload# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# Patch 52 â€” Filtro anti-VERSO: verso da DO nÃ£o Ã© mais registrado como caso
# Intercepta a gravaÃ§Ã£o na planilha e descarta linhas STATUS = "VERSO".
# NÃ£o altera nenhuma funÃ§Ã£o existente â€” apenas envolve (wrap) as funÃ§Ãµes de
# gravaÃ§Ã£o. ReversÃ­vel removendo este bloco.
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

def _patch52_filtrar_verso(rows):
    """Remove linhas VERSO de uma lista de linhas (dicts ou listas na ordem HEADER)."""
    if not rows:
        return rows
    if isinstance(rows[0], dict):
        filtradas = [r for r in rows if str(r.get("STATUS", "")).strip().upper() != "VERSO"]
    else:
        try:
            i_status = HEADER.index("STATUS")
        except (ValueError, AttributeError, NameError):
            return rows
        filtradas = [
            r for r in rows
            if not isinstance(r, (list, tuple)) or len(r) <= i_status
            or str(r[i_status]).strip().upper() != "VERSO"
        ]
    removidas = len(rows) - len(filtradas)
    if removidas > 0:
        print(f"[PATCH52] Filtro anti-VERSO: {removidas} linha(s) de verso nao registrada(s) como caso.", flush=True)
    return filtradas


_orig_upsert_rows_to_sheet = _upsert_rows_to_sheet
def _upsert_rows_to_sheet(*args, **kwargs):
    rows = args[0] if args else kwargs.get("rows")
    filtradas = _patch52_filtrar_verso(rows)
    if args:
        args = (filtradas,) + args[1:]
    else:
        kwargs["rows"] = filtradas
    return _orig_upsert_rows_to_sheet(*args, **kwargs)


_orig_append_rows_to_sheet = _append_rows_to_sheet
def _append_rows_to_sheet(*args, **kwargs):
    rows = args[0] if args else kwargs.get("rows")
    filtradas = _patch52_filtrar_verso(rows)
    if args:
        args = (filtradas,) + args[1:]
    else:
        kwargs["rows"] = filtradas
    return _orig_append_rows_to_sheet(*args, **kwargs)

print("[PATCH52] Filtro anti-VERSO ativo: versos nao serao registrados como casos.", flush=True)
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ fim do Patch 52 â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
# Patch 53 â€” EdiÃ§Ã£o de campos da DO pela Central da Auditoria
# Endpoint POST /api/atualizar_campo: atualiza um campo da linha da DO na aba
# Auditoria_Unica e registra trilha de auditoria (EDITADO_POR, EDITADO_EM,
# VALOR_ORIGINAL). Campos editÃ¡veis controlados por lista fixa.
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

from fastapi import Request
from fastapi.responses import JSONResponse
import datetime as _dt53

_PATCH53_CAMPOS = {
    "NOME": ["NOME"],
    "MAE": ["NOME_MAE"],
    "CID": ["CID_BASICA", "CID_AUTOMATICO"],
    "CAUSA_BASICA": ["CAUSA_BASICA", "CAUSA_MORTE"],
    "DATA_OBITO": ["DATA_OBITO"],
    "MEDICO_ATESTANTE": ["MEDICO_ATESTANTE"],
    "CRM": ["CRM_MEDICO"],
    "IDADE": ["IDADE_ANOS"],
    "CIDADE": ["CIDADE_OBITO"],
}


def _patch53_col_letter(n):
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


@app.post("/api/atualizar_campo")
async def api_atualizar_campo(req: Request):
    auth = req.headers.get("authorization", "")
    if auth != "Bearer scs2026":
        return JSONResponse(status_code=401, content={"ok": False, "erro": "Nao autorizado."})
    try:
        dados = await req.json()
    except Exception:
        return JSONResponse(status_code=400, content={"ok": False, "erro": "JSON invalido."})

    nome_arquivo = str(dados.get("arquivo", "")).strip()
    campo = str(dados.get("campo", "")).strip().upper()
    novo_valor = str(dados.get("novo_valor", "")).strip()
    editado_por = str(dados.get("editado_por", "Coordenacao")).strip() or "Coordenacao"

    if not nome_arquivo or not campo or not novo_valor:
        return JSONResponse(status_code=400, content={"ok": False, "erro": "Informe arquivo, campo e novo_valor."})
    if campo not in _PATCH53_CAMPOS:
        return JSONResponse(status_code=400, content={"ok": False, "erro": "Campo nao editavel. Editaveis: " + ", ".join(_PATCH53_CAMPOS)})

    try:
        svc = _get_sheets_service()
        sh = svc.spreadsheets()
        meta = sh.get(spreadsheetId=SHEET_ID).execute()
        aba_title = None
        for s in meta.get("sheets", []):
            t = s["properties"]["title"]
            if t.strip().upper().replace(" ", "_") in ("AUDITORIA_UNICA", "AUDITORIAUNICA"):
                aba_title = t
                break
        if aba_title is None:
            return JSONResponse(status_code=404, content={"ok": False, "erro": "Aba Auditoria_Unica nao encontrada."})

        valores = sh.values().get(spreadsheetId=SHEET_ID, range=aba_title + "!A1:ZZ").execute().get("values", [])
        if not valores:
            return JSONResponse(status_code=404, content={"ok": False, "erro": "Planilha vazia."})

        header = [str(h).strip().upper() for h in valores[0]]

        def _idx(alias_list):
            for a in alias_list:
                if a in header:
                    return header.index(a)
            return None

        col_idx = _idx(_PATCH53_CAMPOS[campo])
        arq_idx = _idx(["ARQUIVO", "ARQUIVO_NOME", "NOME_ARQUIVO"])
        if col_idx is None:
            return JSONResponse(status_code=404, content={"ok": False, "erro": "Coluna de '" + campo + "' nao encontrada no cabecalho."})
        if arq_idx is None:
            return JSONResponse(status_code=404, content={"ok": False, "erro": "Coluna ARQUIVO nao encontrada."})

        row_idx = None
        valor_original = ""
        for i, row in enumerate(valores[1:], start=2):
            if len(row) > arq_idx and str(row[arq_idx]).strip() == nome_arquivo:
                row_idx = i
                valor_original = str(row[col_idx]) if len(row) > col_idx else ""
                break
        if row_idx is None:
            return JSONResponse(status_code=404, content={"ok": False, "erro": "Arquivo '" + nome_arquivo + "' nao encontrado na planilha."})

        # Garante colunas de auditoria (EDITADO_POR, EDITADO_EM, VALOR_ORIGINAL)
        audit_map = {}
        precisa_expandir = False
        for nome_col in ("EDITADO_POR", "EDITADO_EM", "VALOR_ORIGINAL"):
            if nome_col in header:
                audit_map[nome_col] = header.index(nome_col)
            else:
                audit_map[nome_col] = len(header)
                header.append(nome_col)
                precisa_expandir = True
        if precisa_expandir:
            nova_ultima = _patch53_col_letter(len(header))
            sh.values().update(
                spreadsheetId=SHEET_ID,
                range=aba_title + "!A1:" + nova_ultima + "1",
                valueInputOption="RAW",
                body={"values": [header]},
            ).execute()

        # Grava o novo valor
        sh.values().update(
            spreadsheetId=SHEET_ID,
            range=aba_title + "!" + _patch53_col_letter(col_idx + 1) + str(row_idx),
            valueInputOption="USER_ENTERED",
            body={"values": [[novo_valor]]},
        ).execute()

        # Grava a trilha de auditoria
        timestamp = _dt53.datetime.now().strftime("%d/%m/%Y %H:%M")
        historico = valor_original
        vo_idx = audit_map["VALOR_ORIGINAL"]
        if len(valores) > row_idx - 1 and len(valores[row_idx - 1]) > vo_idx and valores[row_idx - 1][vo_idx]:
            historico = str(valores[row_idx - 1][vo_idx]) + " | " + valor_original
        for nome_col, valor in (("EDITADO_POR", editado_por), ("EDITADO_EM", timestamp), ("VALOR_ORIGINAL", historico)):
            sh.values().update(
                spreadsheetId=SHEET_ID,
                range=aba_title + "!" + _patch53_col_letter(audit_map[nome_col] + 1) + str(row_idx),
                valueInputOption="RAW",
                body={"values": [[valor]]},
            ).execute()

        print("[PATCH53] Campo '" + campo + "' da DO " + nome_arquivo + " atualizado por " + editado_por + " (original: " + valor_original + ")", flush=True)
        return {"ok": True, "arquivo": nome_arquivo, "campo": campo, "valor_anterior": valor_original, "novo_valor": novo_valor, "editado_por": editado_por, "editado_em": timestamp}
    except JSONResponse:
        raise
    except Exception as e:
        print("[PATCH53] ERRO: " + repr(e), flush=True)
        return JSONResponse(status_code=500, content={"ok": False, "erro": repr(e)})

print("[PATCH53] Endpoint /api/atualizar_campo ativo: edicao de campos da DO com trilha de auditoria.", flush=True)
# â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€ fim do Patch 53 â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


@app.get("/patch")
def patch_info():
    return {
        "patch_mem": True,
        "version": "3.2",
        "max_paginas_pdf": MAX_PAGINAS_PDF_ABSOLUTO,
        "lote_padrao": LOTE_OCR_PADRAO,
        "psutil": _HAS_PSUTIL,
    }






