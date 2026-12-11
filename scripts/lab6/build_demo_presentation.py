"""Build the Lab 6 Demo Day deck.

Product owns the deck: 12 slides, one idea per slide, every number traced to a
report in this repository. The script is the source of truth; the PDF in
``docs/demo/presentation.pdf`` is exported from the generated PPTX.

Run with a Python that has python-pptx installed (the bundled DSH runtime does)::

    python scripts/lab6/build_demo_presentation.py

Then export the PDF and preview PNGs with ``scripts/lab6/export_presentation.ps1``.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "demo" / "presentation.pptx"
SHOTS = ROOT / "docs" / "delivery" / "lab6"
ASSETS = ROOT / "docs" / "demo" / "assets"

# --- brand -------------------------------------------------------------------

BG = RGBColor(0xF6, 0xF4, 0xEC)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
INK = RGBColor(0x17, 0x20, 0x1C)
MUTED = RGBColor(0x6C, 0x72, 0x6C)
FAINT = RGBColor(0x8A, 0x8F, 0x88)
LINE = RGBColor(0xDD, 0xD9, 0xCA)
GREEN = RGBColor(0x1F, 0x5C, 0x43)
GREEN_SOFT = RGBColor(0xE4, 0xED, 0xE5)
AMBER = RGBColor(0xA8, 0x66, 0x00)
AMBER_SOFT = RGBColor(0xF6, 0xE7, 0xC8)
RED = RGBColor(0xA3, 0x3A, 0x32)
RED_SOFT = RGBColor(0xF2, 0xDE, 0xDB)

HEAD = "Georgia"
BODY = "Segoe UI"
BODY_SEMI = "Segoe UI Semibold"

SW, SH = 13.333, 7.5
MX, MR = 0.85, 12.48
TOTAL = 12


def inch(value: float) -> Inches:
    return Inches(value)


class Text:
    """Text frame wrapper that keeps paragraph spacing and mixed runs sane."""

    def __init__(self, slide, x, y, w, h, anchor=MSO_ANCHOR.TOP):
        box = slide.shapes.add_textbox(inch(x), inch(y), inch(w), inch(h))
        self.tf = box.text_frame
        self.tf.word_wrap = True
        self.tf.auto_size = MSO_AUTO_SIZE.NONE
        self.tf.margin_left = 0
        self.tf.margin_right = 0
        self.tf.margin_top = 0
        self.tf.margin_bottom = 0
        self.tf.vertical_anchor = anchor
        self._first = True

    def p(
        self,
        text,
        /,
        *,
        runs=None,
        align=PP_ALIGN.LEFT,
        space_before=0,
        space_after=0,
        line=1.0,
    ):
        if runs is None:
            runs = text
        paragraph = self.tf.paragraphs[0] if self._first else self.tf.add_paragraph()
        self._first = False
        paragraph.alignment = align
        paragraph.line_spacing = line
        paragraph.space_before = Pt(space_before)
        paragraph.space_after = Pt(space_after)
        if isinstance(runs, str):
            runs = [(runs, {})]
        for text, opts in runs:
            run = paragraph.add_run()
            run.text = text
            font = run.font
            font.name = opts.get("font", BODY)
            font.size = Pt(opts.get("size", 12))
            font.bold = opts.get("bold", False)
            font.italic = opts.get("italic", False)
            font.color.rgb = opts.get("color", INK)
            spacing = opts.get("spacing")
            if spacing:
                run.font._rPr.set("spc", str(int(spacing * 100)))
        return paragraph


def rect(slide, x, y, w, h, fill=None, line=None, radius=0.0, line_w=0.75):
    shape = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    s = slide.shapes.add_shape(shape, inch(x), inch(y), inch(w), inch(h))
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line
        s.line.width = Pt(line_w)
    s.shadow.inherit = False
    if radius:
        s.adjustments[0] = radius
    s.text_frame.word_wrap = True
    return s


def chip(slide, x, y, w, h, text, fg, bg, size=9.5):
    s = rect(slide, x, y, w, h, fill=bg, radius=0.5)
    tf = s.text_frame
    tf.margin_left = tf.margin_right = 0
    tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = text
    r.font.name = BODY_SEMI
    r.font.size = Pt(size)
    r.font.bold = True
    r.font.color.rgb = fg
    return s


def picture_cover(slide, path, x, y, w, h, crop_bottom=0.0):
    pic = slide.shapes.add_picture(str(path), inch(x), inch(y), inch(w), inch(h))
    iw, ih = pic.image.size
    image_ratio = iw / ih
    box_ratio = w / h
    if image_ratio > box_ratio:
        crop = (1 - box_ratio / image_ratio) / 2
        pic.crop_left = pic.crop_right = crop
    else:
        crop = (1 - image_ratio / box_ratio) / 2
        pic.crop_top = pic.crop_bottom = crop
    if crop_bottom:
        pic.crop_bottom = (pic.crop_bottom or 0) + crop_bottom
        pic.height = inch(h * (1 - crop_bottom))
        pic.top = inch(y + h * crop_bottom / 2)
    return pic


def background(slide):
    rect(slide, 0, 0, SW, SH, fill=BG)


def header(slide, kicker, page):
    t = Text(slide, MX, 0.38, 8.0, 0.3)
    t.p(
        [
            ("RDDH", {"font": BODY_SEMI, "size": 10, "bold": True, "color": GREEN, "spacing": 1.2}),
            ("  ·  DEMO DAY", {"font": BODY_SEMI, "size": 10, "color": FAINT, "spacing": 1.2}),
        ]
    )
    right = Text(slide, 9.2, 0.38, 3.28, 0.3)
    right.p(
        [("11 декабря 2026", {"size": 9.5, "color": FAINT})],
        align=PP_ALIGN.RIGHT,
    )
    rect(slide, MX, 0.92, MR - MX, 0.006, fill=LINE)
    k = Text(slide, MX, 1.02, 10.5, 0.26)
    k.p(
        [
            (
                kicker.upper(),
                {"font": BODY_SEMI, "size": 9.5, "bold": True, "color": GREEN, "spacing": 1.6},
            )
        ]
    )


def title(slide, text, y=1.32, size=29, w=10.9):
    t = Text(slide, MX, y, w, 1.2)
    for index, line_text in enumerate(text.split("\n")):
        t.p(
            [(line_text, {"font": HEAD, "size": size, "bold": True, "color": INK})],
            line=1.02,
            space_before=0 if index == 0 else 2,
        )


def footer(slide, page):
    t = Text(slide, MX, 7.1, 9.0, 0.24)
    t.p(
        [("Локальная демонстрация по согласованию с преподавателем", {"size": 7.5, "color": FAINT})]
    )
    n = Text(slide, 11.4, 7.1, 1.08, 0.24)
    n.p(
        f"{page:02d} / {TOTAL}",
        align=PP_ALIGN.RIGHT,
        runs=[(f"{page:02d} / {TOTAL}", {"size": 7.5, "color": FAINT})],
    )


def notes(slide, text):
    tf = slide.notes_slide.notes_text_frame
    tf.text = ""
    for index, block in enumerate(text.strip().split("\n\n")):
        p = tf.paragraphs[0] if index == 0 else tf.add_paragraph()
        p.text = block
        for run in p.runs:
            run.font.size = Pt(12)


def new_slide(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    background(slide)
    return slide


# --- slides ------------------------------------------------------------------


def slide_01_title(prs):
    slide = new_slide(prs)
    rect(slide, 8.95, 0, SW - 8.95, SH, fill=GREEN)
    # receipt card
    card = rect(slide, 9.45, 1.15, 3.5, 4.1, fill=WHITE, radius=0.04)
    card.rotation = -2
    t = Text(slide, 9.75, 1.45, 2.9, 3.5)
    t.p([("RDDH  /  ЧЕК", {"size": 8.5, "color": FAINT, "bold": True, "spacing": 1.4})])
    t.p([("Skyeng", {"font": HEAD, "size": 17, "bold": True, "color": INK})], space_before=14)
    t.p([("Курс английского языка", {"size": 9.5, "color": MUTED})], space_before=2)
    t.p([("24 900 ₽", {"font": HEAD, "size": 30, "bold": True, "color": GREEN})], space_before=12)
    t.p([("10.12.2026", {"size": 10, "color": MUTED})], space_before=4)
    t.p([("Обучение / Английский язык", {"size": 9.5, "color": MUTED})], space_before=2)
    t.p([("Статус", {"size": 8.5, "color": FAINT, "spacing": 1.2})], space_before=14)
    t.p(
        [("В реестре", {"font": BODY_SEMI, "size": 12, "bold": True, "color": GREEN})],
        space_before=2,
    )
    t.p([("Решение бухгалтера: включён", {"size": 8.5, "color": MUTED})], space_before=8)

    t = Text(slide, MX, 0.85, 7.4, 0.3)
    t.p(
        [
            (
                "DEMO DAY  ·  11 ДЕКАБРЯ 2026",
                {"font": BODY_SEMI, "size": 10, "bold": True, "color": GREEN, "spacing": 1.6},
            )
        ]
    )

    h = Text(slide, MX, 1.5, 7.7, 2.6)
    h.p([("Чек подан.", {"font": HEAD, "size": 46, "bold": True, "color": INK})], line=0.98)
    h.p([("Ответ получен.", {"font": HEAD, "size": 46, "bold": True, "color": INK})], line=0.98)

    sub = Text(slide, MX, 3.45, 7.3, 1.2)
    sub.p(
        "RDDH: компенсация расходов без писем в HR, Excel у бухгалтера "
        "и вопроса «что там с моим чеком?»",
        line=1.25,
        runs=[
            (
                "RDDH: компенсация расходов без писем в HR, Excel у бухгалтера "
                "и вопроса «что там с моим чеком?»",
                {"size": 14, "color": MUTED},
            )
        ],
    )

    bottom = Text(slide, MX, 6.35, 7.3, 0.3)
    bottom.p(
        [
            (
                "Лабораторная №6  ·  Product  ·  10 минут",
                {"font": BODY_SEMI, "size": 9.5, "color": FAINT},
            ),
        ]
    )
    notes(
        slide,
        "0:00–0:15. Добрый день. Я Product в RDDH. За десять минут покажу, как сотрудник "
        "подаёт чек и получает понятный ответ, что дальше. Демонстрация локальная, "
        "по согласованию с преподавателем.",
    )
    return slide


def slide_02_pain(prs):
    slide = new_slide(prs)
    header(slide, "Боль", 2)
    title(slide, "24 900 ₽ уже заплачено.\nВопрос — когда вернут.", size=30)

    body = Text(slide, MX, 2.95, 6.6, 2.7)
    body.p(
        "Анна оплатила курс английского. PDF-инвойс лежит в почте, приложение его не читает.",
        line=1.3,
        runs=[
            (
                "Анна оплатила курс английского. PDF-инвойс лежит в почте, "
                "приложение его не читает.",
                {"size": 12.5, "color": INK},
            )
        ],
        space_after=10,
    )
    body.p(
        "Подпадает ли обучение под политику — непонятно. Дедлайн подачи — легко пропустить.",
        line=1.3,
        runs=[
            (
                "Подпадает ли обучение под политику — непонятно. "
                "Дедлайн подачи — легко пропустить.",
                {"size": 12.5, "color": INK},
            )
        ],
        space_after=10,
    )
    body.p(
        "Через две недели Анна пишет в HR: «что там с моим чеком?»",
        line=1.3,
        runs=[
            (
                "Через две недели Анна пишет в HR: «что там с моим чеком?»",
                {"size": 12.5, "color": INK},
            )
        ],
    )

    # chat mock
    rect(slide, 7.75, 2.35, 4.72, 3.05, fill=WHITE, line=LINE, radius=0.04)
    t = Text(slide, 8.0, 2.55, 4.2, 0.3)
    t.p([("Анна  ·  маркетинг", {"font": BODY_SEMI, "size": 9, "color": FAINT})])
    rect(slide, 8.0, 2.95, 3.6, 0.85, fill=GREEN_SOFT, radius=0.12)
    bt = Text(slide, 8.2, 3.12, 3.2, 0.6)
    bt.p([("Что там с моим чеком?", {"size": 13, "color": INK})])
    t2 = Text(slide, 8.0, 4.0, 4.2, 0.3)
    t2.p([("Отправила PDF 10 декабря", {"size": 9, "color": MUTED})])
    t3 = Text(slide, 8.0, 4.75, 4.2, 0.3)
    t3.p([("Ответа нет", {"font": BODY_SEMI, "size": 10, "bold": True, "color": RED})])

    rect(slide, MX, 6.15, MR - MX, 0.62, fill=GREEN_SOFT, radius=0.08)
    t = Text(slide, 1.05, 6.27, 11.2, 0.38)
    t.p(
        [
            (
                "5 болей в PRD  ·  4 закрыты частично  ·  1 не закрыта  ·  ",
                {"font": BODY_SEMI, "size": 10.5, "bold": True, "color": GREEN},
            ),
            ("ни одна — не полностью", {"size": 10.5, "color": MUTED}),
        ]
    )
    footer(slide, 2)
    notes(
        slide,
        "0:15–0:50. Вот будни Анны. Курс оплачен, PDF в почте. Приложение чек не читает. "
        "Неясно, подпадает ли обучение под политику. Дедлайн легко пропустить. Через две недели — "
        "письмо в HR. Это не выдуманная боль: в PRD их пять, и мы не говорим, что закрыли все.",
    )


def slide_03_pains(prs):
    slide = new_slide(prs)
    header(slide, "Что мы закрываем", 3)
    title(slide, "Пять болей — один маршрут")

    rows = [
        (
            "1",
            "Фото чека не проходит из-за качества",
            "Поля извлекаются; 12 из 28 чеков уходят на проверку",
            "частично",
            AMBER,
        ),
        (
            "2",
            "Онлайн-чек приходит PDF-инвойсом",
            "PDF принимается; 70,6% против 87,5% у фото",
            "частично",
            AMBER,
        ),
        (
            "3",
            "Неясно, подпадает ли под политику",
            "Категория и причина видны; вердикта «одобрят» нет",
            "частично",
            AMBER,
        ),
        (
            "4",
            "Дедлайн подачи легко пропустить",
            "Периода и дедлайна нет: UC-04 не реализован",
            "нет",
            RED,
        ),
        ("5", "Нет видимости статуса", "Статус, причина, история; выплаты нет", "частично", AMBER),
    ]
    top = 2.35
    for index, (num, pain, what, status, color) in enumerate(rows):
        y = top + index * 0.8
        if index:
            rect(slide, MX, y - 0.02, MR - MX, 0.006, fill=LINE)
        t = Text(slide, MX, y + 0.17, 0.4, 0.3)
        t.p([(num, {"font": HEAD, "size": 15, "bold": True, "color": GREEN})])
        t = Text(slide, 1.25, y + 0.1, 4.55, 0.62)
        t.p([(pain, {"font": BODY_SEMI, "size": 12.5, "bold": True, "color": INK})], line=1.05)
        t = Text(slide, 5.95, y + 0.12, 5.0, 0.55)
        t.p([(what, {"size": 10.5, "color": MUTED})], line=1.15)
        bg = GREEN_SOFT if status == "частично" else RED_SOFT
        fg = GREEN if status == "частично" else RED
        chip(slide, 11.35, y + 0.17, 1.1, 0.34, status, fg, bg, size=9)
    t = Text(slide, MX, 6.75, 11.5, 0.3)
    t.p(
        [
            (
                "0 болей закрыто полностью. Так и говорим.",
                {"size": 9.5, "color": FAINT, "italic": True},
            )
        ]
    )
    footer(slide, 3)
    notes(
        slide,
        "0:50–1:30. Пять болей. Четыре закрыты частично: фото, PDF, подсказка категории, статус. "
        "Дедлайн не закрыт вообще. Ноль закрытых полностью. Для демо это значит: боль номер четыре "
        "не показываем, выплату не обещаем.",
    )


def slide_04_product(prs):
    slide = new_slide(prs)
    header(slide, "Продукт", 4)
    title(slide, "Три шага. Один экран.")

    steps = [
        ("01", "Сфотографировал или загрузил PDF", "JPG, PNG, PDF до 5 МБ. Дубль по sha256 — 409."),
        (
            "02",
            "Проверил поля и отправил",
            "Модель предлагает категорию; сумму и дату подтверждает человек.",
        ),
        ("03", "Видит статус и реестр", "Причина решения, история, CSV для бухгалтера."),
    ]
    for index, (num, head, sub) in enumerate(steps):
        y = 2.25 + index * 1.3
        t = Text(slide, MX, y, 0.6, 0.5)
        t.p([(num, {"font": HEAD, "size": 20, "bold": True, "color": GREEN})])
        t = Text(slide, 1.45, y, 4.9, 0.4)
        t.p([(head, {"font": BODY_SEMI, "size": 14, "bold": True, "color": INK})], line=1.05)
        t = Text(slide, 1.45, y + 0.42, 4.9, 0.55)
        t.p([(sub, {"size": 10.5, "color": MUTED})], line=1.2)
        if index < 2:
            rect(slide, 1.45, y + 1.06, 4.9, 0.006, fill=LINE)

    # roles
    t = Text(slide, MX, 6.55, 11.4, 0.35)
    t.p(
        [
            ("Сотрудник ", {"font": BODY_SEMI, "size": 9.5, "bold": True, "color": GREEN}),
            ("подаёт и видит статус   ·   ", {"size": 9.5, "color": MUTED}),
            ("Бухгалтер ", {"font": BODY_SEMI, "size": 9.5, "bold": True, "color": GREEN}),
            ("решает и собирает реестр   ·   ", {"size": 9.5, "color": MUTED}),
            ("Система ", {"font": BODY_SEMI, "size": 9.5, "bold": True, "color": GREEN}),
            ("предлагает и проверяет", {"size": 9.5, "color": MUTED}),
        ],
        line=1.3,
    )

    # screenshot card
    card_x, card_y, card_w, card_h = 6.75, 1.95, 5.75, 3.81
    rect(slide, card_x, card_y, card_w, card_h, fill=WHITE, line=LINE, radius=0.03)
    picture_cover(
        slide,
        ASSETS / "employee-list.png",
        card_x + 0.14,
        card_y + 0.14,
        card_w - 0.28,
        card_h - 0.28,
    )
    cap = Text(slide, card_x, card_y + card_h + 0.1, card_w, 0.3)
    cap.p([("Личный кабинет: заявки, статусы, суммы", {"size": 8.5, "color": FAINT})])
    footer(slide, 4)
    notes(
        slide,
        "1:30–2:00. Продукт — три шага. Загрузил, проверил и отправил, видит статус. "
        "Роли разделены: сотрудник подаёт, бухгалтер решает, система предлагает и проверяет. "
        "Сейчас покажу это на живом стенде.",
    )


def slide_05_demo1(prs):
    slide = new_slide(prs)
    header(slide, "Демо 1 · 60–70 секунд", 5)
    title(slide, "Фото чека → поля → отправка")

    # receipt card
    rect(slide, MX, 2.05, 5.55, 2.15, fill=WHITE, line=LINE, radius=0.03)
    t = Text(slide, 1.1, 2.25, 5.0, 1.8)
    t.p(
        [
            (
                "SKYENG  ·  ОБУЧЕНИЕ",
                {"font": BODY_SEMI, "size": 8.5, "bold": True, "color": FAINT, "spacing": 1.2},
            )
        ]
    )
    t.p(
        [("Курс английского языка", {"font": HEAD, "size": 18, "bold": True, "color": INK})],
        space_before=8,
    )
    t.p([("24 900 ₽", {"font": HEAD, "size": 44, "bold": True, "color": GREEN})], space_before=4)
    t.p(
        [("10.12.2026  ·  Обучение / Английский язык", {"size": 10.5, "color": MUTED})],
        space_before=4,
    )

    t = Text(slide, MX, 4.45, 5.6, 0.9)
    t.p(
        "Модель предлагает категорию. Сумму и дату Анна подтверждает сама.",
        line=1.25,
        runs=[
            (
                "Модель предлагает категорию. Сумму и дату Анна подтверждает сама.",
                {"size": 11.5, "color": INK},
            )
        ],
    )
    chip(
        slide,
        MX,
        5.15,
        3.9,
        0.42,
        "609 мс от загрузки до результата воркера",
        GREEN,
        GREEN_SOFT,
        size=9.5,
    )
    t = Text(slide, MX, 5.67, 5.6, 0.3)
    t.p([("Один живой прогон Qwen, 11.12. Не p95.", {"size": 8.5, "color": FAINT})])

    # phone
    rect(slide, 7.55, 1.2, 2.15, 5.75, fill=WHITE, line=LINE, radius=0.08)
    picture_cover(slide, SHOTS / "screenshots" / "06-mobile.png", 7.67, 1.32, 1.91, 5.51)
    t = Text(slide, 9.95, 3.35, 2.55, 2.2)
    t.p(
        [
            (
                "Что видно после отправки",
                {"font": BODY_SEMI, "size": 10, "bold": True, "color": GREEN},
            )
        ]
    )
    t.p(
        [
            (
                "Статус «В реестре», причина решения и история — без письма в HR.",
                {"size": 10.5, "color": MUTED},
            )
        ],
        space_before=6,
        line=1.25,
    )
    t.p(
        [
            (
                "Если модель не уверена — «Проверьте поля», а не «одобрено».",
                {"size": 10.5, "color": MUTED},
            )
        ],
        space_before=8,
        line=1.25,
    )
    footer(slide, 5)
    notes(
        slide,
        "2:00–3:10. Демо первое. Анна загружает фото чека на 24 900. Показываю: файл принят, "
        "поля извлечены, категория предложена, Анна подтверждает сумму и дату. Не модель решает — "
        "человек. Если модель не уверена, статус «Проверьте поля», а не «одобрено».\n\n"
        "Клики: личный кабинет → «Добавить чек» → выбрать english-photo.jpg → дождаться карточки → "
        "сверить 24 900 / 10.12.2026 / Обучение → «Подтвердить и отправить».",
    )


def slide_06_demo2(prs):
    slide = new_slide(prs)
    header(slide, "Демо 2 · 60–70 секунд", 6)
    title(slide, "Один чек — два решения")

    t = Text(slide, MX, 2.15, 11.4, 0.4)
    t.p(
        [
            (
                "ЧЕК НА 1 200,17 ₽",
                {"font": BODY_SEMI, "size": 9, "bold": True, "color": FAINT, "spacing": 1.4},
            )
        ]
    )
    t = Text(slide, MX, 2.42, 11.4, 0.95)
    t.p(
        [
            ("1 200,17 ₽", {"font": HEAD, "size": 44, "bold": True, "color": INK}),
            (" = ", {"font": HEAD, "size": 26, "color": MUTED}),
            ("1 000,00 ₽", {"font": HEAD, "size": 32, "bold": True, "color": GREEN}),
            (" + ", {"font": HEAD, "size": 22, "color": MUTED}),
            ("200,17 ₽", {"font": HEAD, "size": 32, "bold": True, "color": RED}),
        ]
    )
    t = Text(slide, 4.345, 3.42, 2.4, 0.3)
    t.p([("курс, компенсируется", {"size": 9.5, "color": GREEN})])
    t = Text(slide, 7.151, 3.42, 2.6, 0.3)
    t.p([("кружка, исключена", {"size": 9.5, "color": RED})])

    # two decision cards
    rect(slide, MX, 3.95, 5.55, 1.0, fill=WHITE, line=LINE, radius=0.04)
    t = Text(slide, 1.1, 4.1, 5.05, 0.7)
    t.p([("Курс — компенсируется", {"font": BODY_SEMI, "size": 13, "bold": True, "color": GREEN})])
    t.p(
        [("Английский язык входит в политику компании", {"size": 10, "color": MUTED})],
        space_before=3,
    )

    rect(slide, 6.75, 3.95, 5.73, 1.0, fill=WHITE, line=LINE, radius=0.04)
    t = Text(slide, 7.0, 4.1, 5.25, 0.7)
    t.p(
        [
            (
                "Подарочная кружка — исключена",
                {"font": BODY_SEMI, "size": 13, "bold": True, "color": RED},
            )
        ]
    )
    t.p(
        [("Не относится к обучению; в реестре — с причиной", {"size": 10, "color": MUTED})],
        space_before=3,
    )

    rect(slide, MX, 5.2, MR - MX, 1.15, fill=AMBER_SOFT, radius=0.06)
    t = Text(slide, 1.1, 5.3, 11.2, 0.95, anchor=MSO_ANCHOR.MIDDLE)
    t.p(
        [
            (
                "«Курс компенсируется, подарочная кружка исключена»",
                {"font": HEAD, "size": 14, "italic": True, "color": INK},
            )
        ]
    )
    t.p(
        [
            (
                "Основание обязательно. Approve без причины — 422, решение не автоматическое.",
                {"size": 9.5, "color": MUTED},
            )
        ],
        space_before=4,
    )
    t = Text(slide, MX, 6.55, 11.4, 0.3)
    t.p([("Бухгалтер решает. Система считает и сохраняет причину.", {"size": 10, "color": MUTED})])
    footer(slide, 6)
    notes(
        slide,
        "3:10–4:20. Демо второе, спорный чек. Курс 1 000 плюс подарочная кружка 200,17. "
        "Бухгалтер не может одобрить всё: кружка не относится к обучению. Он включает курс, "
        "исключает кружку с основанием. Система считает сумму и сохраняет причину — в реестре "
        "будет видно, почему 200,17 не вошли.\n\n"
        "Клики: кабинет бухгалтера → заявка 1 200,17 → «Основание» → отметить курс, снять кружку → "
        "«Одобрить частично».",
    )


def slide_07_demo3(prs):
    slide = new_slide(prs)
    header(slide, "Демо 3 · 60–70 секунд", 7)
    title(slide, "Реестр за декабрь: 29 400 ₽")

    body = Text(slide, MX, 2.45, 5.2, 3.4)
    items = [
        "В реестр попадают только approved. Остальные — исключёнными строками с причиной.",
        "Сумма включённых сходится: 29 400 ₽ за декабрь.",
        "CSV с «;», BOM и копейками — для 1С.",
    ]
    for index, item in enumerate(items):
        body.p(
            [
                ("—  ", {"size": 12, "bold": True, "color": GREEN}),
                (item, {"size": 11, "color": INK}),
            ],
            line=1.3,
            space_after=14,
        )

    card_x, card_y, card_w, card_h = 6.45, 1.95, 6.03, 4.33
    rect(slide, card_x, card_y, card_w, card_h, fill=WHITE, line=LINE, radius=0.03)
    picture_cover(
        slide,
        SHOTS / "qwen" / "04-registry.png",
        card_x + 0.12,
        card_y + 0.12,
        card_w - 0.24,
        card_h - 0.24,
    )
    cap = Text(slide, card_x, card_y + card_h + 0.08, card_w, 0.3)
    cap.p([("Реестр №21  ·  6 заявок  ·  29 400 ₽", {"size": 8.5, "color": FAINT})])

    t = Text(slide, MX, 6.55, 11.4, 0.3)
    t.p(
        [
            (
                "Выплата не подключена: /pay → 404. На демо не обещаем «деньги ушли».",
                {"size": 9, "color": RED},
            )
        ]
    )
    footer(slide, 7)
    notes(
        slide,
        "4:20–5:30. Демо третье, реестр. Бухгалтер собирает декабрьский реестр: 29 400. "
        "Включены только одобренные, у исключённых — причина. CSV выгружается для 1С. "
        "Выплата не подключена, и мы это говорим: /pay отдаёт 404, "
        "статус «Компенсирован» не врём.\n\n"
        "Клики: кабинет бухгалтера → «Реестр» → период 01.12–31.12 → «Скачать CSV».",
    )


def slide_08_ai(prs):
    slide = new_slide(prs)
    header(slide, "Как работает AI", 8)
    title(slide, "Модель — третий шаг, не первый")

    boxes = [
        ("Фото / PDF", "валидация, sha256, очередь"),
        ("Текст, сумма, дата", "извлечение полей и схема ответа"),
        ("Qwen: категория", "локально, 7B, GPU"),
        ("Проверки", "формат, продавец, правила"),
        ("Человек решает", "подтверждение и решение"),
    ]
    width, height, gap = 2.05, 1.3, 0.34
    for index, (head, sub) in enumerate(boxes):
        x = MX + index * (width + gap)
        fill = GREEN if index == 2 else WHITE
        fg = WHITE if index == 2 else INK
        sub_fg = RGBColor(0xD8, 0xE6, 0xDD) if index == 2 else MUTED
        rect(
            slide, x, 2.5, width, height, fill=fill, line=None if index == 2 else LINE, radius=0.07
        )
        t = Text(slide, x + 0.15, 2.6, width - 0.3, height - 0.2, anchor=MSO_ANCHOR.MIDDLE)
        t.p([(head, {"font": BODY_SEMI, "size": 11.5, "bold": True, "color": fg})], line=1.05)
        t.p([(sub, {"size": 8.5, "color": sub_fg})], space_before=5, line=1.15)
        if index < 4:
            arrow = slide.shapes.add_shape(
                MSO_SHAPE.RIGHT_ARROW,
                inch(x + width + 0.08),
                inch(3.03),
                inch(gap - 0.16),
                inch(0.22),
            )
            arrow.fill.solid()
            arrow.fill.fore_color.rgb = FAINT
            arrow.line.fill.background()
            arrow.shadow.inherit = False

    guards = [
        ("Модель ошибается", "needs_review с причиной, не тихое «одобрено»"),
        ("Модель недоступна", "ручная проверка, не 500"),
        ("Промпт v2", "+3 категории, −5 JSON-ошибок, −11 ретраев"),
    ]
    for index, (head, sub) in enumerate(guards):
        x = MX + index * 3.95
        rect(slide, x, 4.35, 3.72, 1.2, fill=WHITE, line=LINE, radius=0.05)
        t = Text(slide, x + 0.18, 4.5, 3.36, 0.9, anchor=MSO_ANCHOR.MIDDLE)
        t.p([(head, {"font": BODY_SEMI, "size": 11, "bold": True, "color": GREEN})])
        t.p([(sub, {"size": 9, "color": MUTED})], space_before=4, line=1.2)

    rect(slide, MX, 5.95, MR - MX, 0.55, fill=GREEN_SOFT, radius=0.08)
    t = Text(slide, 1.05, 6.07, 11.2, 0.3)
    t.p(
        [
            (
                "83,7% категория   ·   563 мс p95   ·   46,9% без ручной проверки",
                {"font": BODY_SEMI, "size": 11, "bold": True, "color": GREEN},
            ),
        ]
    )
    t = Text(slide, MX, 6.6, 11.4, 0.3)
    t.p(
        [
            (
                "Qwen2.5-7B-Instruct, локально на GPU. Живой прогон, 11.12.",
                {"size": 8.5, "color": FAINT},
            )
        ]
    )
    footer(slide, 8)
    notes(
        slide,
        "5:30–7:00. Модель — не магия и не первый шаг. Сначала файл и поля, "
        "потом модель предлагает "
        "категорию, потом проверки, потом человек. Если модель ошибается — заявка уходит на ручную "
        "проверку с причиной. Если модель недоступна — тоже ручная проверка, а не 500. "
        "Промпт второй версии дал плюс три категории и минус пять JSON-ошибок.",
    )


def slide_09_numbers(prs):
    slide = new_slide(prs)
    header(slide, "Цифры", 9)
    title(slide, "Что уже работает — и что нет")

    stats = [
        ("83,7%", "категория верна", "41 из 49, живой прогон Qwen", GREEN),
        ("46,9%", "без ручной проверки", "23 из 49, цель 80%", AMBER),
        ("563 мс", "p95 стадии модели", "49 вызовов, Lab 5", GREEN),
    ]
    for index, (value, label, sub, color) in enumerate(stats):
        x = MX + index * 3.95
        rect(slide, x, 2.3, 3.72, 2.35, fill=WHITE, line=LINE, radius=0.04)
        t = Text(slide, x + 0.25, 2.45, 3.2, 2.05, anchor=MSO_ANCHOR.MIDDLE)
        t.p([(value, {"font": HEAD, "size": 40, "bold": True, "color": color})], line=1.0)
        t.p(
            [(label, {"font": BODY_SEMI, "size": 11, "bold": True, "color": INK})],
            space_before=10,
            line=1.1,
        )
        t.p([(sub, {"size": 9, "color": MUTED})], space_before=4, line=1.2)

    rect(slide, MX, 5.05, MR - MX, 0.75, fill=INK, radius=0.06)
    t = Text(slide, 1.1, 5.15, 11.1, 0.55, anchor=MSO_ANCHOR.MIDDLE)
    t.p(
        [
            (
                "116 тестов  ·  6/6 гейтов  ·  9/9 evals  ·  21 атака (15 прогнано), 0 находок",
                {"font": BODY_SEMI, "size": 12, "bold": True, "color": WHITE},
            ),
        ]
    )
    t = Text(slide, MX, 6.0, 11.4, 0.3)
    t.p(
        [
            (
                "Тег v1.0.2-demo.2, commit e4f93b1. 116 pytest + 8 PostgreSQL-тестов в CI.",
                {"size": 8.5, "color": FAINT},
            )
        ]
    )
    t = Text(slide, MX, 6.45, 11.4, 0.3)
    t.p(
        [
            (
                "Числа из разных прогонов не складываем: модель и baseline считались отдельно.",
                {"size": 8.5, "color": FAINT, "italic": True},
            )
        ]
    )
    footer(slide, 9)
    notes(
        slide,
        "7:00–8:00. Три цифры. Категория — 83,7 процента на живом прогоне. Без ручной проверки — "
        "46,9 процента при цели 80: вот главный разрыв. Стадия модели — 563 миллисекунды p95. "
        "Ниже: 116 тестов, шесть гейтов, девять evals, 21 атака (15 прогнано) и ноль находок. "
        "Это не обещание, это проверяемые артефакты.",
    )


def slide_10_trust(prs):
    slide = new_slide(prs)
    header(slide, "Почему нам можно верить", 10)
    title(slide, "Не «мы уверены» — «вот где проверить»")

    quote = Text(slide, MX, 2.02, 11.3, 1.0)
    quote.p(
        "Мы не обещаем «всё закрыто». Мы показываем, что проверено, а что нет.",
        line=1.15,
        runs=[
            (
                "Мы не обещаем «всё закрыто». Мы показываем, что проверено, а что нет.",
                {"font": HEAD, "size": 17, "italic": True, "color": INK},
            )
        ],
    )

    cards = [
        ("116 тестов, 6/6 гейтов", "release_run --ref v1.0.2-demo.2"),
        ("9/9 evals, 45 записей", "run_evals --gate"),
        ("21 атака: 15 прогнано, 0 находок", "6 не прогнаны — говорим вслух"),
        ("82,2% категории на baseline", "воспроизводится одной командой"),
    ]
    positions = [(MX, 3.35), (6.85, 3.35), (MX, 4.95), (6.85, 4.95)]
    for (head, sub), (x, y) in zip(cards, positions):
        rect(slide, x, y, 5.63, 1.35, fill=WHITE, line=LINE, radius=0.04)
        t = Text(slide, x + 0.22, y + 0.15, 5.2, 1.05, anchor=MSO_ANCHOR.MIDDLE)
        if head.startswith("21"):
            t.p(
                [
                    (
                        "21 атака: 15 прогнано, ",
                        {"font": BODY_SEMI, "size": 12.5, "bold": True, "color": INK},
                    ),
                    ("0 находок", {"font": BODY_SEMI, "size": 12.5, "bold": True, "color": GREEN}),
                ]
            )
        else:
            t.p([(head, {"font": BODY_SEMI, "size": 12.5, "bold": True, "color": INK})])
        t.p([(sub, {"size": 9.5, "color": MUTED})], space_before=5, line=1.2)

    t = Text(slide, MX, 6.55, 11.4, 0.3)
    t.p(
        [
            (
                "Сырые отчёты: docs/quality/final-quality-report.md  ·  "
                "docs/delivery/lab6/release-checks/",
                {"size": 8.5, "color": FAINT},
            )
        ]
    )
    footer(slide, 10)
    notes(
        slide,
        "8:00–9:00. Почему верить. Не потому что мы уверены. Вот команда, которая поднимает "
        "релиз и прогоняет тесты. Вот гейты evals. Вот атаки: двадцать одна, пятнадцать прогнано, "
        "ноль находок, шесть не прогнаны — и мы это говорим. Вот baseline 82,2 процента, "
        "который воспроизводится одной командой.",
    )


def slide_11_limits(prs):
    slide = new_slide(prs)
    header(slide, "Честные границы", 11)
    title(slide, "Чего продукт пока не делает")

    limits = [
        ("46,9% без ручной проверки", "цель 80% — разрыв 33,1 п.п."),
        ("PDF: 70,6%", "против 87,5% у фото; цель — разрыв ≤5 п.п."),
        ("Продавец: 4/48", "точное совпадение; выплата — 404"),
        ("6 атак не прогнаны", "45 синтетических записей вместо живых"),
    ]
    for index, (head, sub) in enumerate(limits):
        y = 2.35 + index * 1.05
        if index:
            rect(slide, MX, y - 0.08, MR - MX, 0.006, fill=LINE)
        t = Text(slide, MX, y + 0.12, 5.5, 0.5)
        t.p([(head, {"font": HEAD, "size": 20, "bold": True, "color": RED})])
        t = Text(slide, 6.3, y + 0.2, 6.1, 0.55)
        t.p([(sub, {"size": 11, "color": MUTED})], line=1.2)

    t = Text(slide, MX, 6.55, 11.4, 0.4)
    t.p(
        [
            (
                "Это не мелкий шрифт. Это часть продукта: цена ошибки — деньги и доверие.",
                {"size": 10, "color": INK, "italic": True},
            )
        ]
    )
    footer(slide, 11)
    notes(
        slide,
        "9:00–9:30. Границы. Без ручной проверки проходит 46,9 процента — цель 80. PDF заметно "
        "хуже фото. Продавец угадывается редко. Выплата не подключена. Шесть атак не прогнаны. "
        "Мы показываем это не потому, что любим самокритику, "
        "а потому что цена ошибки — деньги и доверие.",
    )


def slide_12_ask(prs):
    slide = new_slide(prs)
    header(slide, "Что дальше", 12)
    title(slide, "50 живых чеков — и решение по выплате")

    asks = [
        (
            "01",
            "50 живых чеков",
            "Проверить калибровку и PDF на реальных данных, а не на синтетике.",
        ),
        (
            "02",
            "Закрыть два P0",
            "D-13: в реестре только approved. D-01: позднее одобрение не теряется.",
        ),
        ("03", "Решить по выплате", "T-11: статус «Компенсирован» и /pay вместо 404."),
    ]
    for index, (num, head, sub) in enumerate(asks):
        y = 2.3 + index * 1.25
        t = Text(slide, MX, y, 0.55, 0.4)
        t.p([(num, {"font": HEAD, "size": 17, "bold": True, "color": GREEN})])
        t = Text(slide, 1.4, y - 0.02, 5.4, 0.4)
        t.p([(head, {"font": BODY_SEMI, "size": 13.5, "bold": True, "color": INK})])
        t = Text(slide, 1.4, y + 0.36, 5.4, 0.6)
        t.p([(sub, {"size": 10, "color": MUTED})], line=1.2)

    rect(slide, 7.15, 2.15, 5.33, 3.2, fill=WHITE, line=LINE, radius=0.04)
    t = Text(slide, 7.4, 2.35, 4.85, 0.3)
    t.p([("КОМАНДА", {"font": BODY_SEMI, "size": 9, "bold": True, "color": FAINT, "spacing": 1.4})])
    team = [
        ("Product", "сценарий, цифры, презентация"),
        ("Delivery", "стенд, реестр, CSV"),
        ("AI", "Qwen, промпт, отказоустойчивость"),
        ("Quality", "гейты, атаки, границы"),
    ]
    for index, (role, what) in enumerate(team):
        y = 2.8 + index * 0.58
        t = Text(slide, 7.4, y, 1.1, 0.3)
        t.p([(role, {"font": BODY_SEMI, "size": 11, "bold": True, "color": GREEN})])
        t = Text(slide, 8.55, y, 3.7, 0.3)
        t.p([(what, {"size": 10.5, "color": INK})])

    t = Text(slide, MX, 6.15, 7.0, 0.5)
    t.p(
        [
            (
                "Спасибо. Вопросы — после демо.",
                {"font": HEAD, "size": 18, "italic": True, "color": INK},
            )
        ]
    )
    t = Text(slide, MX, 6.65, 11.4, 0.3)
    t.p([("Видео 2:22 — резерв, если живой стенд откажет.", {"size": 8.5, "color": FAINT})])
    footer(slide, 12)
    notes(
        slide,
        "9:30–10:00. Что дальше. Нужны пятьдесят живых чеков, чтобы проверить калибровку. "
        "Нужно закрыть два P0: реестр только из одобренных и позднее одобрение. И нужно решение "
        "по выплате. Команда: Product, Delivery, AI, Quality. Спасибо. Вопросы — после демо.",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT, help="target .pptx path")
    args = parser.parse_args()
    out = args.out

    prs = Presentation()
    prs.slide_width = inch(SW)
    prs.slide_height = inch(SH)
    prs.core_properties.title = "RDDH — Demo Day, лабораторная №6"
    prs.core_properties.author = "Product"
    prs.core_properties.subject = "Компенсация расходов без переписки"

    slide_01_title(prs)
    slide_02_pain(prs)
    slide_03_pains(prs)
    slide_04_product(prs)
    slide_05_demo1(prs)
    slide_06_demo2(prs)
    slide_07_demo3(prs)
    slide_08_ai(prs)
    slide_09_numbers(prs)
    slide_10_trust(prs)
    slide_11_limits(prs)
    slide_12_ask(prs)

    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    print(f"wrote {out} ({out.stat().st_size} bytes, {len(prs.slides)} slides)")


if __name__ == "__main__":
    main()
