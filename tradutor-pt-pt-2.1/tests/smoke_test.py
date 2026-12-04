"""Offline smoke test; stubs MCP transport while exercising document engine."""
import os, sys, tempfile, types, importlib.util
from pathlib import Path

class FakeMCP:
    def __init__(self, name): self.name=name
    def tool(self): return lambda fn: fn
    def run(self): pass

mcp_pkg=types.ModuleType('mcp'); server_pkg=types.ModuleType('mcp.server'); fast_pkg=types.ModuleType('mcp.server.fastmcp')
fast_pkg.FastMCP=FakeMCP
sys.modules.update({'mcp':mcp_pkg,'mcp.server':server_pkg,'mcp.server.fastmcp':fast_pkg})

with tempfile.TemporaryDirectory() as td:
    os.environ['TRANSLATOR_WORKSPACE']=td
    mod_path=Path(__file__).parents[1]/'server'/'server.py'
    spec=importlib.util.spec_from_file_location('translator_server',mod_path)
    mod=importlib.util.module_from_spec(spec); sys.modules[spec.name]=mod; spec.loader.exec_module(mod)
    from docx import Document
    src=Path(td)/'sample.docx'; d=Document(); d.add_heading('Test document',0); d.add_paragraph('This is a source paragraph.'); d.save(src)
    info=mod.inspect_document(str(src)); assert info['extractable_segments']>=2
    job=mod.create_translation_job(str(src)); jid=job['job_id']; assert job['total_segments']>=2
    while True:
        batch=mod.get_translation_batch(jid,20)
        if not batch['segments']: break
        translations=[{'segment_id':x['segment_id'],'translated_text':'Texto traduzido: '+x['source_text']} for x in batch['segments']]
        mod.save_translation_batch(jid,translations)
    status=mod.get_job_status(jid); assert status['pending_segments']==0 and status['source_unchanged']
    qc=mod.run_quality_checks(jid); assert qc['complete'] and qc['segments_checked']==status['total_segments']
    out=mod.export_translation(jid,'docx'); assert out['verified_exists']
    source_out=mod.export_translation(jid,'source'); assert source_out['verified_exists']
    # Spreadsheet and CSV source reconstruction
    from openpyxl import Workbook, load_workbook
    xsrc=Path(td)/'sample.xlsx'; wb=Workbook(); ws=wb.active; ws['A1']='Hello'; ws['B1']=12; wb.save(xsrc)
    xjob=mod.create_translation_job(str(xsrc)); xb=mod.get_translation_batch(xjob['job_id'])
    mod.save_translation_batch(xjob['job_id'],[{'segment_id':x['segment_id'],'translated_text':'Olá'} for x in xb['segments']])
    xout=mod.export_translation(xjob['job_id'],'source'); assert load_workbook(xout['file_path']).active['A1'].value=='Olá'
    csrc=Path(td)/'sample.csv'; csrc.write_text('Hello,World\n',encoding='utf-8')
    cjob=mod.create_translation_job(str(csrc)); cb=mod.get_translation_batch(cjob['job_id'])
    mod.save_translation_batch(cjob['job_id'],[{'segment_id':x['segment_id'],'translated_text':'Olá'} for x in cb['segments']])
    cout=mod.export_translation(cjob['job_id'],'source'); assert Path(cout['file_path']).read_text(encoding='utf-8-sig').startswith('Olá')
    # PDF text extraction and text-first PDF export
    import fitz
    psrc=Path(td)/'sample.pdf'; pdf=fitz.open(); page=pdf.new_page(); page.insert_text((72,72),'Hello from PDF'); pdf.save(psrc); pdf.close()
    pjob=mod.create_translation_job(str(psrc)); pb=mod.get_translation_batch(pjob['job_id'])
    mod.save_translation_batch(pjob['job_id'],[{'segment_id':x['segment_id'],'translated_text':'Olá do PDF'} for x in pb['segments']])
    pout=mod.export_translation(pjob['job_id'],'pdf'); assert Path(pout['file_path']).exists()
    print('SMOKE TEST OK: DOCX, XLSX, CSV, PDF; extraction, batch persistence and export.')
