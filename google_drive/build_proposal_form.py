"""Build the revised one-page proposal in the user's supplied form.
Requires: python-docx, pypdf, reportlab, arabic-reshaper, python-bidi.
"""
from __future__ import annotations
from io import BytesIO
from pathlib import Path

import arabic_reshaper
from bidi.algorithm import get_display
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from pypdf import PdfReader, PdfWriter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / 'uploads' / 'فرم پیشنهاد موضوع پایان نامه.pdf'
DOCX_OUT = ROOT / 'پیشنهاد_موضوع_سامانه_توصیه‌گر.docx'
PDF_OUT = ROOT / 'پیشنهاد_موضوع_سامانه_توصیه‌گر.pdf'

TITLE = 'طراحی و پیاده‌سازی سامانه‌ی توصیه‌گر فیلم، سریال و انیمیشن با مدل یادگیری ماشین و مدل یادگیری عمیق گراف‌محور'
RESEARCHER_LINE = 'پژوهشگر: ........................................    استاد راهنما: ........................................'
PROJECT_TYPE = 'نوع پروژه:    ☐ ساخت    ☐ تحقیقاتی    ☒ برنامه‌نویسی'
ABSTRACT_PARAGRAPHS = [
    'با افزایش تنوع فیلم‌ها، سریال‌ها و انیمیشن‌ها، یافتن اثری متناسب با سلیقه‌ی کاربر دشوار است. هدف پروژه، طراحی و پیاده‌سازی سامانه‌ای است که از بازخورد کاربر و ویژگی‌های اثر برای پیشنهاد شخصی‌سازی‌شده استفاده کند. کاتالوگ محتوایی از منابع عمومیِ مجاز تهیه می‌شود. کاربران، آثار، ژانرها، کارگردانان و بازیگران به‌صورت گره و رابطه در پایگاه داده‌ی گرافی (مانند Neo4j) ذخیره و پیمایش می‌شوند؛ پایگاه داده‌ی برداری به‌کار نمی‌رود. نوع رسانه، ژانر، حال‌وهوا، شدت ژانر در مقیاس صفر تا ده و شناسه و نقش کارگردان، بازیگر و صداپیشه از ویژگی‌های توصیه‌اند. شدت ژانر در اثر از علاقه‌ی کاربر به آن جداست. علاقه‌ی کاربر به ژانر یا فرد از انتخاب صریح یا بازخورد او برآورد می‌شود؛ صرف حضور فرد در اثر، علاقه‌ی کاربر تلقی نمی‌شود.',
    'دو مدل اصلی ساخته می‌شود: LightFM، یک مدل یادگیری ماشین که تعامل کاربر و ویژگی‌های محتوا را به‌کار می‌گیرد؛ و LightGCN، یک مدل یادگیری عمیق گراف‌محورِ سبک که از گراف تعامل کاربر–اثر یاد می‌گیرد. دو مرحله به‌صورت آبشاری به هم وصل می‌شوند: LightFM نامزدها و امتیازهای اولیه را تولید می‌کند و LightGCN ناهمگنِ سفارشی فقط همان نامزدها را بازچینش می‌کند؛ خروجی نهایی از مرحله‌ی دوم می‌آید و هیچ ترکیب وزن‌دارِ دو مدلِ مستقل انجام نمی‌شود. برای سنجش، پنج پیکربندی مقایسه می‌شوند (محبوبیت، محتوامحور، LightFM، LightGCN، و آبشار)؛ این مقایسه‌ها تنها برای ارزیابی‌اند و مدل سومی ساخته نمی‌شود. برای بهبود کارایی، نسخه‌ها و تنظیمات سبک همین دو مدل و روش‌های مهندسی ویژگی و ساخت گراف آزموده می‌شود. کیفیت با بررسی جایگاه آثار پسندیده‌شده در فهرست پیشنهادها سنجیده خواهد شد. توصیه‌ی میان‌رسانه‌ای به شناسه‌ی داخلی مشترک و تعامل واقعی کاربران نیاز دارد؛ تعامل‌ها با آگاهی و رضایت جمع‌آوری می‌شوند.'
]

# ----- Editable DOCX, keeping the exact fields and order of the supplied form. -----
doc = Document()
sec = doc.sections[0]
sec.page_width = Cm(21.0)
sec.page_height = Cm(29.7)
sec.top_margin = Cm(1.35)
sec.bottom_margin = Cm(1.25)
sec.left_margin = Cm(1.6)
sec.right_margin = Cm(1.6)

styles = doc.styles
normal = styles['Normal']
normal.font.name = 'Arial'
normal.font.size = Pt(10.5)
normal.paragraph_format.space_after = Pt(0)
normal.paragraph_format.line_spacing = 1.0


def apply_rtl(paragraph, alignment=WD_ALIGN_PARAGRAPH.RIGHT):
    paragraph.alignment = alignment
    ppr = paragraph._p.get_or_add_pPr()
    bidi = OxmlElement('w:bidi')
    bidi.set(qn('w:val'), '1')
    ppr.append(bidi)


def add_run_font(run, size=10.5, bold=False):
    run.font.name = 'Arial'
    run.font.size = Pt(size)
    run.bold = bold
    rpr = run._r.get_or_add_rPr()
    fonts = rpr.rFonts
    if fonts is None:
        fonts = OxmlElement('w:rFonts')
        rpr.insert(0, fonts)
    for key in ('ascii', 'hAnsi', 'cs', 'eastAsia'):
        fonts.set(qn(f'w:{key}'), 'Arial')
    rtl = OxmlElement('w:rtl')
    rtl.set(qn('w:val'), '1')
    rpr.append(rtl)


def add_para(text, *, align=WD_ALIGN_PARAGRAPH.RIGHT, size=10.5, bold=False,
             before=0, after=0, line=1.0, keep=False):
    p = doc.add_paragraph()
    apply_rtl(p, align)
    pf = p.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line
    pf.keep_together = keep
    r = p.add_run(text)
    add_run_font(r, size, bold)
    return p

add_para('مؤسسه آموزش عالی صفاهان', align=WD_ALIGN_PARAGRAPH.CENTER, size=14, bold=True, after=1)
add_para('دانشکده فنی ـ مهندسی', align=WD_ALIGN_PARAGRAPH.CENTER, size=12, bold=True, after=7)
add_para('فرم پیشنهاد موضوع پایان‌نامه کارشناسی و کاردانی', align=WD_ALIGN_PARAGRAPH.CENTER, size=14, bold=True, after=12)
add_para(f'عنوان: {TITLE}', size=11, after=7)
add_para(RESEARCHER_LINE, size=10.5, after=8)
add_para(PROJECT_TYPE, size=11, after=16)
add_para('چکیده (شرح و ضرورت موضوع پروژه)', size=11, bold=True, after=5)
for i, paragraph in enumerate(ABSTRACT_PARAGRAPHS):
    add_para(paragraph, size=10.2, line=1.05, after=(4 if i == 0 else 0), keep=True)
add_para('نام و نام خانوادگی دانشجو: ........................................    امضاء: ........................    تاریخ: ........................', size=10, before=17, after=5)
add_para('نام و نام خانوادگی استاد: ..........................................    امضاء: ........................    تاریخ: ........................', size=10)

doc.core_properties.title = 'فرم پیشنهاد موضوع توصیه‌گر فیلم، سریال و انیمیشن'
doc.core_properties.subject = 'نسخه‌ی بازنگری‌شده بر اساس نظر استاد راهنما'
doc.save(DOCX_OUT)

# ----- Filled PDF: use the exact supplied PDF as the background page. -----
font_path = Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
font_bold_path = Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')
pdfmetrics.registerFont(TTFont('Persian', str(font_path)))
pdfmetrics.registerFont(TTFont('Persian-Bold', str(font_bold_path)))
FONT = 'Persian'


def visual(text: str) -> str:
    return get_display(arabic_reshaper.reshape(text), base_dir='R')


def draw_rtl(c, text, x_right, y, size, *, font=FONT):
    c.setFont(font, size)
    c.drawRightString(x_right, y, visual(text))


def fit_draw_rtl(c, text, x_right, y, max_width, size, *, min_size=8.5, font=FONT):
    current = size
    while current >= min_size:
        width = pdfmetrics.stringWidth(visual(text), font, current)
        if width <= max_width:
            draw_rtl(c, text, x_right, y, current, font=font)
            return current
        current -= 0.25
    draw_rtl(c, text, x_right, y, min_size, font=font)
    return min_size


def wrap_rtl(text, max_width, size, font=FONT):
    words = text.split()
    lines, current = [], ''
    for word in words:
        trial = word if not current else current + ' ' + word
        width = pdfmetrics.stringWidth(visual(trial), font, size)
        if current and width > max_width:
            lines.append(current)
            current = word
        else:
            current = trial
    if current:
        lines.append(current)
    return lines

reader = PdfReader(str(TEMPLATE))
page = reader.pages[0]
width = float(page.mediabox.width)
height = float(page.mediabox.height)
overlay_bytes = BytesIO()
c = canvas.Canvas(overlay_bytes, pagesize=(width, height), pageCompression=1)

# White out only the fill-in lines, then typeset the completed fields.
c.setFillColorRGB(1, 1, 1)
c.rect(45, 606, width - 90, 23, fill=1, stroke=0)
c.rect(45, 582, width - 90, 21, fill=1, stroke=0)
c.rect(45, 535, width - 90, 20, fill=1, stroke=0)
c.setFillColorRGB(0, 0, 0)
fit_draw_rtl(c, f'عنوان: {TITLE}', width - 50, 612, width - 100, 11.5)
fit_draw_rtl(c, RESEARCHER_LINE, width - 50, 588, width - 100, 11.2)
fit_draw_rtl(c, PROJECT_TYPE, width - 50, 540, width - 100, 11.5)

# Body text is wrapped against the original one-page form's available abstract area.
body_x = width - 50
body_width = width - 100
font_size = 10.15
leading = 14.0
y = 475
for p_index, paragraph in enumerate(ABSTRACT_PARAGRAPHS):
    for line_text in wrap_rtl(paragraph, body_width, font_size):
        draw_rtl(c, line_text, body_x, y, font_size)
        y -= leading
    if p_index < len(ABSTRACT_PARAGRAPHS) - 1:
        y -= 5
if y < 125:
    raise RuntimeError(f'Abstract would overlap the signature area (last baseline {y:.1f} pt).')

c.save()
overlay_bytes.seek(0)
overlay_page = PdfReader(overlay_bytes).pages[0]
page.merge_page(overlay_page)
writer = PdfWriter()
writer.add_page(page)
writer.add_metadata({
    '/Title': 'فرم پیشنهاد موضوع سامانه‌ی توصیه‌گر فیلم، سریال و انیمیشن',
    '/Subject': 'نسخهٔ نهایی؛ آبشار LightFM ← LightGCN ناهمگن سفارشی با بازچینش نامزدها',
})
with PDF_OUT.open('wb') as f:
    writer.write(f)

print(f'Wrote {DOCX_OUT}')
print(f'Wrote {PDF_OUT}; abstract last baseline={y:.1f} pt')
