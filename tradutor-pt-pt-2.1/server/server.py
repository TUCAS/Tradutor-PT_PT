"""Tradutor PT-PT 2.1 local MCP server.

The MCP server manages document extraction, translation jobs, progress, glossary,
and exports. It deliberately does not pretend to translate: the connected model
translates the extracted segments and submits the translated text back.
"""
from __future__ import annotations
import csv, hashlib, json, os, re, shutil, sqlite3, tempfile, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

APP_NAME = "Tradutor PT-PT 2.1"
ROOT = Path(os.environ.get("TRANSLATOR_WORKSPACE", Path.home() / "TradutorPTPT" )).expanduser().resolve()
ROOT.mkdir(parents=True, exist_ok=True)
DB = ROOT / "translator_jobs.sqlite3"
SUPPORTED = {
    ".pdf": "PDF", ".docx": "Word", ".doc": "Word legado (requer LibreOffice)",
    ".pptx": "PowerPoint", ".ppt": "PowerPoint legado (requer LibreOffice)",
    ".xlsx": "Excel", ".xls": "Excel legado (requer LibreOffice)",
    ".csv": "CSV", ".txt": "Texto", ".md": "Markdown", ".html": "HTML",
    ".htm": "HTML", ".rtf": "RTF", ".odt": "OpenDocument Text",
    ".ods": "OpenDocument Spreadsheet", ".odp": "OpenDocument Presentation",
    ".epub": "EPUB"
}

mcp = FastMCP(APP_NAME)


def _db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS jobs(
      id TEXT PRIMARY KEY, source_path TEXT NOT NULL, source_name TEXT NOT NULL,
      source_ext TEXT NOT NULL, source_hash TEXT NOT NULL, status TEXT NOT NULL,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, total_segments INTEGER NOT NULL,
      translated_segments INTEGER NOT NULL DEFAULT 0, glossary TEXT NOT NULL DEFAULT '{}',
      extraction_warnings TEXT NOT NULL DEFAULT '[]'
    );
    CREATE TABLE IF NOT EXISTS segments(
      id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
      ordinal INTEGER NOT NULL, locator TEXT NOT NULL, source_text TEXT NOT NULL,
      translated_text TEXT, status TEXT NOT NULL DEFAULT 'pending',
      UNIQUE(job_id, ordinal)
    );
    """)
    return c


def _safe_path(path: str) -> Path:
    p = Path(path).expanduser().resolve()
    # Explicitly permit files under workspace only. Set TRANSLATOR_WORKSPACE to
    # a dedicated folder rather than granting the server broad filesystem access.
    if p != ROOT and ROOT not in p.parents:
        raise ValueError(f"O ficheiro tem de estar dentro da pasta autorizada: {ROOT}")
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"Ficheiro não encontrado: {p}")
    return p


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _add(items, text, locator):
    if text is None:
        return
    value = str(text)
    if value.strip():
        items.append({"text": value, "locator": locator})


def _extract(path: Path):
    ext = path.suffix.lower()
    out, warnings = [], []
    if ext in (".doc", ".ppt", ".xls"):
        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if not soffice:
            raise RuntimeError(f"{ext} requer LibreOffice instalado para conversão de leitura. Instale LibreOffice ou converta o ficheiro para DOCX/PPTX/XLSX.")
        target_ext = {".doc":"docx", ".ppt":"pptx", ".xls":"xlsx"}[ext]
        with tempfile.TemporaryDirectory(prefix="tradutor-convert-") as td:
            cmd = [soffice, "--headless", "--convert-to", target_ext, "--outdir", td, str(path)]
            import subprocess
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            converted = Path(td) / (path.stem + "." + target_ext)
            if proc.returncode != 0 or not converted.exists():
                raise RuntimeError("Falha na conversão LibreOffice: " + (proc.stderr or proc.stdout)[-1000:])
            return _extract(converted)
    if ext == ".pdf":
        import fitz
        doc = fitz.open(path)
        for i, page in enumerate(doc):
            blocks = page.get_text("blocks")
            if not blocks or not any(str(b[4]).strip() for b in blocks):
                try:
                    import pytesseract
                    from PIL import Image
                    pix = page.get_pixmap(matrix=fitz.Matrix(2,2), alpha=False)
                    import io
                    ocr_text = pytesseract.image_to_string(Image.open(io.BytesIO(pix.tobytes("png"))), lang="eng")
                    if ocr_text.strip():
                        _add(out, ocr_text, {"type":"pdf_ocr_page", "page":i+1})
                    else:
                        warnings.append(f"Página {i+1}: sem texto extraível e OCR sem resultado.")
                except Exception as e:
                    warnings.append(f"Página {i+1}: sem texto extraível; OCR indisponível ou falhou ({type(e).__name__}).")
            else:
                for j, b in enumerate(blocks):
                    _add(out, b[4], {"type":"pdf_block", "page":i+1, "block":j})
        if doc.is_encrypted:
            warnings.append("PDF protegido por encriptação.")
        return out, warnings
    if ext == ".docx":
        from docx import Document
        d = Document(path)
        for i,p in enumerate(d.paragraphs): _add(out,p.text,{"type":"docx_paragraph","index":i})
        for ti,t in enumerate(d.tables):
            for ri,row in enumerate(t.rows):
                for ci,cell in enumerate(row.cells): _add(out,cell.text,{"type":"docx_cell","table":ti,"row":ri,"col":ci})
        for si,s in enumerate(d.sections):
            for kind,part in (("header",s.header),("footer",s.footer)):
                for i,p in enumerate(part.paragraphs): _add(out,p.text,{"type":kind,"section":si,"index":i})
        return out,warnings
    if ext == ".pptx":
        from pptx import Presentation
        prs=Presentation(path)
        for si,slide in enumerate(prs.slides):
            for sh_i,sh in enumerate(slide.shapes):
                if getattr(sh,"has_text_frame",False):
                    for pi,p in enumerate(sh.text_frame.paragraphs): _add(out,p.text,{"type":"pptx_text","slide":si,"shape":sh_i,"paragraph":pi})
                if getattr(sh,"has_table",False):
                    for ri,row in enumerate(sh.table.rows):
                        for ci,cell in enumerate(row.cells): _add(out,cell.text,{"type":"pptx_cell","slide":si,"shape":sh_i,"row":ri,"col":ci})
        return out,warnings
    if ext == ".xlsx":
        from openpyxl import load_workbook
        wb=load_workbook(path, data_only=False)
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if isinstance(cell.value,str) and not cell.value.startswith("="):
                        _add(out,cell.value,{"type":"xlsx_cell","sheet":ws.title,"cell":cell.coordinate})
        return out,warnings
    if ext == ".csv":
        with path.open(encoding="utf-8-sig",newline="") as f:
            for ri,row in enumerate(csv.reader(f)):
                for ci,val in enumerate(row): _add(out,val,{"type":"csv_cell","row":ri,"col":ci})
        return out,warnings
    if ext in (".txt",".md"):
        text=path.read_text(encoding="utf-8-sig")
        for i,line in enumerate(text.splitlines()): _add(out,line,{"type":"text_line","index":i})
        return out,warnings
    if ext in (".html",".htm"):
        from bs4 import BeautifulSoup
        soup=BeautifulSoup(path.read_text(encoding="utf-8"),"html.parser")
        for i,node in enumerate(soup.find_all(string=True)):
            if node.parent.name not in ("script","style") and str(node).strip(): _add(out,str(node),{"type":"html_text","index":i})
        return out,warnings
    if ext == ".rtf":
        from striprtf.striprtf import rtf_to_text
        raw=path.read_text(encoding="utf-8",errors="replace")
        for i,line in enumerate(rtf_to_text(raw).splitlines()): _add(out,line,{"type":"rtf_line","index":i})
        warnings.append("RTF: a exportação reconstruída poderá não preservar a formatação original.")
        return out,warnings
    if ext in (".odt",".ods",".odp"):
        from odf.opendocument import load
        from odf import text as odf_text, table as odf_table, draw as odf_draw
        doc=load(str(path))
        if ext==".odt":
            for i,node in enumerate(doc.getElementsByType(odf_text.P)):
                _add(out,"".join(n.data for n in node.childNodes if getattr(n,"data",None)),{"type":"odt_paragraph","index":i})
        elif ext==".ods":
            for ti,t in enumerate(doc.getElementsByType(odf_table.Table)):
                for ri,row in enumerate(t.getElementsByType(odf_table.TableRow)):
                    for ci,cell in enumerate(row.getElementsByType(odf_table.TableCell)):
                        val=" ".join("".join(n.data for n in p.childNodes if getattr(n,"data",None)) for p in cell.getElementsByType(odf_text.P))
                        _add(out,val,{"type":"ods_cell","table":ti,"row":ri,"col":ci})
        else:
            for i,node in enumerate(doc.getElementsByType(odf_text.P)):
                _add(out,"".join(n.data for n in node.childNodes if getattr(n,"data",None)),{"type":"odp_paragraph","index":i})
        warnings.append("OpenDocument: extração de texto suportada; reconstrução visual requer conversor compatível.")
        return out,warnings
    if ext == ".epub":
        from ebooklib import epub, ITEM_DOCUMENT
        from bs4 import BeautifulSoup
        book=epub.read_epub(str(path))
        idx=0
        for item in book.get_items_of_type(ITEM_DOCUMENT):
            soup=BeautifulSoup(item.get_content(),"html.parser")
            for node in soup.find_all(string=True):
                if node.parent.name not in ("script","style") and str(node).strip():
                    _add(out,str(node),{"type":"epub_text","item":item.get_name(),"index":idx}); idx+=1
        warnings.append("EPUB: extração suportada; reconstrução completa do pacote EPUB ainda não está implementada.")
        return out,warnings
    raise ValueError(f"Formato não suportado: {ext}. Formatos conhecidos: {', '.join(SUPPORTED)}")


@mcp.tool()
def list_supported_formats() -> dict:
    """Lista formatos de entrada e indica limitações conhecidas de reconstrução."""
    return {"formats":SUPPORTED,"workspace":str(ROOT),"note":"A leitura, a tradução e a reconstrução são capacidades distintas. A extração de texto não garante reconstrução idêntica do layout."}


@mcp.tool()
def inspect_document(file_path: str) -> dict:
    """Inspeciona um documento autorizado sem iniciar a tradução."""
    p=_safe_path(file_path)
    if p.suffix.lower() not in SUPPORTED: raise ValueError(f"Formato não suportado: {p.suffix}")
    result={"file_name":p.name,"format":SUPPORTED[p.suffix.lower()],"size_bytes":p.stat().st_size,"sha256":_sha(p),"extension":p.suffix.lower()}
    try:
        segs,warnings=_extract(p)
        result.update({"extractable_segments":len(segs),"warnings":warnings,"text_extraction":"available" if segs else "empty_or_scanned"})
    except ImportError as e:
        result.update({"text_extraction":"dependency_missing","missing_dependency":str(e)})
    return result


@mcp.tool()
def create_translation_job(file_path: str, glossary: dict | None = None) -> dict:
    """Extrai texto e cria um trabalho persistente, segmentado e retomável."""
    p=_safe_path(file_path)
    segs,warnings=_extract(p)
    if not segs: raise ValueError("Não foi extraído texto. Verifique se o ficheiro é digitalizado, vazio ou necessita de OCR.")
    job_id=str(uuid.uuid4())
    now=datetime.now(timezone.utc).isoformat()
    c=_db()
    c.execute("INSERT INTO jobs(id,source_path,source_name,source_ext,source_hash,status,created_at,updated_at,total_segments,glossary,extraction_warnings) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(job_id,str(p),p.name,p.suffix.lower(),_sha(p),"extracted",now,now,len(segs),json.dumps(glossary or {},ensure_ascii=False),json.dumps(warnings,ensure_ascii=False)))
    for i,s in enumerate(segs):
        sid=f"{job_id}:{i:06d}"
        c.execute("INSERT INTO segments(id,job_id,ordinal,locator,source_text) VALUES(?,?,?,?,?)",(sid,job_id,i,json.dumps(s["locator"],ensure_ascii=False),s["text"]))
    c.commit(); c.close()
    return {"job_id":job_id,"file_name":p.name,"total_segments":len(segs),"status":"extracted","warnings":warnings,"next_step":"Use get_translation_batch uma vez para obter o primeiro lote. Traduza-o e use save_and_get_next_batch para guardar e obter o lote seguinte; repita até next_batch.segments estar vazio."}


def _get_translation_batch_data(c, job_id: str, batch_size: int) -> dict:
    if batch_size < 1 or batch_size > 100:
        raise ValueError("batch_size deve estar entre 1 e 100")
    job = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not job:
        raise ValueError("Trabalho não encontrado")
    rows = c.execute(
        "SELECT id,ordinal,locator,source_text FROM segments "
        "WHERE job_id=? AND status='pending' ORDER BY ordinal LIMIT ?",
        (job_id, batch_size),
    ).fetchall()
    return {
        "job_id": job_id,
        "batch_count": len(rows),
        "total_segments": job["total_segments"],
        "translated_segments": job["translated_segments"],
        "glossary": json.loads(job["glossary"]),
        "segments": [
            {
                "segment_id": row["id"],
                "ordinal": row["ordinal"],
                "locator": json.loads(row["locator"]),
                "source_text": row["source_text"],
            }
            for row in rows
        ],
    }


@mcp.tool()
def get_translation_batch(job_id: str, batch_size: int = 20) -> dict:
    """Obtém o próximo lote por traduzir, preservando a ordem do documento."""
    c = _db()
    try:
        return _get_translation_batch_data(c, job_id, batch_size)
    finally:
        c.close()


def _save_translation_batch_data(c, job_id: str, translations: list[dict]) -> dict:
    if not isinstance(translations, list):
        raise ValueError("translations tem de ser uma lista")
    normalized = []
    seen = set()
    for item in translations:
        if not isinstance(item, dict):
            raise ValueError("Cada tradução tem de ser um objeto")
        segment_id = str(item.get("segment_id", ""))
        translated_text = item.get("translated_text")
        if not segment_id:
            raise ValueError("Falta segment_id")
        if translated_text is None:
            raise ValueError(f"Falta translated_text em {segment_id}")
        if segment_id in seen:
            raise ValueError(f"Segmento repetido no mesmo lote: {segment_id}")
        seen.add(segment_id)
        normalized.append((segment_id, str(translated_text)))

    c.execute("BEGIN IMMEDIATE")
    try:
        job = c.execute(
            "SELECT id,total_segments,translated_segments FROM jobs WHERE id=?",
            (job_id,),
        ).fetchone()
        if not job:
            raise ValueError("Trabalho não encontrado")

        saved = 0
        for segment_id, translated_text in normalized:
            cur = c.execute(
                "UPDATE segments SET translated_text=?,status='translated' "
                "WHERE id=? AND job_id=? AND status='pending'",
                (translated_text, segment_id, job_id),
            )
            if cur.rowcount == 1:
                saved += 1
                continue

            existing = c.execute(
                "SELECT status,translated_text FROM segments WHERE id=? AND job_id=?",
                (segment_id, job_id),
            ).fetchone()
            if not existing:
                raise ValueError(
                    f"Segmento inválido ou pertencente a outro trabalho: {segment_id}"
                )
            if (
                existing["status"] == "translated"
                and existing["translated_text"] == translated_text
            ):
                continue
            raise ValueError(
                f"Segmento já traduzido com conteúdo diferente: {segment_id}"
            )

        translated_count = int(job["translated_segments"]) + saved
        total_segments = int(job["total_segments"])
        if translated_count > total_segments:
            raise RuntimeError("Contagem de progresso inconsistente")
        status = "translated" if translated_count == total_segments else "in_progress"
        c.execute(
            "UPDATE jobs SET translated_segments=?,status=?,updated_at=? WHERE id=?",
            (
                translated_count,
                status,
                datetime.now(timezone.utc).isoformat(),
                job_id,
            ),
        )
        c.commit()
    except Exception:
        c.rollback()
        raise

    return {
        "job_id": job_id,
        "saved_in_call": saved,
        "translated_segments": translated_count,
        "total_segments": total_segments,
        "completion_ratio": (
            round(translated_count / total_segments, 4) if total_segments else 1
        ),
        "status": status,
        "complete": translated_count == total_segments,
    }


@mcp.tool()
def save_translation_batch(job_id: str, translations: list[dict]) -> dict:
    """Guarda traduções idempotentemente e atualiza o progresso numa transação."""
    c = _db()
    try:
        return _save_translation_batch_data(c, job_id, translations)
    finally:
        c.close()


@mcp.tool()
def save_and_get_next_batch(
    job_id: str,
    translations: list[dict],
    batch_size: int = 20,
) -> dict:
    """Guarda um lote e devolve o seguinte numa única chamada MCP."""
    if batch_size < 1 or batch_size > 100:
        raise ValueError("batch_size deve estar entre 1 e 100")
    if not translations:
        raise ValueError("Submeta pelo menos uma tradução antes de pedir o lote seguinte")
    c = _db()
    try:
        result = _save_translation_batch_data(c, job_id, translations)
        result["next_batch"] = _get_translation_batch_data(c, job_id, batch_size)
        return result
    finally:
        c.close()

@mcp.tool()
def get_job_status(job_id: str) -> dict:
    """Devolve o progresso, avisos e segmentos em falta de um trabalho."""
    c=_db(); j=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
    if not j: c.close(); raise ValueError("Trabalho não encontrado")
    pending=c.execute("SELECT COUNT(*) FROM segments WHERE job_id=? AND status='pending'",(job_id,)).fetchone()[0]
    c.close()
    return {"job_id":job_id,"file_name":j["source_name"],"status":j["status"],"total_segments":j["total_segments"],"translated_segments":j["translated_segments"],"pending_segments":pending,"completion_ratio":round(j["translated_segments"]/j["total_segments"],4) if j["total_segments"] else 1,"warnings":json.loads(j["extraction_warnings"]),"source_unchanged":Path(j["source_path"]).exists() and _sha(Path(j["source_path"]))==j["source_hash"]}


def _all_segments(job_id):
    c=_db(); j=c.execute("SELECT * FROM jobs WHERE id=?",(job_id,)).fetchone()
    if not j: c.close(); raise ValueError("Trabalho não encontrado")
    rows=c.execute("SELECT * FROM segments WHERE job_id=? ORDER BY ordinal",(job_id,)).fetchall(); c.close()
    missing=[r["id"] for r in rows if r["status"]!="translated" or r["translated_text"] is None]
    if missing: raise ValueError(f"Exportação bloqueada: {len(missing)} segmentos ainda não traduzidos. Exemplo: {missing[:5]}")
    if not Path(j["source_path"]).exists() or _sha(Path(j["source_path"]))!=j["source_hash"]: raise ValueError("O original foi alterado ou removido desde a extração. Crie um novo trabalho para evitar reconstruir sobre uma fonte diferente.")
    return j,rows


def _plain_docx(rows,out):
    from docx import Document
    d=Document()
    d.add_heading("Tradução — " + out.stem,0)
    for r in rows:
        loc=json.loads(r["locator"])
        if loc.get("type") in ("pdf_block","docx_paragraph","pptx_text","text_line","rtf_line","odt_paragraph","odp_paragraph","html_text","epub_text"):
            d.add_paragraph(r["translated_text"])
        else:
            d.add_paragraph(r["translated_text"])
    d.save(out)


def _export_source(job,rows,out):
    ext=job["source_ext"]; source=Path(job["source_path"])
    if ext==".docx":
        from docx import Document
        d=Document(source)
        for r in rows:
            loc=json.loads(r["locator"]); typ=loc["type"]; val=r["translated_text"]
            if typ=="docx_paragraph":
                p=d.paragraphs[loc["index"]]; p.text=val
            elif typ=="docx_cell": d.tables[loc["table"]].cell(loc["row"],loc["col"]).text=val
            elif typ in ("header","footer"):
                part=d.sections[loc["section"]].header if typ=="header" else d.sections[loc["section"]].footer
                part.paragraphs[loc["index"]].text=val
        d.save(out); return "Reconstructed DOCX; some run-level formatting may have changed."
    if ext==".pptx":
        from pptx import Presentation
        p=Presentation(source)
        for r in rows:
            loc=json.loads(r["locator"]); slide=p.slides[loc["slide"]]; shape=slide.shapes[loc["shape"]]
            if loc["type"]=="pptx_text":
                para=shape.text_frame.paragraphs[loc["paragraph"]]
                if para.runs: para.runs[0].text=r["translated_text"]; [setattr(x,"text","") for x in para.runs[1:]]
                else: para.text=r["translated_text"]
            elif loc["type"]=="pptx_cell": shape.table.cell(loc["row"],loc["col"]).text=r["translated_text"]
        p.save(out); return "Reconstructed PPTX; inspect text overflow and complex formatting manually."
    if ext==".xlsx":
        from openpyxl import load_workbook
        w=load_workbook(source)
        for r in rows:
            loc=json.loads(r["locator"])
            if loc["type"]=="xlsx_cell": w[loc["sheet"]][loc["cell"]]=r["translated_text"]
        w.save(out); return "Reconstructed XLSX; formulas and numeric values were not selected for translation."
    if ext==".csv":
        with source.open(encoding="utf-8-sig",newline="") as f: data=list(csv.reader(f))
        for r in rows:
            loc=json.loads(r["locator"]); data[loc["row"]][loc["col"]]=r["translated_text"]
        with out.open("w",encoding="utf-8-sig",newline="") as f: csv.writer(f).writerows(data)
        return "Reconstructed CSV; delimiter/quoting use Python csv defaults."
    if ext in (".txt",".md"):
        lines=source.read_text(encoding="utf-8-sig").splitlines()
        for r in rows: lines[json.loads(r["locator"])["index"]]=r["translated_text"]
        out.write_text("\n".join(lines)+"\n",encoding="utf-8")
        return "Reconstructed text file."
    if ext in (".html",".htm"):
        from bs4 import BeautifulSoup
        soup=BeautifulSoup(source.read_text(encoding="utf-8"),"html.parser")
        nodes=[n for n in soup.find_all(string=True) if n.parent.name not in ("script","style") and str(n).strip()]
        for r in rows:
            i=json.loads(r["locator"])["index"]
            if i<len(nodes): nodes[i].replace_with(r["translated_text"])
        out.write_text(str(soup),encoding="utf-8")
        return "HTML reconstruído; verificar scripts, atributos e estrutura visual."
    # PDF and remaining formats: produce a faithful text-first DOCX/PDF separately.
    return None


@mcp.tool()
def export_translation(job_id: str, output_format: str = "docx") -> dict:
    """Exporta apenas quando todos os segmentos estão traduzidos. Formatos: docx, pdf, source."""
    job,rows=_all_segments(job_id)
    fmt=output_format.lower()
    if fmt not in ("docx","pdf","source"): raise ValueError("output_format deve ser docx, pdf ou source")
    base=Path(job["source_name"]).stem
    target_dir=ROOT/"exports"/job_id; target_dir.mkdir(parents=True,exist_ok=True)
    if fmt=="source":
        ext=job["source_ext"]
        out=target_dir/(base+"_PT-PT"+ext)
        note=_export_source(job,rows,out)
        if note is None: raise ValueError(f"A reconstrução integral do formato {ext} ainda não está disponível. Exporte DOCX ou PDF de texto, mantendo o original como referência.")
    elif fmt=="docx":
        out=target_dir/(base+"_PT-PT.docx"); _plain_docx(rows,out)
        note="DOCX editável em formato de leitura contínua; a paginação/layout original pode não ser preservada."
    else:
        from reportlab.lib.pagesizes import A4
        from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,PageBreak
        from reportlab.lib.styles import getSampleStyleSheet,ParagraphStyle
        from reportlab.lib.enums import TA_LEFT
        from xml.sax.saxutils import escape
        out=target_dir/(base+"_PT-PT.pdf")
        styles=getSampleStyleSheet(); story=[]
        story.append(Paragraph(escape(base+" — Tradução PT-PT"),styles["Title"])); story.append(Spacer(1,14))
        for r in rows:
            txt=escape(r["translated_text"]).replace("\n","<br/>")
            story.append(Paragraph(txt,styles["BodyText"])); story.append(Spacer(1,6))
        SimpleDocTemplate(str(out),pagesize=A4).build(story)
        note="PDF reconstruído a partir do texto traduzido; não replica o layout, imagens, gráficos ou paginação do original."
    return {"job_id":job_id,"file_path":str(out),"file_name":out.name,"size_bytes":out.stat().st_size,"format":fmt,"reconstruction_note":note,"verified_exists":out.exists() and out.stat().st_size>0}


@mcp.tool()
def run_quality_checks(job_id: str) -> dict:
    """Executa verificações automáticas de completude, números, URLs e DOI. Não substitui revisão bilingue humana/modelo."""
    job, rows = _all_segments(job_id)
    numeric_re = re.compile(r"(?<![A-Za-z])[-+]?\d+(?:[.,]\d+)?%?(?![A-Za-z])")
    url_re = re.compile(r"https?://[^\s)\]}>]+", re.IGNORECASE)
    doi_re = re.compile(r"\b10\.\d{4,9}/[^\s)\]}>]+", re.IGNORECASE)
    issues=[]
    for r in rows:
        src=r["source_text"]; dst=r["translated_text"] or ""; sid=r["id"]
        if not dst.strip(): issues.append({"segment_id":sid,"type":"empty_translation","severity":"error"}); continue
        src_nums=numeric_re.findall(src); dst_nums=numeric_re.findall(dst)
        if sorted(src_nums)!=sorted(dst_nums): issues.append({"segment_id":sid,"type":"numeric_mismatch","severity":"warning","source":src_nums,"translated":dst_nums})
        src_urls=url_re.findall(src); dst_urls=url_re.findall(dst)
        if sorted(src_urls)!=sorted(dst_urls): issues.append({"segment_id":sid,"type":"url_mismatch","severity":"warning","source":src_urls,"translated":dst_urls})
        src_dois=doi_re.findall(src); dst_dois=doi_re.findall(dst)
        if sorted(src_dois)!=sorted(dst_dois): issues.append({"segment_id":sid,"type":"doi_mismatch","severity":"warning","source":src_dois,"translated":dst_dois})
        if src.strip()==dst.strip(): issues.append({"segment_id":sid,"type":"unchanged_segment","severity":"review","message":"O segmento permanece idêntico ao original; confirmar se deve ser mantido sem tradução."})
    errors=sum(x["severity"]=="error" for x in issues)
    warnings=sum(x["severity"]=="warning" for x in issues)
    review=sum(x["severity"]=="review" for x in issues)
    return {"job_id":job_id,"file_name":job["source_name"],"segments_checked":len(rows),"complete":True,"errors":errors,"warnings":warnings,"manual_review_items":review,"issues":issues,"note":"Verificações automáticas limitadas; não avaliam equivalência semântica, gramática, terminologia nem layout. A revisão bilingue continua obrigatória."}


@mcp.tool()
def get_document_glossary(job_id: str) -> dict:
    """Consulta o glossário associado ao trabalho."""
    c=_db(); r=c.execute("SELECT glossary FROM jobs WHERE id=?",(job_id,)).fetchone(); c.close()
    if not r: raise ValueError("Trabalho não encontrado")
    return json.loads(r["glossary"])


@mcp.tool()
def update_document_glossary(job_id: str, terms: dict) -> dict:
    """Atualiza equivalências terminológicas para aplicação nos lotes seguintes."""
    c=_db(); r=c.execute("SELECT glossary FROM jobs WHERE id=?",(job_id,)).fetchone()
    if not r: c.close(); raise ValueError("Trabalho não encontrado")
    g=json.loads(r["glossary"]); g.update({str(k):str(v) for k,v in terms.items()})
    c.execute("UPDATE jobs SET glossary=?,updated_at=? WHERE id=?",(json.dumps(g,ensure_ascii=False),datetime.now(timezone.utc).isoformat(),job_id)); c.commit(); c.close()
    return {"job_id":job_id,"glossary_terms":len(g),"glossary":g}


if __name__ == "__main__":
    mcp.run()
