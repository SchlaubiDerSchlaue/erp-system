"""CSV downloads for German spreadsheet programs."""
import csv
import io
from decimal import Decimal
from flask import send_file


def euro(cents):
    return f'{Decimal(cents)/100:.2f}'.replace('.', ',')


class Text(str):
    """User-supplied cell text; never evaluated as a formula by the spreadsheet."""
    def __new__(cls, value):
        value = '' if value is None else str(value)
        return super().__new__(cls, "'" + value if value.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')) else value)


def csv_file(filename, header, rows):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, delimiter=';')
    writer.writerow(header)
    writer.writerows(rows)
    return send_file(io.BytesIO(stream.getvalue().encode('utf-8-sig')), mimetype='text/csv; charset=utf-8', as_attachment=True, download_name=filename)
