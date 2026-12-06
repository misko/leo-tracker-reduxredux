"""Print the analytic Markdown, native MathML and local figures into a self-contained report."""
import argparse
import html
from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent

STYLE = """
@page { size: letter; margin: 17mm 19mm 18mm;
 @bottom-right { content: counter(page); font: 8pt "Liberation Sans"; color:#45606c; } }
* { box-sizing:border-box }
body { margin:0; color:#172832; font:10.1pt/1.29 "Liberation Serif",serif }
h1,h2,h3,figcaption,th { font-family:"Liberation Sans",sans-serif }
h1 { font-size:18.5pt; line-height:1.12; margin:0 0 11pt }
h2 { font-size:14pt; line-height:1.17; margin:14pt 0 5pt; color:#143e52 }
h3 { font-size:11.5pt; margin:10pt 0 4pt; color:#143e52 }
h1,h2,h3 { break-after:avoid }
#a-shorter-formula-for-a-circular-orbit-and-spherical-nonrotating-earth,
#what-uncertainty-can-we-get-from-fullsamp07,
#six-one-second-recordings { break-before:page; margin-top:0; }
p { margin:5pt 0; orphans:2; widows:2 }
a { color:#165d70; text-decoration:none; }
math { font-family: "DejaVu Serif","FreeSerif",math; }
math[display=block] { margin:4pt 0; break-inside:avoid; }
p:has(>math[display=block]:only-child) { break-inside:avoid; margin:7pt 0 }
table { border-collapse:collapse; width:100%; margin:8pt 0; font:9pt/1.23 "Liberation Sans",sans-serif; break-inside:avoid }
thead { display:table-header-group }
th,td { padding:3.0pt 4.2pt; vertical-align:top; border-bottom:0.4pt solid #ccd9df }
th { color:#173a49; background:#eaf0f3; text-align:left }
tr,figure { break-inside:avoid }
figure { margin:9pt 0 8pt; text-align:center }
img { max-width:100%; max-height:103mm; object-fit:contain }
figcaption { margin-top:3pt; font-size:8.2pt; color:#405762 }
code { font:8.4pt "Liberation Mono",monospace; overflow-wrap:anywhere }
#what-uncertainty-can-we-get-from-fullsamp07 ~ p { margin:3pt 0; }
#what-uncertainty-can-we-get-from-fullsamp07 ~ p:has(>math[display=block]:only-child) { margin:4pt 0; }
#what-uncertainty-can-we-get-from-fullsamp07 ~ table td { padding-top:2.6pt; padding-bottom:2.6pt; }
"""


class Audit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.img=[]
        self.equations=0

    def handle_starttag(self,tag, attrs):
        info=dict(attrs)
        if tag=="math" and info.get("display")=="block":
            self.equations+=1
        if tag=="img":
            self.img.append(info["src"])


def render(output):
    source=ROOT/"DERIVATION.md"
    md=source.read_text()
    fragment=subprocess.check_output(
        ["pandoc","--from=markdown+tex_math_single_backslash","--to=html5","--mathml",source],text=True
    )
    parser=Audit()
    parser.feed(fragment)
    assert parser.equations==md.count(r"\[")+md.count("\n$$")//2, "Display equation conversion mismatch"
    for url in parser.img:
        assert not re.match(r"^\w+:",url) and (ROOT/url).is_file(), f"Missing local figure {url}"
    cache=Path.home()/".cache/ms-playwright"
    shell=sorted(cache.glob("chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"))
    browser=shell[-1] if shell else shutil.which("chromium") or shutil.which("google-chrome")
    if not browser:
        choices=sorted(cache.glob("chromium-*/chrome-linux64/chrome"))
        if not choices:
            raise FileNotFoundError("Local Chromium installation required")
        browser=choices[-1]
    title=html.escape(md.splitlines()[0].lstrip("# "))
    with tempfile.TemporaryDirectory(prefix="fullsamp07-typeset-") as temp:
        tmp=Path(temp)
        document=tmp/"report.html"
        document.write_text("<!doctype html><meta charset=utf-8><base href='"+
                            ROOT.as_uri()+"/'><title>"+title+"</title><style>"+STYLE+"</style>"+fragment)
        pdf=tmp/"report.pdf"
        subprocess.run([browser,"--headless","--no-sandbox","--disable-gpu","--disable-dev-shm-usage",
                        "--disable-background-networking","--no-pdf-header-footer","--allow-file-access-from-files",
                        f"--user-data-dir={tmp/'profile'}",f"--print-to-pdf={pdf}",document.as_uri()],
                       check=True,capture_output=True,timeout=90)
        assert pdf.is_file() and pdf.stat().st_size>0
        shutil.copyfile(pdf,output)
    print(f"{output}: {parser.equations} display equations, {len(parser.img)} figures")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("output",type=Path,nargs="?",default=ROOT/"FULLSAMP07-analytic-report.pdf")
    render(cli.parse_args().output)
