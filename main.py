"""
OLX → Telegram: новые объявления о продаже домов с оценкой удобств.
Этот файл менять не нужно. Все настройки — в config.py.
"""
import csv
import html
import json
import os
import random
import re
import sys
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse

import requests
from curl_cffi import requests as cffi

import config

STATE_FILE = "seen.json"
SEEN_LIMIT = 6000
TG_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/128.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "uk-UA,uk;q=0.9,ru;q=0.8,en;q=0.7",
}

# ---------------------------------------------------------------------------
#  ПРАВИЛА ОЦЕНКИ (украинский + русский)
# ---------------------------------------------------------------------------

# Скрыть полностью
HIDE = [
    ("под снос", r"під\s+знесення|під\s+знос|на\s+знос|под\s+снос"),
    ("аварийный", r"аварійн|аварийн"),
    ("требует капремонта",
     r"(?:потребує|потребуе|требует|потрібен|потрібний|нужен|необхідн\w*|необходим\w*|під|под)\s+"
     r"(?:\w+\s+)?(?:кап\.?\s*ремонт|капремонт|капітальн\w*\s+ремонт|капитальн\w*\s+ремонт)"),
    ("без документов",
     r"без\s+документ|документів\s+немає|документів\s+нема|документов\s+нет|"
     r"документи\s+не\s+оформлен|документы\s+не\s+оформлен"),
    ("самострой", r"самобуд|самострой|самовільн|самовольн"),
    ("без фундамента", r"без\s+фундамент"),
    ("недострой",
     r"недобуд|недостро|незаверш\w*\s+(?:\w+\s+)?(?:будівництв|строительств|будинок|будинку|дом)|"
     r"\bкоробк[аиуоі]\b|"
     r"(?:під|под)\s+(?:оздоблення|отделку|внутрішн\w*\s+оздоблення|внутренн\w*\s+отделку)|"
     r"без\s+(?:внутрішнього\s+|внутренней\s+)?(?:оздоблення|отделки)|"
     r"\bбудуєтьс|\bстроится\b|строящ|"
     r"(?:на\s+стадії|в\s+процесі|на\s+стадии|в\s+процессе)\s+будівництв|(?:на\s+стадии|в\s+процессе)\s+строительств|"
     r"без\s+(?:даху|крыши|вікон|окон)\b"),
    ("часть дома",
     r"\b[1-3]\s*/\s*[2-4]\s+(?:частин\w*\s+|част\w*\s+)?(?:будин|дом|хат|житлов)|½|"
     r"\bпів\s*будин|\bполдома\b|\bпол\s+дома\b|половин\w*\s+(?:\w+\s+)?(?:будин|дом|хат)|"
     r"тип\s+будинку:\s*частина\s+будинку|"
     r"(?:продам|продаю|продається|продаеться|продаж|продажа|продается|продаётся)\s+(?:\w+\s+)?"
     r"(?:частин\w*|часть|частк\w*|долю|долі|частку|половин\w*)\s+(?:\w+\s+)?(?:будин|дом|хат)|"
     r"на\s+(?:2|двох|двоих|два)\s+(?:господар|хозя)"),
    ("участок без дома",
     r"будинку\s+на\s+ділянці\s+(?:немає|нема|відсутн)|на\s+ділянці\s+(?:немає|нема)\s+будинку|"
     r"дома\s+на\s+участке\s+нет\b|на\s+участке\s+нет\s+дома|без\s+будинку|без\s+дома\b"),
]

# Аренда, случайно попавшая в продажу
RENT_TITLE = r"оренд|аренд|\bзда[мює]|\bсда[мюё]|подобов|посуточ|найм"
RENT_TEXT = (r"\bздам\b|\bздаю\b|\bсдам\b|\bсдаю\b|довгостроков\w*\s+оренд|"
             r"долгосрочн\w*\s+аренд|подобово|посуточно|оренда\s+на\s+(?:тривал|довг)|"
             r"грн\s*/\s*(?:міс|мес)|на\s+місяць|в\s+месяц|за\s+місяць|за\s+месяц")

TOILET_WORDS = r"(?:туалет|санвуз|сануз|зручност|удобств|вбиральн|убиральн|уборн|с/в)"
OUT_PLACE = (r"(?:надвор|на\s+вулиц|на\s+улиц|(?:на|у|в|во)\s+двор|(?:на|у|в)\s+подвір|"
             r"(?:на|во)\s+подвор|окремо\s+від\s+будинк|отдельно\s+от\s+дома)")
TOILET_OUT = (r"(?:зручност|удобств|туалет|санвузол|санвузл|санузел|санузл|вбиральн|уборн)\w*"
              r"(?:[\s,:;\-–—]+[\w/]+){0,4}?[\s,:;\-–—]+(?:на|у|в|во|біля|возле|около)?\s*"
              r"(?:вулиц|улиц|двор|подвір|надвор|надвір)|"
              r"(?:надвір|надвор|дворов|вуличн|уличн)\w*\s+(?:\w+\s+)?(?:туалет|санвузол|санузел|вбиральн|уборн)|"
              r"без\s+зручностей|без\s+удобств")
TOILET_IN_HOUSE = (TOILET_WORDS + r"\w*(?:\s+[\w/]+){0,3}?\s+(?:в|у|всередині|внутри|внутрі)\s+"
                   r"(?:будинк|будинок|доме|дому|дом\b|хат)")
TOILET_IN = (r"санвузол|санвузл|санузел|санузл|с/в|туалет|\bванн[аоуіиыйяюі]|"
             r"\bванная|\bдушов|\bдуш\b|(?:зручност|удобств)\w*\s+(?:в|у)\s+(?:будинк|доме|хат)")
GAS = r"\bгаз(?!о?блок|обетон|он\b|он[аиу]|ет)|газифік|газифиц"
HEAT = r"опален|отоплен|котел|котла|котлом|котёл|тепла\s+підлог|теплый\s+пол|теплі\s+підлог"
WATER = (r"\bвод(?:а|и|ы|у|ою|ой|опровід|опровод|опостач|оснабж)\b|водопровід|водопровод|"
         r"свердловин|скважин|колодяз|колодец|колодц|криниц")
LIGHT = (r"\bсвітло\b|\bсвет\b|(?<=без )світла|(?<=без )света|\bсвітла(?=\s+(?:немає|нема|нет|не\b))|"
         r"\bсвета(?=\s+(?:нет|не\b))|електр|электр")
DOCS = (r"документ|право\s+власн|право\s+собствен|кадастр|приватизован|приватизирован|"
        r"витяг|выписк|техпаспорт|технічн\w*\s+паспорт|свідоцтв|свидетельств")

EXTRAS_2 = [
    ("Канализация/септик", r"каналізац|канализац|септик|вигрібн|выгребн"),
    ("Жилой/зимний", r"зимов|зимн|утеплен|утеплений|утеплена|житлов|жилой|жилом|"
                     r"заїжджай|заїхати\s+і\s+жити|заходь\s+і\s+жив|можна\s+жити|можно\s+жить|"
                     r"заезжай|заехать\s+и\s+жить"),
]
EXTRAS_1 = [
    ("Бойлер", r"бойлер|водонагрів|водонагрев"),
    ("3 фазы", r"3\s*-?\s*х?\s*фаз|три\s+фаз|380\s*в"),
    ("Асфальт", r"асфальт"),
    ("Свежий ремонт", r"(?:свіж|нов|свеж|сучасн|современ|євро|евро)\w*\s+ремонт|"
                      r"після\s+ремонт|после\s+ремонт|відремонтован|отремонтирован"),
    ("Мебель/техника", r"меблі|мебел|побутов\w*\s+техні|бытов\w*\s+техник|з\s+технікою|с\s+техникой"),
]
REPAIR = (r"(?:потребує|потребуе|требует|потрібен|нужен|під|под)\s+"
          r"(?:косметичн\w*\s+|частков\w*\s+|частичн\w*\s+|невелик\w*\s+|небольш\w*\s+)?ремонт")

BRICK = r"цегл|кирпич"
CLADDING = (r"(?:обкладен|обкладн|облицьован|облицован|обложен|обшит)\w*\s+(?:\w+\s+)?(?:цегл|кирпич)|"
            r"(?:цегляній|кирпичной)\s+(?:сорочц|рубашк)|(?:цегляна|кирпичная)\s+облиц")
CLAY = r"саман|глинян|глинобит|глиноб|мазанк|лампач|турлук"
BLOCK = r"газоблок|піноблок|пеноблок|газобетон|пінобетон|пенобетон"
OTHER_WALLS = [("Шлакоблок", r"шлакоблок|шлакобетон"),
               ("Дерево/каркас", r"дерев'ян|деревян|\bбрус|зруб|сруб|каркасн")]

FOUND_GOOD = (r"(?:бетонн|стрічков|ленточн|монолітн|монолитн|залит)\w*\s+(?:\w+\s+)?фундамент|"
              r"фундамент\w*\s+(?:\w+\s+)?(?:бетонн|стрічков|ленточн|монолітн|монолитн|залит)")
FOUND_CELLAR = r"цокол|підвал|подвал"
FOUND_BAD = (r"тріщин|трещин|просів|просел|\bосів|\bосел\b|"
             r"фундамент\w*\s+(?:\w+\s+)?(?:потребує|требует)")

DACHA = r"\bдач[аіуеиы]\b|дачн|садівниц|садоводств|садов\w*\s+будин|садов\w*\s+дом"
LAND_HOME = r"житлов\w*\s+будин|жилого\s+дома|будівництва\s+(?:та|і)\s+обслуговування|ИЖС|ижс"

NEG_BEFORE = r"(?:без|немає|нема|нет|відсутн\w*|отсутств\w*)\s+(?:\w+\s+)?"
NEG_AFTER = (r"\w*\s+(?:\w+\s+)?(?:немає|нема\b|нет\b|відсутн|отсутств|не\s+підвед|не\s+подвед|"
             r"не\s+підключ|не\s+подключ|не\s+провед)")

Q = {
    "ru": {
        "hello": "Добрый день! Интересует ваш дом. Подскажите, пожалуйста:",
        "toilet": "есть ли санузел (туалет, ванна/душ) в доме?",
        "gas": "есть ли газ и чем отапливается дом?",
        "water": "есть ли вода (водопровод, скважина, колодец)?",
        "light": "подключено ли электричество?",
        "walls": "из какого материала стены?",
        "walls_clad": "из какого материала стены под облицовкой?",
        "found": "какой фундамент и в каком он состоянии?",
        "docs": "в порядке ли документы на дом и землю?",
        "land": "какое целевое назначение земли?",
    },
    "uk": {
        "hello": "Добрий день! Цікавить ваш будинок. Підкажіть, будь ласка:",
        "toilet": "чи є санвузол (туалет, ванна/душ) у будинку?",
        "gas": "чи є газ і чим опалюється будинок?",
        "water": "чи є вода (водопровід, свердловина, криниця)?",
        "light": "чи підключене світло?",
        "walls": "з якого матеріалу стіни?",
        "walls_clad": "з якого матеріалу стіни під облицюванням?",
        "found": "який фундамент і в якому він стані?",
        "docs": "чи в порядку документи на будинок і землю?",
        "land": "яке цільове призначення землі?",
    },
}


def norm(text):
    t = (text or "").lower().replace("ё", "е")
    for ch in "’ʼ`´‘":
        t = t.replace(ch, "'")
    return t


def found(t, pat):
    return re.search(pat, t) is not None


# --- Разбор фразы вокруг слова (газ, вода, свет...) -------------------------
_NEG = re.compile(r"^(?:немає|нема|нема[єе]|нет|нету|відсутн\w*|отсутств\w*|ні|нi|ани|ані)$")
_NEG_LEFT = re.compile(r"^(?:без|немає|нема|нет|нету|відсутн\w*|отсутств\w*|ні|нi|ані|ни)$")
_POS = re.compile(r"^(?:є|есть|присутн\w*|наявн\w*|заведен\w*|підведен\w*|подведен\w*|підключен\w*|"
                  r"подключен\w*|проведен\w*|наявності)$")
_NOUN_FORM = re.compile(r"(?:ння|ние|ния)$")      # підключення, проведение — не «есть»
_NEAR = re.compile(r"^(?:вулиц\w*|улиц\w*|поруч|поряд|рядом|біля|возле|около|вздовж|вдоль|межі|колонк\w*|колонц\w*|"
                   r"можливість|возможность|можна|можно|перспектив\w*|недалеко|неподалік)$")
_UTIL = re.compile(r"^(?:газ\w*|вод\w*|світл\w*|свет\w*|електр\w*|электр\w*|каналізац\w*|канализац\w*|опален\w*|"
                   r"отоплен\w*|інтернет\w*|интернет\w*|комунікац\w*|коммуникац\w*|зручност\w*|удобств\w*|"
                   r"свердловин\w*|скважин\w*|криниц\w*|колодяз\w*|колод\w*|септик\w*|центральн\w*|природн\w*|"
                   r"магістральн\w*|питн\w*|гаряч\w*|горяч\w*|холодн\w*|санвуз\w*|сануз\w*|туалет\w*|душ\w*|ванн\w*)$")
_WEAK_NEAR = re.compile(r"^(?:труб\w*|проход\w*)$")
_CONJ = re.compile(r"^(?:і|й|та|и|а|також|ще|або|чи|теж|тоже|ні|ани|ані)$")
_PLACE = re.compile(r"^(?:в|у|во|до|на|будинку|будинок|будинок|доме|дом|дому|хаті|хату|хата|всередині|внутри|"
                    r"ділянці|участке|самому|самом|самій)$")
_TOK = re.compile(r"\w+(?:'\w+)?|[,:/\-–—]")


def _scan(tokens, left):
    """Идёт от слова влево/вправо по фразе. Возвращает 'neg' / 'pos' / 'near' / None."""
    own = False
    crossed = False      # прошли запятую
    util_after = False   # после запятой был ещё один пункт списка («немає газу, води»)
    unknown = 0
    weak = False
    for i, tok in enumerate(tokens[:9]):
        if tok in (",", "/"):
            if own:
                return "near" if weak else None
            crossed = True
            continue
        if tok in (":", "-", "–", "—"):
            continue
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if left:
            if _NEG_LEFT.match(tok):
                if crossed and not util_after:
                    return None          # «газ відсутній, вода…» — «відсутній» про газ, не про воду
                return "neg"
            if _POS.match(tok) and not _NOUN_FORM.search(tok):
                if nxt == "не":
                    return None if crossed and not util_after else "neg"
                return None if crossed else "pos"
            if _NEAR.match(tok):
                if crossed or (tok.startswith("колонк") and nxt.startswith("газов")):
                    return None
                return "near"
        else:
            neg_here = _NEG.match(tok) or (tok == "не" and (_POS.match(nxt) or nxt.startswith(
                ("підвед", "подвед", "підключ", "подключ", "провед", "завед", "має", "имее", "буде"))))
            if neg_here:
                return None if crossed and not util_after else "neg"
            if _POS.match(tok) and not _NOUN_FORM.search(tok):
                return None if crossed else "pos"
            if _NEAR.match(tok):
                return None if crossed else "near"
        if _WEAK_NEAR.match(tok) and not crossed:
            weak = True
            continue
        if _CONJ.match(tok):
            continue
        if _UTIL.match(tok):
            if crossed:
                util_after = True
            continue
        if _PLACE.match(tok):
            own = True
            continue
        own = True
        unknown += 1
        if unknown > 2:
            return "near" if weak else None
    return "near" if weak else None


def status(t, pat):
    """1 = есть, -1 = явно нет, 2 = только рядом/по улице (в дом не заведено), 0 = не упомянуто"""
    neg = near = pos_explicit = pos_plain = 0
    for m in re.finditer(pat, t):
        start = max(t.rfind(ch, 0, m.start()) for ch in ".!?;\n") + 1
        ends = [e for e in (t.find(ch, m.end()) for ch in ".!?;\n") if e != -1]
        end = min(ends) if ends else len(t)
        word_tail = re.match(r"\w*", t[m.end():end]).group(0)
        if (m.group(0) + word_tail).startswith("газов") and re.match(
                r"\s*(?:котел|котла|котлом|котёл|плит|колонк|опален|отоплен|конвектор|лічильник|счетчик)",
                t[m.end() + len(word_tail):]):
            pos_plain += 1          # газовий котел, газова плита — газ есть
            continue
        left = _TOK.findall(t[start:m.start()])[::-1]
        right = _TOK.findall(t[m.end() + len(word_tail):end])
        r_res, l_res = _scan(right, False), _scan(left, True)
        res = next((x for x in ("neg", "pos", "near") if x in (r_res, l_res)), None)
        if res == "neg":
            neg += 1
        elif res == "near":
            near += 1
        elif res == "pos":
            pos_explicit += 1
        else:
            pos_plain += 1
    if neg and pos_explicit:
        return 0            # противоречие — пусть будет «уточнить»
    if neg:
        return -1
    if pos_explicit:
        return 1
    if near:
        return 2
    return 1 if pos_plain else 0


PARTIAL_UNFINISHED = (r"(?:другий|второй|2-?й|верхній|верхний)\s+(?:поверх|этаж)\s+(?:\w+\s+)?(?:недобуд|недостро)\w*|"
                      r"(?:мансард|горищ|чердак)\w*\s+(?:\w+\s+)?(?:недобуд|недостро)\w*|"
                      r"(?:недобуд|недостро)\w*\s+(?:\w+\s+)?(?:другий|второй|верхній|верхний|мансард|горищ)\w*"
                      r"(?:\s+(?:поверх|этаж))?")
TAG_SHELL = r"ремонт:\s*під\s+чистову\s+обробку"


def analyze(text):
    t = norm(text)
    lang = getattr(config, "QUESTION_LANG", "ru")
    q = Q.get(lang, Q["ru"])
    r = {"hide": None, "score": 0, "marks": [], "extras": [], "walls": "", "found": "",
         "notes": [], "questions": []}

    soft = []
    if found(t, PARTIAL_UNFINISHED):
        t = re.sub(PARTIAL_UNFINISHED, " частково ", t)
        soft.append(("🚧 Часть дома не достроена (этаж/мансарда)", -1))
    if found(t, TAG_SHELL):
        t = re.sub(TAG_SHELL, "ремонт: тег", t)
        soft.append(("🏷️ В тегах OLX «под чистовую отделку» — проверьте по фото, жилой ли дом", -1))

    for label, pat in HIDE:
        if found(t, pat):
            r["hide"] = label
            return r
    for note, pts in soft:
        r["notes"].append(note)
        r["score"] += pts

    title = t.split("\n", 1)[0]
    if found(title, r"частин\w*\s+будин|часть\s+дома|частк\w*\s+будин|\bдол[яюі]\b"):
        r["hide"] = "часть дома"
        return r
    if found(title, RENT_TITLE) or found(t, RENT_TEXT):
        r["hide"] = "аренда"
        return r

    def mark(label, st, weight, qkey):
        if st == 1:
            r["score"] += weight
            r["marks"].append("✅ " + label)
        elif st == -1:
            r["marks"].append("✖️ " + label)
            if qkey:
                r["questions"].append(q[qkey])
        elif st == 2:
            r["marks"].append("🟠 " + label + " (рядом, не в доме)")
        else:
            r["marks"].append("❓ " + label)
            if qkey:
                r["questions"].append(q[qkey])

    water = status(t, WATER)

    # Санузел
    if found(t, TOILET_IN_HOUSE) and status(t, TOILET_IN_HOUSE) == 1:
        mark("Санузел в доме", 1, 3, None)
    elif found(t, TOILET_OUT):
        r["marks"].append("🚽 Санузел во дворе")
        if water == 1:
            r["score"] -= 1
            r["notes"].append("🟡 Санузел во дворе, но вода есть — можно рассмотреть")
        elif water == -1:
            r["score"] -= 5
            r["notes"].append("🔴 Санузел во дворе и нет воды")
        else:
            r["score"] -= 3
            r["notes"].append("🟠 Санузел во дворе, про воду не написано — уточнить")
    else:
        mark("Санузел в доме", status(t, TOILET_IN), 3, "toilet")

    # Газ / отопление
    gas, heat = status(t, GAS), status(t, HEAT)
    if gas == 1:
        mark("Газ", 1, 3, None)
    elif heat == 1:
        extra = {-1: " (без газа)", 2: " (газ только по улице)"}.get(gas, "")
        mark("Отопление" + extra, 1, 3, None)
    elif gas == 2:
        mark("Газ", 2, 3, "gas")
    else:
        mark("Газ/отопление", -1 if gas == -1 else 0, 3, "gas")

    mark("Вода", water, 3, "water")
    light = status(t, LIGHT)
    if status(t, r"\bсвітла\b|\bсвета\b") == -1:
        light = -1 if light != 1 else 0
    mark("Свет", light, 3, "light")
    mark("Документы", status(t, DOCS), 3, "docs")

    for label, pat in EXTRAS_2:
        if status(t, pat) == 1:
            r["score"] += 2
            r["extras"].append(label)
    for label, pat in EXTRAS_1:
        if status(t, pat) == 1:
            r["score"] += 1
            r["extras"].append(label)

    if found(t, REPAIR):
        r["score"] -= 1
        r["notes"].append("🔧 Нужен ремонт (не капитальный)")

    # Стены
    clay, clad = found(t, CLAY), found(t, CLADDING)
    if clay and clad:
        r["walls"] = "🟤 Саман в кирпичной облицовке"
        r["notes"].append("🟤 Саман в кирпиче: тёплый дом, если сухой — смотрите фундамент и низ стен")
        r["questions"].append(q["walls_clad"])
    elif clay:
        r["score"] -= 2
        r["walls"] = "⚠️ Саман/глина"
    elif clad:
        r["walls"] = "❓ Кирпичная облицовка — уточнить стены"
        r["questions"].append(q["walls_clad"])
    elif found(t, BRICK):
        r["score"] += 3
        r["walls"] = "🧱 Кирпич"
    elif found(t, BLOCK):
        r["score"] += 2
        r["walls"] = "🧱 Газоблок/пеноблок"
    else:
        for label, pat in OTHER_WALLS:
            if found(t, pat):
                r["walls"] = label
                break
        if not r["walls"]:
            r["walls"] = "❓ не указано"
            r["questions"].append(q["walls"])

    # Фундамент
    if found(t, FOUND_BAD):
        r["score"] -= 3
        r["found"] = "⚠️ возможны проблемы"
        r["notes"].append("⚠️ Проверить фундамент (трещины/просадка)")
        r["questions"].append(q["found"])
    elif found(t, FOUND_GOOD):
        r["score"] += 2
        r["found"] = "✅ бетонный/ленточный"
    elif found(t, FOUND_CELLAR):
        r["score"] += 1
        r["found"] = "✅ есть цоколь/подвал"
    else:
        r["found"] = "❓ не указано"
        if q["found"] not in r["questions"]:
            r["questions"].append(q["found"])

    # Дача
    if found(t, DACHA):
        if found(t, LAND_HOME):
            r["notes"].append("🏡 Дача, но земля под жилой дом")
        else:
            r["notes"].append("⚠️ Дача — проверьте назначение земли: "
                              "«для будівництва та обслуговування житлового будинку» = можно прописаться")
            r["questions"].append(q["land"])

    return r


# ---------------------------------------------------------------------------
#  OLX
# ---------------------------------------------------------------------------

OLX_API = "https://www.olx.ua/api/v1/offers/"

# Области OLX: кусок ссылки -> id
REGION_IDS = {"pol": 15, "chk": 12, "kir": 7, "vin": 24, "ko": 25, "zht": 6, "kha": 8}


def api_get(params):
    """Запрос к API OLX (притворяется браузером Chrome). Возвращает (объявления или None, код)."""
    last = None
    for attempt in range(3):
        try:
            resp = cffi.get(OLX_API, params=params, impersonate="chrome", timeout=30,
                            headers={"Accept": "application/json",
                                     "Accept-Language": "uk-UA,uk;q=0.9,ru;q=0.8"})
            if resp.status_code == 200:
                data = resp.json().get("data")
                if isinstance(data, list):
                    return data, 200
                last = "нет данных"
            else:
                last = resp.status_code
        except Exception as e:
            last = type(e).__name__
        time.sleep(5 * (attempt + 1))
    return None, last


def is_sale_price(item):
    """Цена похожа на продажу, а не на аренду."""
    for p in item.get("params") or []:
        if isinstance(p, dict) and p.get("key") == "price" and isinstance(p.get("value"), dict):
            v = p["value"]
            try:
                amount = float(v.get("value") or 0)
            except (TypeError, ValueError):
                return False
            cur = v.get("currency")
            return (cur == "UAH" and amount >= 60000) or (cur in ("USD", "EUR") and amount >= 1500)
    return False


def split_search(entry):
    """("Название", "ссылка", {доп. условия}) -> label, url, opts"""
    return entry[0], entry[1], (entry[2] if len(entry) > 2 and isinstance(entry[2], dict) else {})


def passes(ad, opts):
    """Доп. условия поиска по карте: max_lat/min_lat (север/юг), max_lon/min_lon (восток/запад).
    strict=True — отбрасывать объявления без точки на карте."""
    keys = ("max_lat", "min_lat", "max_lon", "min_lon")
    if not any(k in opts for k in keys):
        return True
    m = ad.get("map") or {}
    try:
        lat, lon = float(m.get("lat")), float(m.get("lon"))
    except (TypeError, ValueError):
        return not opts.get("strict")
    if "max_lat" in opts and lat > opts["max_lat"]:
        return False
    if "min_lat" in opts and lat < opts["min_lat"]:
        return False
    if "max_lon" in opts and lon > opts["max_lon"]:
        return False
    if "min_lon" in opts and lon < opts["min_lon"]:
        return False
    return True


def search_params(url, category_id, opts=None):
    """Переводит ссылку OLX в параметры API."""
    p = urlparse(url)
    slug = [s for s in p.path.split("/") if s][-1]
    region_id = (opts or {}).get("region_id") or REGION_IDS.get(slug)
    if region_id is None:
        raise ValueError(f"неизвестная область «{slug}»")
    params = {"offset": 0, "limit": 50, "category_id": category_id,
              "region_id": region_id, "sort_by": "created_at:desc"}
    for k, v in parse_qsl(p.query):
        if k in ("min_id", "reason", "search[order]", "page"):
            continue
        if k.startswith("search[") and k.endswith("]"):
            params[k[7:-1]] = v
        else:
            params[k] = v
    return params


def detect_category(state):
    """Находит id категории «Продаж будинків» (один раз, потом берёт из памяти)."""
    if getattr(config, "CATEGORY_ID", None):
        return config.CATEGORY_ID
    if state.get("category_id"):
        return state["category_id"]
    counts, examples = {}, {}
    for region_id in REGION_IDS.values():
        items, code = api_get({"query": "продам будинок", "limit": 50, "region_id": region_id})
        if items is None:
            print("Категория: ответ", code)
            return None
        for it in items:
            cat = it.get("category") or {}
            if isinstance(cat, dict) and cat.get("id") and is_sale_price(it):
                counts[cat["id"]] = counts.get(cat["id"], 0) + 1
                examples.setdefault(cat["id"], []).append(it.get("title") or "")
        time.sleep(2)
    if not counts:
        return None
    cid = max(counts, key=counts.get)
    state["category_id"] = cid
    sample = "\n".join("• " + html.escape(t) for t in examples[cid][:3])
    tg_send(f"🔧 Определила категорию «Продажа домов»: id {cid}. Примеры:\n{sample}\n"
            f"Если это не дома на продажу — напишите Claude.")
    return cid


def strip_html(s):
    s = re.sub(r"<br\s*/?>", "\n", s or "", flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return html.unescape(s)


def params_text(params):
    out = []
    for p in params or []:
        if not isinstance(p, dict):
            continue
        val = p.get("value")
        if isinstance(val, dict):
            val = val.get("label") or val.get("value") or val.get("key") or ""
        if not val:
            val = p.get("normalizedValue") or ""
        if p.get("key") == "price":
            continue
        name = p.get("name") or p.get("key") or ""
        if str(p.get("key", "")).startswith("bathroom"):
            name = "Санвузол"
        out.append(f"{name}: {val}")
    return "\n".join(out)


def ad_info(ad):
    price = "цена не указана"
    for p in ad.get("params") or []:
        if isinstance(p, dict) and p.get("key") == "price" and isinstance(p.get("value"), dict):
            v = p["value"]
            price = v.get("label") or f"{v.get('value', '')} {v.get('currency', '')}".strip() or price
    pr = ad.get("price")
    if isinstance(pr, dict):
        rp = pr.get("regularPrice") or {}
        if pr.get("displayValue"):
            price = pr["displayValue"]
        elif isinstance(rp, dict) and rp.get("value"):
            price = f"{rp['value']} {rp.get('currencyCode', '')}".strip()

    loc = ad.get("location") or {}
    city = loc.get("cityName") or (loc.get("city") or {}).get("name") or ""
    region = loc.get("regionName") or (loc.get("region") or {}).get("name") or ""
    place = ", ".join(x for x in (city, region) if x)

    photo_list = []
    for ph in ad.get("photos") or []:
        if isinstance(ph, dict):
            ph = ph.get("link") or ph.get("url") or ""
        if ph:
            photo_list.append(str(ph).replace("{width}", "1000").replace("{height}", "750"))
    photo = photo_list[0] if photo_list else ""

    tags, tag_keys = [], {}
    for p in ad.get("params") or []:
        if not isinstance(p, dict) or p.get("key") == "price":
            continue
        val = p.get("value")
        if isinstance(val, dict):
            val = val.get("label") or val.get("value") or val.get("key") or ""
        name = (p.get("name") or p.get("key") or "").strip()
        if val:
            tags.append((name, str(val)))
            tag_keys[str(p.get("key"))] = str(val)

    url = str(ad.get("url") or "")
    if url.startswith("/"):
        url = "https://www.olx.ua" + url

    price_value, currency = None, ""
    for p in ad.get("params") or []:
        if isinstance(p, dict) and p.get("key") == "price" and isinstance(p.get("value"), dict):
            try:
                price_value = float(p["value"].get("value"))
            except (TypeError, ValueError):
                price_value = None
            currency = p["value"].get("currency") or ""

    title = str(ad.get("title") or "")
    description = strip_html(ad.get("description")).strip()
    description = re.sub(r"\n{3,}", "\n\n", description)
    text = "\n".join([title, description, params_text(ad.get("params"))])
    return {"id": str(ad.get("id")), "title": title, "price": price, "place": place,
            "photo": photo, "photos": photo_list, "tags": tags, "tag_keys": tag_keys,
            "description": description, "price_value": price_value, "currency": currency,
            "created": ad.get("created_time") or "",
            "url": url, "text": text}


# ---------------------------------------------------------------------------
#  Telegram
# ---------------------------------------------------------------------------

def tg_send(text, photo=None, url=None, ad_id=None):
    payload = {"chat_id": TG_CHAT, "text": text[:4000], "parse_mode": "HTML",
               "link_preview_options": {"is_disabled": True}}
    if photo:
        payload["link_preview_options"] = {"url": photo, "prefer_large_media": True,
                                           "show_above_text": True}
    rows = []
    if url:
        rows.append([{"text": "Открыть на OLX", "url": url}])
    if ad_id:
        rows.append([{"text": "⭐ Нравится", "callback_data": f"f:{ad_id}"}])
        rows.append([{"text": "👎 Не нравится", "callback_data": f"h:{ad_id}"},
                     {"text": "⚠️ Ошибка бота", "callback_data": f"e:{ad_id}"}])
    if rows:
        payload["reply_markup"] = {"inline_keyboard": rows}
    api = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    for _ in range(3):
        try:
            resp = requests.post(api, json=payload, timeout=30)
        except requests.RequestException:
            time.sleep(3)
            continue
        if resp.ok:
            return True
        if resp.status_code == 429:
            wait = resp.json().get("parameters", {}).get("retry_after", 5)
            time.sleep(int(wait) + 1)
            continue
        print("Telegram error:", resp.status_code, resp.text[:300])
        if photo:
            payload["link_preview_options"] = {"is_disabled": True}
            photo = None
            continue
        return False
    return False


def tg_api(method, payload):
    try:
        resp = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/{method}", json=payload, timeout=30)
        return resp.json()
    except (requests.RequestException, ValueError):
        return None


def process_buttons(state):
    """Обрабатывает нажатия «Скрыть» и «Ошибка бота»."""
    state.setdefault("hidden", [])
    state.setdefault("sent", {})
    # Берём ВСЕ неподтверждённые нажатия (без offset): так номера Telegram не важны,
    # даже если он их перенумерует. Повторы отсекаем по списку уже обработанных.
    upd = tg_api("getUpdates", {"timeout": 0, "limit": 100,
                                "allowed_updates": ["callback_query", "message"]})
    if not upd or not upd.get("ok"):
        why = (upd or {}).get("description") or "нет ответа"
        print("Telegram getUpdates: ошибка —", why)
        today = date.today().isoformat()
        if state.setdefault("errors", {}).get("getUpdates") != today:
            tg_send("⚠️ Бот не может получить нажатия кнопок: " + html.escape(str(why)) +
                    ". Напишите Claude.")
            state["errors"]["getUpdates"] = today
        return False
    results = upd.get("result", [])
    done = state.setdefault("done_updates", [])
    done_set = set(done)
    print(f"Нажатий/команд от Telegram: {len(results)}")
    hidden = set(state["hidden"])
    want_best = False
    for u in results:
        uid = u.get("update_id")
        if uid in done_set:
            continue
        done.append(uid)
        done_set.add(uid)
        m = u.get("message") or {}
        if str((m.get("from") or {}).get("id")) == TG_CHAT:
            cmd = (m.get("text") or "").strip().lower()
            if cmd in (BEST_BUTTON.lower(), "/best"):
                want_best = True
            elif cmd in (FAV_BUTTON.lower(), "/fav"):
                send_favorites(state)
            elif cmd in (DIGEST_BUTTON.lower(), "/digest", "сводка"):
                state["want_digest"] = True
            continue
        cq = u.get("callback_query")
        if not cq or str((cq.get("from") or {}).get("id")) != TG_CHAT:
            continue
        action, _, ad_id = (cq.get("data") or "").partition(":")
        if action == "f" and ad_id:
            add_favorite(state, ad_id, cq)
            continue
        if action == "x":
            tg_api("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Уже в избранном"})
            continue
        if action not in ("h", "e") or not ad_id:
            continue
        state.setdefault("favorites", {}).pop(ad_id, None)
        if ad_id not in hidden:
            state["hidden"].append(ad_id)
            hidden.add(ad_id)
        info = state["sent"].get(ad_id, {})
        if action == "h":
            new_file = not os.path.exists("archive.csv")
            with open("archive.csv", "a", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                if new_file:
                    w.writerow(["Дата", "Заголовок", "Цена", "Место", "Баллы", "Ссылка", "Пометки"])
                w.writerow([date.today().isoformat(), info.get("title", ""), info.get("price", ""),
                            info.get("place", ""), info.get("score", ""),
                            info.get("url", "id " + ad_id), info.get("marks", "")])
        if action == "e":
            with open("errors.txt", "a", encoding="utf-8") as f:
                f.write(f"\n===== {date.today().isoformat()} =====\n"
                        f"{info.get('url', 'id ' + ad_id)}\n"
                        f"Бот показал: {info.get('marks', '')}\n"
                        f"Текст объявления:\n{info.get('text', '')}\n")
        tg_api("answerCallbackQuery", {"callback_query_id": cq["id"],
                                       "text": "В архиве" if action == "h" else "Записано в errors.txt"})
        msg = cq.get("message") or {}
        to_delete = list(info.get("album") or [])
        if msg.get("message_id"):
            to_delete.append(msg["message_id"])
        if to_delete:
            tg_api("deleteMessages", {"chat_id": TG_CHAT, "message_ids": to_delete[:100]})
        print(("Не нравится: " if action == "h" else "Ошибка: ") + ad_id)
    state["hidden"] = state["hidden"][-SEEN_LIMIT:]
    state["done_updates"] = done[-2000:]
    if results:
        # подтверждаем Telegram, что всё забрали
        tg_api("getUpdates", {"offset": max(u["update_id"] for u in results) + 1, "timeout": 0, "limit": 1})
    return want_best


FAV_BUTTON = "⭐ Избранное"
DIGEST_BUTTON = "📋 Сводка"
KEYBOARD = {"keyboard": [[{"text": "🏆 Лучшие"}, {"text": FAV_BUTTON}], [{"text": DIGEST_BUTTON}]],
            "resize_keyboard": True, "is_persistent": True}


def add_favorite(state, ad_id, cq):
    info = state.setdefault("sent", {}).get(ad_id, {})
    favs = state.setdefault("favorites", {})
    if ad_id not in favs:
        favs[ad_id] = {"date": date.today().isoformat(), "title": info.get("title", ""),
                       "price": info.get("price", ""), "place": info.get("place", ""),
                       "score": info.get("score", ""), "url": info.get("url", "")}
        new_file = not os.path.exists("favorites.csv")
        with open("favorites.csv", "a", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            if new_file:
                w.writerow(["Дата", "Заголовок", "Цена", "Место", "Баллы", "Ссылка", "Пометки"])
            w.writerow([date.today().isoformat(), info.get("title", ""), info.get("price", ""),
                        info.get("place", ""), info.get("score", ""),
                        info.get("url", "id " + ad_id), info.get("marks", "")])
    tg_api("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Добавлено в избранное"})
    msg = cq.get("message") or {}
    if msg.get("message_id"):
        rows = []
        if info.get("url"):
            rows.append([{"text": "Открыть на OLX", "url": info["url"]}])
        rows.append([{"text": "⭐ В избранном", "callback_data": "x:"}])
        rows.append([{"text": "👎 Не нравится", "callback_data": f"h:{ad_id}"},
                     {"text": "⚠️ Ошибка бота", "callback_data": f"e:{ad_id}"}])
        tg_api("editMessageReplyMarkup", {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"],
                                          "reply_markup": {"inline_keyboard": rows}})
    print("Нравится: " + ad_id)


def send_favorites(state):
    favs = state.get("favorites", {})
    if not favs:
        tg_api("sendMessage", {"chat_id": TG_CHAT, "reply_markup": KEYBOARD,
                               "text": "⭐ В избранном пока пусто."})
        return
    lines = [f"⭐ <b>Избранное ({len(favs)})</b>"]
    for i, (ad_id, f) in enumerate(favs.items(), 1):
        title = html.escape(f.get("title") or f"объявление {ad_id}")
        link = f'<a href="{html.escape(f["url"])}">{title}</a>' if f.get("url") else title
        extra = " · ".join(x for x in (f.get("price"), f.get("place")) if x)
        lines.append(f"{i}. {link}" + (f" — {html.escape(extra)}" if extra else ""))
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) > 3800:
            tg_api("sendMessage", {"chat_id": TG_CHAT, "text": chunk, "parse_mode": "HTML",
                                   "link_preview_options": {"is_disabled": True}, "reply_markup": KEYBOARD})
            chunk = ""
        chunk += line + "\n"
    tg_api("sendMessage", {"chat_id": TG_CHAT, "text": chunk, "parse_mode": "HTML",
                           "link_preview_options": {"is_disabled": True}, "reply_markup": KEYBOARD})


def tg_album(photos):
    """Отправляет все фото альбомами по 10. Возвращает id сообщений."""
    ids = []
    for i in range(0, len(photos), 10):
        chunk = photos[i:i + 10]
        if len(chunk) == 1:
            r = tg_api("sendPhoto", {"chat_id": TG_CHAT, "photo": chunk[0],
                                     "disable_notification": True})
            if r and r.get("ok"):
                ids.append(r["result"]["message_id"])
        else:
            for _ in range(3):
                r = tg_api("sendMediaGroup", {"chat_id": TG_CHAT, "disable_notification": True,
                                              "media": [{"type": "photo", "media": p} for p in chunk]})
                if r and r.get("ok"):
                    ids += [m["message_id"] for m in r["result"]]
                    break
                retry = ((r or {}).get("parameters") or {}).get("retry_after")
                if retry:
                    time.sleep(int(retry) + 1)
                    continue
                print("Альбом не отправился:", (r or {}).get("description"))
                break
        time.sleep(1.5)
    return ids


def tg_card(text, url, ad_id):
    rows = []
    if url:
        rows.append([{"text": "Открыть на OLX", "url": url}])
    rows.append([{"text": "⭐ Нравится", "callback_data": f"f:{ad_id}"}])
    rows.append([{"text": "👎 Не нравится", "callback_data": f"h:{ad_id}"},
                 {"text": "⚠️ Ошибка бота", "callback_data": f"e:{ad_id}"}])
    payload = {"chat_id": TG_CHAT, "text": text, "parse_mode": "HTML",
               "link_preview_options": {"is_disabled": True},
               "reply_markup": {"inline_keyboard": rows}}
    for _ in range(3):
        r = tg_api("sendMessage", payload)
        if r and r.get("ok"):
            return r["result"]["message_id"]
        retry = ((r or {}).get("parameters") or {}).get("retry_after")
        if retry:
            time.sleep(int(retry) + 1)
            continue
        print("Telegram error:", (r or {}).get("description"))
        # запасной вариант: без оформления
        payload.pop("parse_mode", None)
        payload["text"] = re.sub(r"<[^>]+>", "", text)[:4000]
    return None


def send_card(state, item, a):
    info = item["info"]
    ai = AI_CACHE.get(info["id"])
    album = tg_album((info.get("photos") or [])[:getattr(config, "PHOTOS", 5)])
    msg_id = tg_card(card(info, item["labels"], a, ai=ai), info["url"], info["id"])
    sent = state.setdefault("sent", {})
    sent[info["id"]] = {"url": info["url"], "text": info["text"][:2000], "title": info["title"],
                        "price": info["price"], "place": info["place"], "score": a["score"],
                        "marks": " | ".join(a["marks"] + [a["walls"], a["found"]]),
                        "album": album, "card": msg_id}
    for old in list(sent)[:-300]:
        del sent[old]
    shown = state.setdefault("shown", [])
    if info["id"] not in shown:
        shown.append(info["id"])
    state["shown"] = shown[-SEEN_LIMIT:]


AI_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
_ai_off = False


def rule_summary(a, info=None):
    """Бесплатное саммари: короткий текст из найденных признаков и тегов OLX."""
    tk = (info or {}).get("tag_keys") or {}
    good = [m[2:].strip() for m in a["marks"] if m.startswith("✅")]
    missing = [m[2:].strip() for m in a["marks"] if m.startswith("❓")]
    bad = [m[2:].strip() for m in a["marks"] if m.startswith("✖️")]
    near = [m[2:].replace(" (рядом, не в доме)", "").strip() for m in a["marks"] if m.startswith("🟠")]

    walls = re.sub(r"^[^\w]+", "", a["walls"] or "").strip()
    first = []
    if walls and "не указано" not in walls and "уточнить" not in walls:
        first.append(walls)
    else:
        first.append("Дом")
    if tk.get("total_area"):
        first.append(tk["total_area"])
    if tk.get("number_of_rooms"):
        first.append(f"{tk['number_of_rooms']} комн.")
    if tk.get("land_area"):
        first.append("участок " + tk["land_area"])
    parts = [", ".join(first)]

    if any("Санузел во дворе" in m for m in a["marks"]):
        bad.insert(0, "санузел в доме (он во дворе)")
    if good:
        parts.append("Есть: " + ", ".join(x.lower() for x in good))
    if a["extras"]:
        parts.append("Плюсы: " + ", ".join(x.lower() for x in a["extras"]))
    if bad:
        parts.append("Нет: " + ", ".join(x.lower() for x in bad))
    if near:
        parts.append("Только рядом/по улице: " + ", ".join(x.lower() for x in near))
    if missing:
        parts.append("Не указано: " + ", ".join(x.lower() for x in missing))
    if tk.get("repair"):
        parts.append("Состояние по OLX: " + tk["repair"].lower())
    return ". ".join(parts) + "."


AI_CACHE = {}          # id объявления -> результат разбора (кешируется в каталоге)
_ai_used_this_run = 0


AI_PROMPT = """Ты помогаешь семье выбрать дом в Украине. Им нужен дом, куда можно сразу заехать и жить:
санузел (туалет) В доме, ванна или душ, вода заведена в дом, газ или нормальное отопление, свет,
документы, крепкие стены и фундамент. Косметический ремонт допустим.

Ниже — объявление (текст) и фото из него. Изучи И текст, И фото. Ничего не придумывай:
если на фото и в тексте чего-то не видно — ставь "unknown". Отвечай по-русски.

Верни ТОЛЬКО JSON такого вида, без markdown:
{
 "summary": "2–4 коротких предложения: что за дом и что важно для такой семьи; указывай источник — (текст), (фото) или (текст+фото)",
 "toilet_inside": "yes|no|unknown",
 "bath_or_shower": "yes|no|unknown",
 "water_inside": "yes|no|unknown",
 "gas": "inside|street|no|unknown",
 "outdoor_toilet": "yes|no|unknown",
 "condition": "good|livable|needs_repair|poor|unknown",
 "photo_found": ["что важного видно на фото, коротко: «ванная с плиткой», «газовый котёл», «будка-туалет во дворе»"],
 "contradictions": ["где текст и фото противоречат друг другу"],
 "warnings": ["тревожное: трещины, сырость, плесень, провалы крыши, развалины"]
}"""


def _ai_month_cost(state):
    return state.setdefault("ai_usage", {}).get(date.today().strftime("%Y-%m"), 0.0)


def _ai_warn(state, text):
    today = date.today().isoformat()
    if state.setdefault("errors", {}).get("ai") != today:
        tg_send("⚠️ " + text)
        state["errors"]["ai"] = today


def _fetch_photo(url):
    small = re.sub(r";s=\d+x\d+", ";s=640x480", url)
    try:
        resp = cffi.get(small, impersonate="chrome", timeout=20)
        ctype = (resp.headers.get("content-type") or "").split(";")[0].strip()
        if resp.status_code == 200 and ctype in ("image/jpeg", "image/png", "image/webp", "image/gif") \
                and len(resp.content) < 3_000_000:
            import base64
            return {"type": "image", "source": {"type": "base64", "media_type": ctype,
                                                "data": base64.b64encode(resp.content).decode()}}
    except Exception as e:
        print("Фото не скачалось:", type(e).__name__)
    return None


def ai_review(info, state, force=False):
    """Разбор текста и фото Claude. Возвращает dict или None (нет ключа / лимит / ошибка)."""
    global _ai_off, _ai_used_this_run
    if info["id"] in AI_CACHE:
        return AI_CACHE[info["id"]]
    if not AI_KEY or _ai_off:
        return None
    if _ai_used_this_run >= getattr(config, "AI_MAX_PER_RUN", 25) and not force:
        return None
    if _ai_month_cost(state) >= getattr(config, "AI_MONTH_LIMIT_USD", 4.0):
        if _ai_used_this_run == 0:
            print("Лимит на Claude в этом месяце исчерпан")
        _ai_off = True
        return None
    _ai_used_this_run += 1
    content = []
    for url in (info.get("photos") or [])[:getattr(config, "AI_PHOTOS", 8)]:
        img = _fetch_photo(url)
        if img:
            content.append(img)
    tags = "\n".join(f"{n}: {v}" for n, v in info.get("tags", []))
    content.append({"type": "text", "text":
                    f"{AI_PROMPT}\n\nФото приложено: {len(content)}.\n"
                    f"Заголовок: {info['title']}\nЦена: {info['price']}\nМесто: {info['place']}\n"
                    f"Параметры OLX:\n{tags}\n\nОписание:\n{(info.get('description') or '')[:4000]}"})
    try:
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": AI_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": getattr(config, "AI_MODEL", "claude-haiku-5-5"), "max_tokens": 800,
                  "messages": [{"role": "user", "content": content}]},
            timeout=90)
    except requests.RequestException as e:
        print("Claude API:", type(e).__name__)
        return None
    if resp.status_code != 200:
        print("Claude API:", resp.status_code, resp.text[:300])
        if resp.status_code in (400, 401, 402, 403, 404):
            _ai_off = True
            _ai_warn(state, f"Claude не отвечает (код {resp.status_code}): возможно, закончился баланс "
                            f"или неверный ключ. Бот работает дальше без разбора фото.")
        elif resp.status_code == 429:
            _ai_off = True
        return None
    try:
        data = resp.json()
        u = data.get("usage") or {}
        cost = (u.get("input_tokens", 0) * getattr(config, "AI_PRICE_IN", 0.10)
                + u.get("output_tokens", 0) * getattr(config, "AI_PRICE_OUT", 0.50)) / 1_000_000
        month = date.today().strftime("%Y-%m")
        state["ai_usage"][month] = round(state["ai_usage"].get(month, 0.0) + cost, 5)
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        res = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except (ValueError, KeyError) as e:
        print("Claude: не разобрал ответ", type(e).__name__)
        return None
    res = {k: res.get(k) for k in ("summary", "toilet_inside", "bath_or_shower", "water_inside", "gas",
                                   "outdoor_toilet", "condition", "photo_found", "contradictions", "warnings")}
    for k in ("photo_found", "contradictions", "warnings"):
        res[k] = [str(x)[:160] for x in (res.get(k) or []) if x][:6]
    res["summary"] = str(res.get("summary") or "")[:700]
    res["photos_used"] = sum(1 for c in content if c["type"] == "image")
    AI_CACHE[info["id"]] = res
    return res


def ai_delta(a, ai):
    """Сколько баллов добавить/снять по разбору Claude."""
    if not ai:
        return 0
    marks = " ".join(a["marks"])
    d = 0
    if ai.get("toilet_inside") == "yes":
        d += 1 if "✅ Санузел в доме" in marks else 3
    elif ai.get("toilet_inside") == "no" or ai.get("outdoor_toilet") == "yes":
        d -= 2 if "✅ Санузел в доме" in marks else 0
    if ai.get("bath_or_shower") == "yes":
        d += 2
    if ai.get("water_inside") == "yes":
        d += 1 if "✅ Вода" in marks else 2
    if ai.get("gas") == "inside" and "✅ Газ" not in marks:
        d += 1
    d += {"good": 2, "livable": 1, "needs_repair": -1, "poor": -3}.get(ai.get("condition"), 0)
    d -= min(3, len(ai.get("contradictions") or []))
    return max(-6, min(8, d))


def with_ai(a, ai):
    """Копия разбора с учётом Claude: баллы, пометки."""
    if not ai:
        return a
    b = dict(a, notes=list(a["notes"]))
    b["base_score"] = a["score"]
    b["score"] = a["score"] + ai_delta(a, ai)
    for c in ai.get("contradictions") or []:
        b["notes"].append("⚠️ Расходится текст и фото: " + c)
    for w in ai.get("warnings") or []:
        b["notes"].append("⚠️ " + w)
    return b


def card(info, labels, a, summary=None, ai=None):
    e = html.escape
    hot = a["score"] >= config.HOT_SCORE
    if ai and ai.get("summary"):
        summary = ai["summary"]
    head = [
        ("🔥 " if hot else "🏠 ") + f"<b>{e(info['title'])}</b>",
        f"💰 {e(info['price'])}" + (f"  ·  📍 {e(info['place'])}" if info["place"] else ""),
        f"<b>Баллы: {a['score']}</b>  ·  🔎 {e(' + '.join(labels))}",
        "",
        (f"📷📝 <b>Кратко</b> (Claude, текст + {ai.get('photos_used', 0)} фото): " if ai and ai.get("summary")
         else "📝 <b>Кратко:</b> ") + e(summary or rule_summary(a, info)),
        "",
        "   ".join(a["marks"]),
    ]
    if a["extras"]:
        head.append("➕ " + e(", ".join(a["extras"])))
    head.append(f"Стены: {e(a['walls'])}  ·  🏗️ Фундамент: {e(a['found'])}")
    for n in a["notes"]:
        head.append(e(n))
    if ai and ai.get("photo_found"):
        head.append("📷 <b>На фото:</b> " + e("; ".join(ai["photo_found"])))
    if info.get("tags"):
        head += ["", "🏷️ <b>Теги OLX:</b>"] + [f"• {e(n)}: {e(v)}" for n, v in info["tags"]]
    out = "\n".join(head)

    desc = info.get("description") or ""
    if desc:
        room = 3900 - len(re.sub(r"<[^>]+>", "", out)) - 60
        if room > 200:
            short = desc if len(desc) <= room else desc[:room].rsplit(" ", 1)[0] + "…"
            out += "\n\n📄 <b>Описание</b> (нажмите, чтобы раскрыть):\n" \
                   f"<blockquote expandable>{e(short)}</blockquote>"
    return out


# ---------------------------------------------------------------------------
#  Запуск
# ---------------------------------------------------------------------------

def load_state():
    if not os.path.exists(STATE_FILE):
        return None
    with open(STATE_FILE, encoding="utf-8") as f:
        return json.load(f)


def save_state(state):
    state["seen"] = state["seen"][-SEEN_LIMIT:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)


BEST_BUTTON = "🏆 Лучшие"
BEST_CACHE = "best_cache.json"


def collect_period(category_id, days):
    """Все объявления за период по всем поискам (с кэшем на 6 часов)."""
    if os.path.exists(BEST_CACHE):
        try:
            with open(BEST_CACHE, encoding="utf-8") as f:
                cache = json.load(f)
            if cache.get("days") == days and cache.get("searches") == repr(config.SEARCHES) \
                    and time.time() - cache.get("ts", 0) < 6 * 3600:
                print("Беру объявления из кэша")
                return cache["items"]
        except (ValueError, OSError):
            pass
    items, cutoff = {}, None
    for entry in config.SEARCHES:
        label, url, opts = split_search(entry)
        try:
            params = search_params(url, category_id, opts)
        except ValueError:
            continue
        offset = 0
        while offset < 1000:
            params["offset"] = offset
            ads, code = api_get(params)
            if not ads:
                if ads is None:
                    print(f"[{label}] ошибка: {code}")
                break
            too_old = False
            for ad in ads:
                try:
                    created = datetime.fromisoformat(ad.get("created_time"))
                except (TypeError, ValueError):
                    continue
                if cutoff is None:
                    cutoff = datetime.now(created.tzinfo) - timedelta(days=days)
                if created < cutoff:
                    too_old = True
                    continue
                if not passes(ad, opts):
                    continue
                info = ad_info(ad)
                if info["id"] in items:
                    if label not in items[info["id"]]["labels"]:
                        items[info["id"]]["labels"].append(label)
                else:
                    items[info["id"]] = {"info": info, "labels": [label],
                                         "created": ad.get("created_time")}
            print(f"[{label}] страница {offset // 50 + 1}: {len(ads)}")
            if too_old or len(ads) < 50:
                break
            offset += 50
            time.sleep(random.uniform(1.5, 3))
        time.sleep(2)
    with open(BEST_CACHE, "w", encoding="utf-8") as f:
        json.dump({"days": days, "ts": time.time(), "searches": repr(config.SEARCHES),
                   "items": items}, f, ensure_ascii=False)
    return items


def send_best(state, category_id, count=20, days=90):
    """Присылает count лучших за days дней, которые ещё ни разу не показывались."""
    items = collect_period(category_id, days)
    skip = set(state.get("shown", [])) | set(state.get("hidden", [])) | set(state.get("sent", {}))
    results = []
    for ad_id, item in items.items():
        if ad_id in skip:
            continue
        a = analyze(item["info"]["text"])
        if not a["hide"]:
            results.append((a["score"], item.get("created") or "", item, a))
    results.sort(key=lambda x: (x[0], x[1]), reverse=True)
    batch = results[:count]
    left = len(results) - len(batch)
    keyboard = KEYBOARD
    if not batch:
        tg_api("sendMessage", {"chat_id": TG_CHAT, "reply_markup": keyboard,
                               "text": f"🏆 Непоказанных подходящих объявлений за {days} дн. не осталось."})
        return
    tg_api("sendMessage", {"chat_id": TG_CHAT, "reply_markup": keyboard, "parse_mode": "HTML",
                           "text": f"🏆 <b>{len(batch)} лучших за {days} дн.</b> — от лучших к худшим.\n"
                                   f"Непоказанных подходящих осталось ещё: {left}."})
    for score, created, item, a in batch:
        send_card(state, item, a)
        time.sleep(1.2)
    for ad_id in items:
        if ad_id not in state["seen"]:
            state["seen"].append(ad_id)


def run_best(count, days):
    if not TG_TOKEN or not TG_CHAT:
        print("Нет TELEGRAM_TOKEN или TELEGRAM_CHAT_ID в Secrets")
        sys.exit(1)
    state = load_state() or {"seen": [], "errors": {}}
    process_buttons(state)
    category_id = detect_category(state)
    if not category_id:
        tg_send("⚠️ OLX не отвечает. Попробуйте позже.")
        save_state(state)
        sys.exit(1)
    send_best(state, category_id, count, days)
    save_state(state)


# ---------------------------------------------------------------------------
#  Каталог (docs/listings.json → страница GitHub Pages) и «📋 Сводка»
# ---------------------------------------------------------------------------
LISTINGS_FILE = "docs/listings.json"
LISTINGS_DAYS = 120          # дольше этого объявления в каталоге не держим
MARK_SHORT = {"Санузел в доме": "санузел", "Газ/отопление": "газ", "Газ": "газ", "Вода": "вода",
              "Свет": "свет", "Документы": "док."}


def catalog_url():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return getattr(config, "CATALOG_URL", "")


def load_listings():
    try:
        with open(LISTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        items = {r["id"]: r for r in data.get("items", [])}
        for r in items.values():
            if r.get("ai"):
                AI_CACHE[r["id"]] = r["ai"]
        return items, True
    except (OSError, ValueError, KeyError):
        return {}, False


def save_listings(listings, state):
    hidden = set(state.get("hidden", []))
    favs = state.get("favorites", {})
    cutoff = (datetime.now() - timedelta(days=LISTINGS_DAYS)).date().isoformat()
    rows = []
    for r in listings.values():
        if r["id"] in hidden or (r.get("first_seen") or "9") < cutoff:
            continue
        r["fav"] = r["id"] in favs
        rows.append(r)
    rows.sort(key=lambda r: (r.get("first_seen") or "", r["id"]))
    body = ",\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows)
    old = ""
    try:
        with open(LISTINGS_FILE, encoding="utf-8") as f:
            old = f.read()
    except OSError:
        pass
    if old and old.split("\n", 1)[-1] == body + "\n]}\n":
        return                      # ничего не изменилось — не трогаем файл
    os.makedirs(os.path.dirname(LISTINGS_FILE), exist_ok=True)
    with open(LISTINGS_FILE, "w", encoding="utf-8") as f:
        f.write('{"updated": ' + json.dumps(datetime.now().strftime("%Y-%m-%d %H:%M")) +
                ', "hot": ' + str(config.HOT_SCORE) + ', "items": [\n' + body + "\n]}\n")


def upsert_listing(listings, item, a, state, sent=False):
    info = item["info"]
    old = listings.get(info["id"], {})
    labels = sorted(set(old.get("labels", [])) | set(item.get("labels", [])))
    listings[info["id"]] = {
        "id": info["id"], "title": info["title"], "url": info["url"],
        "price": info["price"], "price_value": info.get("price_value"), "currency": info.get("currency", ""),
        "place": info["place"], "labels": labels,
        "photos": (info.get("photos") or [])[:8],
        "created": (info.get("created") or item.get("created") or old.get("created") or "")[:10],
        "first_seen": old.get("first_seen") or date.today().isoformat(),
        "score": a["score"], "base_score": a.get("base_score", a["score"]),
        "ai": AI_CACHE.get(info["id"]) or old.get("ai"),
        "marks": a["marks"], "extras": a["extras"], "walls": a["walls"],
        "found": a["found"], "notes": a["notes"], "summary": rule_summary(a, info),
        "tags": info.get("tags") or [], "description": (info.get("description") or "")[:1500],
        "sent": bool(old.get("sent") or sent), "digest": bool(old.get("digest")),
    }


def bootstrap_listings(listings, state, category_id):
    """Один раз собирает в каталог всё подходящее за 90 дней (в т.ч. то, что уже было в чате)."""
    items = collect_period(category_id, 90)
    was_sent = set(state.get("shown", [])) | set(state.get("sent", {}))
    hidden = set(state.get("hidden", []))
    for ad_id, item in items.items():
        if ad_id in hidden:
            continue
        a = analyze(item["info"]["text"])
        if not a["hide"]:
            upsert_listing(listings, item, a, state, sent=ad_id in was_sent)
    state["listings_boot"] = True
    print(f"Каталог: собрано {len(listings)} объявлений за 90 дней")


def ai_backlog(listings, state):
    """Разбирает Claude дома из каталога, которые ещё не разобраны (сначала лучшие)."""
    if not AI_KEY:
        return
    todo = [r for r in listings.values() if not r.get("ai") and r["id"] not in AI_CACHE]
    todo.sort(key=lambda r: r.get("base_score", r.get("score", 0)), reverse=True)
    done = 0
    for r in todo:
        info = {"id": r["id"], "title": r["title"], "price": r["price"], "place": r["place"],
                "photos": r.get("photos", []), "tags": r.get("tags", []), "description": r.get("description", "")}
        ai = ai_review(info, state)
        if not ai:
            break
        base = {"score": r.get("base_score", r.get("score", 0)), "marks": r.get("marks", []),
                "notes": [n for n in r.get("notes", []) if not n.startswith("⚠️ Расходится")]}
        b = with_ai(base, ai)
        r.update(ai=ai, base_score=base["score"], score=b["score"], notes=b["notes"])
        done += 1
    if done:
        left = sum(1 for r in listings.values() if not r.get("ai"))
        print(f"Claude разобрал из каталога: {done}, осталось: {left}, "
              f"потрачено в этом месяце ≈ ${_ai_month_cost(state):.2f}")


def short_marks(r):
    out = []
    for m in r.get("marks", []):
        icon, _, rest = m.partition(" ")
        if icon == "🚽":
            out.append("🚽двор")
            continue
        name = rest.split(" (")[0]
        for k, v in MARK_SHORT.items():
            if name.startswith(k) or (k == "Газ" and name.startswith("Отопление")):
                out.append(icon + (v if k != "Газ" or name.startswith("Газ") else "отопл."))
                break
    return " ".join(out)


def send_digest(state, listings):
    hidden = set(state.get("hidden", []))
    todo = [r for r in listings.values() if not r.get("digest") and r["id"] not in hidden]
    todo.sort(key=lambda r: (r.get("score", 0), r.get("created", "")), reverse=True)
    count = getattr(config, "DIGEST_COUNT", 30)
    batch, left = todo[:count], max(0, len(todo) - count)
    url = catalog_url()
    link = f'\n🗂 <a href="{html.escape(url)}">Открыть каталог</a>' if url else ""
    if not batch:
        tg_api("sendMessage", {"chat_id": TG_CHAT, "reply_markup": KEYBOARD, "parse_mode": "HTML",
                               "text": "📋 Всё просмотрено — новых домов в сводке нет." + link})
        return
    e = html.escape
    lines = []
    for r in batch:
        hot = ("🔥" if r.get("score", 0) >= config.HOT_SCORE else "🏠") + ("📷" if r.get("ai") else "")
        lines.append(f"{hot} <b>{r.get('score', 0)}</b> · <a href=\"{e(r['url'])}\">{e(r['title'][:60])}</a>\n"
                     f"💰 {e(r['price'])} · 📍 {e(r['place'])}\n"
                     f"{e(short_marks(r))}" + (f" · {e(r['walls'])}" if r.get("walls") and "❓" not in r["walls"] else ""))
        r["digest"] = True
    head = (f"📋 <b>Сводка: {len(batch)} лучших из {len(todo)}</b> (от лучших к худшим)\n"
            f"Осталось после этих: {left}. Нажмите «{DIGEST_BUTTON}» ещё раз, чтобы получить следующие." + link)
    chunks, cur = [], head
    for i, ln in enumerate(lines):
        if i and i % 15 == 0:
            chunks.append(cur)
            cur = ""
        cur += ("\n\n" if cur else "") + ln
    chunks.append(cur)
    for ch in chunks:
        tg_api("sendMessage", {"chat_id": TG_CHAT, "text": ch, "parse_mode": "HTML", "reply_markup": KEYBOARD,
                               "link_preview_options": {"is_disabled": True}})
        time.sleep(1)


def announce_catalog(state):
    url = catalog_url()
    if not url or state.get("catalog_announced"):
        return
    res = tg_api("sendMessage", {"chat_id": TG_CHAT, "parse_mode": "HTML", "reply_markup": KEYBOARD,
                                 "text": f"🗂 <b>Каталог всех домов</b>: фото, фильтры, сортировка по баллам.\n"
                                         f"<a href=\"{html.escape(url)}\">{html.escape(url)}</a>\n\n"
                                         f"Внизу появилась кнопка «{DIGEST_BUTTON}» — компактный список без фото."})
    try:
        tg_api("pinChatMessage", {"chat_id": TG_CHAT, "message_id": res["result"]["message_id"],
                                  "disable_notification": True})
    except (TypeError, KeyError):
        pass
    state["catalog_announced"] = True


def main():
    if not TG_TOKEN or not TG_CHAT:
        print("Нет TELEGRAM_TOKEN или TELEGRAM_CHAT_ID в Secrets")
        sys.exit(1)

    state = load_state()
    first_run = state is None
    if first_run:
        state = {"seen": [], "errors": {}}
    want_best = process_buttons(state)
    seen = set(state["seen"]) | set(state.get("hidden", []))
    today = date.today().isoformat()

    new = {}  # id -> {"info":..., "labels": [...]}
    total_ads = 0
    category_id = detect_category(state)
    if not category_id:
        if state["errors"].get("category") != today:
            tg_send("⚠️ OLX не отвечает (не удалось определить категорию). Напишите Claude.")
            state["errors"]["category"] = today
        if not first_run:
            save_state(state)
        sys.exit(1)

    listings, have_listings = load_listings()
    if not have_listings or not state.get("listings_boot"):
        bootstrap_listings(listings, state, category_id)
    seen |= set(listings)            # всё, что уже в каталоге, в чат как «новое» не шлём
    fresh = {}                       # всё, что сейчас висит в поисках (для обновления каталога)

    for i, entry in enumerate(config.SEARCHES):
        label, url, opts = split_search(entry)
        if i:
            time.sleep(random.uniform(2, 4))
        try:
            params = search_params(url, category_id, opts)
        except ValueError as e:
            tg_send(f"⚠️ Поиск «{html.escape(label)}»: {html.escape(str(e))}. Напишите Claude.")
            continue
        ads, code = api_get(params)
        if ads is None:
            print(f"[{label}] не удалось прочитать (ответ: {code})")
            if state["errors"].get(label) != today:
                tg_send(f"⚠️ Не удалось прочитать поиск «{html.escape(label)}» (ответ: {code}). "
                        f"Если повторяется — напишите Claude.")
                state["errors"][label] = today
            continue
        print(f"[{label}] объявлений: {len(ads)}")
        total_ads += len(ads)
        cut = sum(1 for ad in ads if not passes(ad, opts))
        if cut:
            print(f"[{label}] отсеяно по карте (вне выбранной части области): {cut} из {len(ads)}")
        for ad in ads:
            if not passes(ad, opts):
                continue
            info = ad_info(ad)
            if info["url"] and info["id"] in listings:
                fresh.setdefault(info["id"], {"info": info, "labels": []})["labels"].append(label)
            if info["id"] in seen or not info["url"]:
                continue
            if info["id"] in new:
                if label not in new[info["id"]]["labels"]:
                    new[info["id"]]["labels"].append(label)
            else:
                new[info["id"]] = {"info": info, "labels": [label]}

    if first_run and total_ads == 0:
        print("Первый запуск: ничего не прочитано, состояние не сохраняю")
        sys.exit(1)

    results = []
    for ad_id, item in new.items():
        a = analyze(item["info"]["text"])
        if a["hide"]:
            print(f"Скрыто ({a['hide']}): {item['info']['title']}")
        else:
            a = with_ai(a, ai_review(item["info"], state, force=True))
            results.append((a["score"], item, a))
    results.sort(key=lambda x: x[0], reverse=True)

    for ad_id, item in fresh.items():          # обновить цену/фото у тех, что уже в каталоге
        a = analyze(item["info"]["text"])
        if not a["hide"]:
            upsert_listing(listings, item, with_ai(a, AI_CACHE.get(ad_id)), state)
    min_score = getattr(config, "MIN_SCORE", None)
    quiet = [x for x in results if min_score is not None and x[0] < min_score]
    loud = [x for x in results if min_score is None or x[0] >= min_score]
    for score, item, a in quiet:
        upsert_listing(listings, item, a, state)
    if quiet:
        print(f"Тихо в каталог (меньше {min_score} баллов): {len(quiet)}")
    results = loud

    limit = config.FIRST_RUN_TOP if first_run else config.MAX_PER_RUN
    to_send = results[:limit]

    if first_run:
        tg_send(f"✅ Бот запущен. Сейчас в ваших поисках {len(results)} подходящих объявлений. "
                f"Присылаю {len(to_send)} лучших, дальше — только новые.")

    for score, item, a in to_send:
        send_card(state, item, a)
        upsert_listing(listings, item, a, state, sent=True)
        time.sleep(1.2)
    for score, item, a in results[limit:]:
        upsert_listing(listings, item, a, state)

    if not first_run and len(results) > limit:
        tg_send(f"ℹ️ Ещё {len(results) - limit} новых объявлений с меньшими баллами не показаны.")

    state["seen"].extend(new.keys())
    if want_best:
        send_best(state, category_id, getattr(config, "BEST_COUNT", 20), getattr(config, "BEST_DAYS", 90))
    ai_backlog(listings, state)
    announce_catalog(state)
    if state.pop("want_digest", False):
        send_digest(state, listings)
    save_listings(listings, state)
    save_state(state)
    print(f"Новых: {len(new)}, отправлено: {len(to_send)}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "best":
        n = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 20
        d = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else 90
        run_best(n, d)
    else:
        main()
