"""Deterministic vehicle identity and driver-first safety guidance.

No fuzzy model matching, model-specific mechanical assumptions or external API.
VAZ-2113/2114/2115 are separate models: AVTOVAZ 2006 annual report, p.14
https://www.lada.ru/images/annuals/annual_2006.pdf
Road safety: https://www.gov.uk/guidance/the-highway-code/breakdowns-and-incidents-274-to-287
Warning lights: https://www.theaa.com/breakdown-cover/advice/dashboard-warning-lights
"""
import re

VAZ_ALIASES={"ваз","vaz","лада","lada","автоваз","avtovaz"}
BRANDS={
    **{k:"ВАЗ" for k in VAZ_ALIASES},
    "тойота":"Toyota","toyota":"Toyota","киа":"Kia","kia":"Kia",
    "хендай":"Hyundai","хёндэ":"Hyundai","хундай":"Hyundai","hyundai":"Hyundai",
    "ниссан":"Nissan","nissan":"Nissan","рено":"Renault","renault":"Renault",
    "форд":"Ford","ford":"Ford","шкода":"Skoda","skoda":"Skoda","škoda":"Skoda",
    "фольксваген":"Volkswagen","volkswagen":"Volkswagen","vw":"Volkswagen",
    "бмв":"BMW","bmw":"BMW","ауди":"Audi","audi":"Audi",
    "мерседес":"Mercedes-Benz","mercedes":"Mercedes-Benz","mercedes-benz":"Mercedes-Benz",
    "хонда":"Honda","honda":"Honda","мазда":"Mazda","mazda":"Mazda",
    "митсубиси":"Mitsubishi","mitsubishi":"Mitsubishi","субару":"Subaru","subaru":"Subaru",
    "шевроле":"Chevrolet","chevrolet":"Chevrolet","опель":"Opel","opel":"Opel",
    "пежо":"Peugeot","peugeot":"Peugeot","ситроен":"Citroen","citroen":"Citroen",
    "geely":"Geely","джили":"Geely","chery":"Chery","чери":"Chery","haval":"Haval","хавал":"Haval",
    "газ":"ГАЗ","уаз":"УАЗ","uaz":"УАЗ","suzuki":"Suzuki","сузуки":"Suzuki",
    "volvo":"Volvo","вольво":"Volvo","lexus":"Lexus","лексус":"Lexus",
    "land rover":"Land Rover","great wall":"Great Wall","porsche":"Porsche","порше":"Porsche",
}
_PREFIX=re.compile(r"^("+"|".join(re.escape(x) for x in sorted(BRANDS,key=len,reverse=True))+r")(?:\s+|[-‐‑–—]\s*|(?=\d))",re.I)
_VAZ_MENTION=re.compile(r"(?<!\w)(?:ваз|vaz|лада|lada|автоваз|avtovaz)[\s‐‑–—-]*(?:(?:samara|самара)[\s‐‑–—-]+)?(\d{4,5})(?!\w)",re.I)
_SYMPTOM=re.compile(r"\b(?:не\s+(?:завод\w*|запуска\w*|крут\w*|ед\w*|тормоз\w*|работ\w*)|заглох\w*|глох\w*|стук\w*|стуч\w*|скрип\w*|скреж\w*|свист\w*|гул\w*|гуд\w*|хруст\w*|трои\w*|тряс\w*|дым\w*|запах\w*|горит|мига\w*|перегре\w*|кип\w*|теч\w*|пропал\w*|вибра\w*|подерг\w*|рывк\w*|педал\w*|стартер|check\s+engine|чек|ошибк\w*|[pcbuрсв][0-3][0-9a-f]{3})\b",re.I)


def looks_like_symptom(text):
    return bool(_SYMPTOM.search(str(text or "")))


def ambiguous_vehicle(text):
    matches=list(_VAZ_MENTION.finditer(str(text or "")))
    return len({m.group(1) for m in matches})>1 or any(re.search(r"\bне\s*$",str(text)[:m.start()],re.I) for m in matches)


def key(text):
    return re.sub(r"[\s‐‑–—-]+","",str(text or "").casefold().replace("ё","е"))


def identity(make,model):
    brand=BRANDS.get(str(make or "").strip().casefold(),str(make or "").strip())
    value=str(model or "").strip()
    if brand=="ВАЗ":
        value=re.sub(r"^(?:ваз|vaz|лада|lada|avtovaz|автоваз)[\s‐‑–—-]*","",value,flags=re.I)
        # A family name alone does not identify a specific body/model code.
        m=re.fullmatch(r"(?:samara|самара)[\s‐‑–—-]+(\d{4,5})",value,re.I)
        if m:value=m.group(1)
    return key(brand),key(value)


def car_identity(car):
    make,model=car["make"],car["model"]
    if make and model:return identity(make,model)
    # Legacy garage entries with only a name may still be unambiguous.
    for candidate in (make,car["name"]):
        parsed=parse_vehicle(str(candidate or ""),vehicle_entry=True)
        if parsed and not parsed[2]:
            if not make or key(make)==key(candidate) or identity(make,"")[0]==identity(parsed[0],"")[0]:return identity(parsed[0],parsed[1])
    return None


def parse_vehicle(text,vehicle_entry=False):
    """Return (literal/canonical make, literal model, remaining description).

    Only explicit prefixes or a delimited make | model accepted; no approximate
    lookups. A bare 2114 is interpreted only where the bot asks for a vehicle.
    """
    raw=" ".join(str(text or "").strip().split())
    if not raw:return None
    if ambiguous_vehicle(raw):return None
    raw=re.sub(r"^(?:у меня(?: машина| авто)?|у друга(?: машина| авто)?|моя машина|автомобиль|машина|авто|это)\s*[:—-]?\s+","",raw,flags=re.I)
    mention=_VAZ_MENTION.search(raw)
    if mention:
        rest=" ".join(x.strip(" ,;:.—–-") for x in (raw[:mention.start()],raw[mention.end():]) if x.strip(" ,;:.—–-"))
        return "ВАЗ",mention.group(1),rest
    if vehicle_entry and re.fullmatch(r"211[345]",raw):return "ВАЗ",raw,""
    if vehicle_entry and "|" in raw:
        make,_,rest=raw.partition("|");brand=make.strip();head=rest.strip()
        if not brand or len(brand)>60 or _SYMPTOM.search(brand):return None
        brand=BRANDS.get(brand.casefold(),brand)
    else:
        prefix=_PREFIX.match(raw)
        if not prefix:return None
        brand=BRANDS[prefix.group(1).casefold()];head=raw[prefix.end():].strip()
    if brand=="ВАЗ":
        numeric=re.match(r"(?:(?:samara|самара)[\s‐‑–—-]+)?(\d{4,5})(?!\d|[а-яa-z])",head,re.I)
        if numeric:
            return brand,numeric.group(1),head[numeric.end():].strip(" ,;:.—–-")
    # Non-numeric models can be followed by a comma or clearly worded symptom.
    sep=re.search(r"[,;]|\s[—–]\s",head)
    symptom=_SYMPTOM.search(head)
    cuts=[m.start() for m in (sep,symptom) if m]
    stop=min(cuts) if cuts else len(head)
    model=head[:stop].strip(" ,;:.—–-")
    remainder=head[stop:].strip(" ,;:.—–-")
    if not model or len(model)>60 or not re.fullmatch(r"[\w\s.()+‐‑–/-]+",model,re.UNICODE):return None
    return brand,model,remainder


def extra_critical(text):
    """Catch common plain-language danger signs not covered by legacy rules."""
    low=" ".join(str(text or "").casefold().replace("ё","е").split())
    checks=[
        (r"(?:горит|загорелась|мигает)\s+(?:красн\w*\s+)?(?:масленк\w*|ламп\w*\s+давлени\w*\s+масл\w*)|масленк\w*\s+(?:горит|мигает)","Предупреждение о давлении масла"),
        (r"(?:пахнет|воняет)\s+(?:бензин\w*|топлив\w*|гарью)|тече?т\s+топлив\w*|(?:машин\w*|авто|капот)\s+(?:горит|загорел\w*|в огне)", "Запах топлива или признаки возгорания"),
        (r"(?:педаль|тормоза?)\s+(?:тормоза?\s+)?(?:провалил\w*|не\s+работ\w*)|пропали тормоза|тормозов нет|педаль в пол", "Возможный отказ тормозов"),
        (r"громк\w*\s+металлическ\w*\s+стук|сильн\w*\s+стук\w*\s+(?:в\s+)?(?:двигател\w*|мотор\w*)|колесо\s+(?:отвали\w*|шатается)|сильн\w*\s+вибрац\w*\s+руля", "Серьёзный механический симптом"),
    ]
    return [label for pattern,label in checks if re.search(pattern,low)]


def first_action(text,warnings=()):
    """First action is intentionally conservative, regardless of API or quota."""
    low=" ".join(str(text or "").casefold().replace("ё","е").split())
    if warnings:
        detail="Не продолжай поездку и не пытайся повторить симптом. Вызови помощь или эвакуатор."
        if re.search(r"дым|бензин|топлив|гар|пожар|возгоран",low):
            detail="После безопасной остановки заглуши двигатель. Не запускай снова. При признаках пожара отойди от машины в безопасное место и вызови экстренную помощь."
        elif re.search(r"перегре|кип|капот|масл|давлен|температур",low):
            detail="После безопасной остановки заглуши двигатель. Не открывай горячую систему охлаждения и не запускай мотор для проверки. Вызови помощь."
        return "🚨 <b>Что делать сейчас: не продолжай движение</b>\nПри первой безопасной возможности остановись. "+detail
    if re.search(r"тормоз|педал.*торм|скреж.*колес|колес.*скреж|рул\w*.*(?:хруст|люфт)|(?:хруст|люфт).*рул",low):
        return "⚠️ <b>Что делать сейчас</b>\nОстановись в безопасном месте. Не проверяй тормоза или рулевое на ходу. До осмотра нельзя подтвердить безопасность поездки; при скрежете, изменении педали или управления вызови помощь."
    if re.search(r"не\s+(?:завод\w*|запуска\w*|крут\w*)|стартер|(?:заглох|глох)\w*",low):
        return "🛑 <b>Что делать сейчас</b>\nОставайся на безопасной стоянке. Не повторяй многократно запуск; вспомни, что происходило при последней попытке. Если заглох в движении, остановись безопасно и вызови помощь."
    if re.search(r"свист|стук|скрип|гул|шум|хруст|вибрац|трои|тряс",low):
        return "⚠️ <b>Что делать сейчас</b>\nНе пытайся специально повторить шум или нагрузить машину. Остановись, прежде чем проверять или записывать звук. При сильном шуме, потере тяги, изменении тормозов или управления — не продолжай поездку."
    return "⚠️ <b>Что делать сейчас</b>\nПроверяй автомобиль только после безопасной остановки. По сообщению нельзя подтвердить, что поездка безопасна. При красном предупреждении, дыме, проблемах с тормозами или управлением не продолжай движение."
