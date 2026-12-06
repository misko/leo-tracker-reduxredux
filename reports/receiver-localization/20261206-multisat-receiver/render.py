"""Build a printable report with native equations and embedded study figures."""
import argparse
import html
from pathlib import Path
import re
import subprocess
import tempfile

cli=argparse.ArgumentParser()
cli.add_argument('source',nargs='?',type=Path,default=Path(__file__).resolve().parent/'REPORT.md')
cli.add_argument('--name',default='receiver-localization.pdf')
options=cli.parse_args()
source=options.source.resolve()
root=source.parent
report=source.read_text()
title=html.escape(report.splitlines()[0].lstrip('# '))
for target in re.findall(r'\]\(([^)]+)\)',report):
    if not target.startswith('https:'):
        assert (root/target).exists(), target
page=subprocess.check_output(['pandoc','--from=markdown+tex_math_single_backslash','--to=html5','--mathml',str(source)],text=True)
style="""
@page{size:A4;margin:14mm 17mm 14mm;
@bottom-right{content:counter(page);font:8pt 'Liberation Sans';color:#526879}}
body{font:10.6pt/1.34 'Liberation Serif';color:#172c37;margin:0}
h1,h2,th,figcaption{font-family:'Liberation Sans'}
h1{font-size:21pt;line-height:1.14;margin:0 0 10pt}
h2{font-size:16pt;line-height:1.18;margin:13pt 0 6pt;color:#134c60;break-after:avoid}
h2:not(#accuracy-by-number-of-observations){break-before:page}
p{margin:6pt 0;orphans:2;widows:2} a{color:#126375;text-decoration:none}
figure{margin:9pt 0;break-inside:avoid;text-align:center}img{max-width:100%;max-height:97mm;object-fit:contain}
figcaption{font-size:8pt;color:#345263;margin:3pt 0}
table{border-collapse:collapse;font:9pt/1.25 'Liberation Sans';width:100%;margin:8pt 0;break-inside:avoid}
th,td{padding:3.5pt;border-bottom:.5pt solid #cfdee3}th{background:#e7f0f1;color:#153e50}
math{font-family:'DejaVu Serif',math}math[display=block]{margin:8pt 0}
"""
cache=Path.home()/'.cache/ms-playwright'
browser=sorted(cache.glob('chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell'))[-1]
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)
    doc=path/'report.html'
    doc.write_text('<!doctype html><meta charset=utf-8><base href="'+html.escape(root.as_uri())+
        '/"><title>'+title+'</title><style>'+style+'</style>'+page)
    subprocess.run([browser,'--headless','--no-sandbox','--disable-gpu','--disable-dev-shm-usage',
                    '--disable-background-networking','--no-pdf-header-footer','--allow-file-access-from-files',
                    f'--user-data-dir={path/"browser"}',f'--print-to-pdf={root/options.name}',doc.as_uri()],
                    check=True,capture_output=True,timeout=90)
