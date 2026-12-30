"""Immutable contract attachments are part of the transactional SQLite backup."""
import hashlib
import re
from pathlib import PurePosixPath
from flask import g
from . import get_db
from .contracts import history
from .services import fetch

MAX_ATTACHMENT = 10 * 1024 * 1024
EXTENSIONS = {'.pdf','.txt','.csv','.eml','.png','.jpg','.jpeg','.docx','.xlsx','.odt','.ods'}


def add_attachment(contract_id, version, upload, description=''):
    contract = fetch('contracts',contract_id)
    if contract['version']!=int(version or 0):
        raise ValueError('Der Vertrag wurde inzwischen geändert. Bitte neu laden.')
    filename = PurePosixPath((upload.filename or '').replace('\\','/')).name
    if not filename or len(filename)>240 or re.search(r'[\x00-\x1f\x7f]',filename) or PurePosixPath(filename).suffix.lower() not in EXTENSIONS:
        raise ValueError('Bitte einen Anhang mit gültigem Dateinamen wählen (PDF, Office, Text, EML oder Bild).')
    if len(description)>1000:
        raise ValueError('Die Anhangsbeschreibung darf höchstens 1000 Zeichen enthalten.')
    content = upload.stream.read(MAX_ATTACHMENT+1)
    if not content or len(content)>MAX_ATTACHMENT:
        raise ValueError('Ein Anhang muss zwischen 1 Byte und 10 MiB groß sein.')
    result = get_db().execute('INSERT INTO contract_attachments(contract_id,filename,description,content,byte_size,sha256,actor,contract_version) VALUES (?,?,?,?,?,?,?,?)',
                             (contract_id,filename,description.strip(),content,len(content),hashlib.sha256(content).hexdigest(),g.get('audit_actor','Lokaler Benutzer'),contract['version']+1)).lastrowid
    history(contract_id,f'Anhang hinzugefügt: {filename}')
    return result
