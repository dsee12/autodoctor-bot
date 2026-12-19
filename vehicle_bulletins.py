"""Curated, scoped service references. Never an automatic diagnosis or recall check.

Rows are paraphrased from the linked documents. A match needs exact model/year,
all explicitly required configuration fields, and all symptom patterns. US
documents are only conditional examples until the vehicle's market/VIN is verified.
"""
import re
from dataclasses import dataclass

@dataclass(frozen=True)
class Record:
    make: str
    model: str
    y1: int
    y2: int
    engine: str
    transmission: str
    market: str
    component: str
    symptoms: str
    issue: str
    checks: str
    source_title: str
    source_url: str
    source_date: str
    patterns: tuple[str, ...]
    evidence: str = "tsb"

_ROWS=[]
def add(vehicles, component, symptoms, issue, checks, title, url, date, patterns, market="США; сверить VIN и модельный год", evidence="tsb"):
    for make,model,y1,y2,engine,transmission in vehicles:
        _ROWS.append(Record(make,model,y1,y2,engine,transmission,market,component,symptoms,issue,checks,title,url,date,tuple(patterns),evidence))

OIL_USE=r"(?:расход|угар|жрет|ест|уходит|убыва\w*|долива\w*|понижа\w*|низк\w*|пада\w*|снижа\w*).*?масл|масл\w*.*?(?:уходит|убыва\w*|расход|пада\w*|снижа\w*|ниже|долив)|масложор"
JUDDER=r"рыв\w*|вибра\w*|дрож\w*|дерга\w*|тряс\w*|толч\w*"
LIGHT_ACCEL=r"(?:плавн\w*|легк\w*|небольш\w*|слаб\w*|медлен\w*)\s+(?:разгон\w*|ускорени\w*|газ\w*)|(?:разгон\w*|ускорени\w*)\s+(?:плавн\w*|легк\w*|медлен\w*)|на малом газу"
COLD_START=r"холодн\w*\s+(?:пуск\w*|запуск\w*|старт\w*|двигател\w*)|на холодную|(?:при|после)\s+(?:пуск\w*|запуск\w*).*холод"
START_BUMP=r"кратк\w*|секунд\w*|мгновенн\w*|на секунду"
P1326=r"\b[pр]1326\b"
P17F=r"\b[pр]17f[01]\b"
P250F=r"\b[pр]250f\b"
P0171=r"\b[pр]0171\b"

add([("Toyota",m,y1,y2,e,"") for m,y1,y2,e in [
    ("Camry",2010,2012,"2AR-FE"),("RAV4",2009,2012,"2AR-FE"),
    ("Highlander",2009,2013,"1AR-FE"),("Sienna",2011,2013,"1AR-FE"),
    ("Venza",2009,2013,"1AR-FE")]],
    "Фазы ГРМ","короткий стук после холодного запуска",
    "Для отдельных машин 1AR/2AR описан кратковременный шум после холодного пуска; в бюллетене рассматривается узел регулировки фаз.",
    "Мастер сверит применимость по VIN, изучит источник шума и систему фаз. Не менять цепь или муфту по одному звуку.",
    "Toyota T-SB-0041-13 Rev1","https://static.nhtsa.gov/odi/tsbs/2013/MC-10132100-9999.pdf","2013-10-24",
    (r"стук|треск|дребезг|грохот",COLD_START,START_BUMP))
add([("Toyota",m,y1,y2,e,"") for m,y1,y2,e in [
    ("Camry",2007,2009,"2AZ-FE"),("Camry HV",2007,2011,"2AZ-FXE"),("Corolla",2009,2011,"2AZ-FE"),
    ("Matrix",2009,2013,"2AZ-FE"),("RAV4",2006,2008,"2AZ-FE"),("Solara",2007,2008,"2AZ-FE")]],
    "Расход масла","расход масла масложор",
    "Для части автомобилей с 2AZ описан повышенный расход масла; одна из документированных причин связана с поршневой группой.",
    "Сначала измерить расход по заводской методике и исключить наружные утечки. Ремонт поршневой только после подтверждения.",
    "Toyota T-SB-0030-15 Rev1","https://static.nhtsa.gov/odi/tsbs/2015/MC-10111520-9999.pdf","2015-10-09",(OIL_USE,))
add([("Toyota","Camry",2012,2014,"","U760E")],
    "Гидротрансформатор","краткая вибрация при легком разгоне",
    "Опубликован случай дрожи при небольшой нагрузке примерно в диапазоне 40–80 км/ч; изменение затрагивает гидротрансформатор и управление.",
    "Сверить VIN и коробку, проверить сохраненные параметры блокировки и актуальность ПО; не провоцировать рывки самостоятельно.",
    "Toyota T-SB-0312-17","https://static.nhtsa.gov/odi/tsbs/2017/MC-10146516-9999.pdf","2017-11-13",(JUDDER,LIGHT_ACCEL))
add([("Ford","Focus",2012,2016,"","DPS6"),("Ford","Fiesta",2011,2015,"","DPS6")],
    "Сцепление робота","рывки дрожь вибрация при плавном разгоне",
    "Описана чрезмерная дрожь сцепления DPS6 при малом ускорении, иногда вместе с течью в районе картера сцепления.",
    "Мастер проверит данные TCM, сцепление и течи по заводской процедуре. Для Fiesta требуется дата производства не позднее 15.10.2014.",
    "Ford TSB 16-0109","https://static.nhtsa.gov/odi/tsbs/2016/SB-10092372-5448.pdf","2016-08-16",(JUDDER,LIGHT_ACCEL))
add([("Nissan","Rogue",2014,2016,"","CVT"),("Nissan","Altima",2013,2014,"QR25DE","CVT")],
    "Вариатор","рывки и P17F0/P17F1",
    "Для описанной группы Nissan сочетание дрожи трансмиссии с кодами P17F0/P17F1 требует специальной проверки вариатора. Один код или одна вибрация недостаточны.",
    "Считать ошибки блока коробки и сохранить данные. По заводскому алгоритму мастер определит необходимый осмотр; при выраженных рывках прекратить движение.",
    "Nissan NTB15-084d","https://static.nhtsa.gov/odi/tsbs/2017/MC-10123155-9999.pdf","2017-08-29",(JUDDER,P17F))
add([("Nissan","Altima",2018,2018,"QR25DE","CVT"),("Nissan","Rogue",2018,2019,"QR25DE","CVT")],
    "Вариатор","рывки и P17F0/P17F1",
    "В бюллетене для QR25DE коды и жалоба на дрожь являются условиями проверки вариатора, но имеются дополнительные исключения по другим кодам и симптомам.",
    "Передать мастеру полный список кодов и обстоятельства отказа; диагностика по схеме бюллетеня, не назначать замену коробки сразу.",
    "Nissan NTB19-076a","https://static.nhtsa.gov/odi/tsbs/2020/MC-10182357-0001.pdf","2020-10-13",(JUDDER,P17F))
add([("Hyundai",m,y1,y2,"1.6T","7DCT") for m,y1,y2 in [
    ("Tucson",2016,2018),("Sonata",2015,2019),("Kona",2018,2021)]],
    "Сцепление DCT","дрожь вибрация на малой скорости",
    "Для некоторых 1.6 Turbo с 7-ступенчатым роботом описана ненормальная вибрация на небольшой скорости.",
    "Проверить дрожь сцепления по данным дилерской диагностики и версию ПО блока коробки; не назначать замену сцепления без измерений.",
    "Hyundai 22-AT-007H","https://static.nhtsa.gov/odi/tsbs/2022/MC-10213721-0001.pdf","2022-05",(JUDDER,r"мал\w*\s+скорост|низк\w*\s+скорост|при трогани|в пробк"))
add([("Mazda",m,y1,y2,"2.5T","") for m,y1,y2 in [
    ("3",2021,2022),("6",2021,2021),("CX-30",2021,2022),("CX-5",2021,2021),("CX-9",2021,2021)]],
    "Расход масла","низкий уровень масла P250F",
    "Для отдельных 2.5 Turbo с фактически низким уровнем масла и P250F описан повышенный расход через уплотнения выпускных клапанов.",
    "Проверить реальный уровень и утечки, подтвердить код. Сверить завод, диапазон VIN и исполнение автомобиля, прежде чем назначать ремонт.",
    "Mazda 01-003/23","https://static.nhtsa.gov/odi/tsbs/2023/MC-10230891-0001.pdf","2023-01-31",(P250F,OIL_USE),
    market="Северная Америка; строго сверить VIN, завод и комплектацию")
add([("Kia",m,2019,2019,e,"") for m in ("Optima","Sorento","Sportage") for e in ("2.4 GDI","2.0 T-GDI")],
    "Контроль детонации","P1326",
    "Для некоторых машин после обновления KSDS описана процедура проверки при P1326. Код не доказывает механическую поломку.",
    "При стуке, ограничении мощности или мигающем индикаторе безопасно остановиться. Сервис сверит VIN, статус KSDS и измерит зазор подшипников согласно документации.",
    "Kia PI1805Y/Z","https://static.nhtsa.gov/odi/tsbs/2024/MC-10249001-0001.pdf","2024-01",(P1326,))
add([("Hyundai",m,y1,y2,e,"") for m,y1,y2,engines in [
    ("Sonata",2011,2014,("2.0 T-GDI","2.4 GDI")),("Sonata",2015,2019,("2.0 T-GDI","2.4 GDI")),
    ("Santa Fe Sport",2013,2018,("2.0 T-GDI","2.4 GDI")),("Santa Fe",2019,2019,("2.0 T-GDI","2.4 GDI")),
    ("Tucson",2014,2015,("2.4 GDI",)),("Tucson",2018,2019,("2.4 GDI",)),("Veloster N",2019,2019,("2.0 T-GDI",))
    ] for e in engines],
    "Контроль двигателя","P1326",
    "Документирована специальная проверка отдельных Theta GDI при P1326; возможны шум мотора или отказ пуска. Не любой код означает повреждение двигателя.",
    "При выраженном стуке, потере тяги или мигающем чеке остановиться. Сервис сверит VIN и проведет регламентированную диагностику, а не замену наугад.",
    "Hyundai 21-01-066H","https://static.nhtsa.gov/odi/tsbs/2021/MC-10204248-0001.pdf","2021-11",(P1326,))
add([("Honda","Accord",2013,2017,"V6","6AT")],
    "Блокировка гидротрансформатора","вибрация при движении",
    "На части Accord V6 с 6AT описана дрожь при движении около 32–97 км/ч, связанная с ухудшением свойств ATF, а не обязательно с повреждением гидротрансформатора.",
    "Специалист проверит сохраненные параметры блокировки и историю ПО и жидкости, сверит диапазон скорости и исключит другие причины.",
    "Honda 17-017 v2","https://static.nhtsa.gov/odi/tsbs/2018/MC-10130032-9999.pdf","2018-01-12",(JUDDER,r"движени|езд|разгон|скорост"))
add([("Honda","CR-V",2012,2014,"","AT")],
    "Гидротрансформатор","вибрация при плавном разгоне",
    "Для американских CR-V описана дрожь при небольшом ускорении; заводской подход учитывает ПО коробки и состояние ATF.",
    "Мастер проверит применимость, данные АКПП, историю обновлений и жидкость; при сохранении симптома после обновления предусмотрена отдельная проверка.",
    "Honda 15-086 v4","https://static.nhtsa.gov/odi/tsbs/2017/MC-10108735-9999.pdf","2017-05-20",(JUDDER,LIGHT_ACCEL))
add([("Subaru",m,y1,y2,e,t) for m,y1,y2,e,t in [
    ("Legacy",2013,2014,"FB25",""),("Outback",2013,2014,"FB25",""),
    ("Forester",2011,2014,"FB25",""),("Forester",2015,2015,"FB25","MT"),
    ("Impreza",2012,2013,"FB20",""),("XV Crosstrek",2012,2013,"FB20",""),
    ("Impreza",2014,2015,"FB20","MT"),("XV Crosstrek",2014,2015,"FB20","MT")]],
    "Расход масла","повышенный расход масла",
    "Для ряда двигателей серии FB документирован измененный подход к ремонту при подтвержденном чрезмерном расходе масла, включая маслосъемные кольца.",
    "Исключить утечки, измерить расход по методике производителя. Сверить VIN и тип КПП; не делать вывод по уровню за одну поездку.",
    "Subaru 02-157-14R","https://static.nhtsa.gov/odi/tsbs/2015/SB-10093875-2280.pdf","2015-11-12",(OIL_USE,))
add([("Chevrolet","Cruze",2011,2012,"LUJ","")],
    "Вентиляция картера","свист из двигателя нестабильный холостой P0171",
    "Для 1.4 LUJ описана возможная негерметичность системы вентиляции картера в крышке распредвалов, проявляющаяся свистом и нарушением холостого хода.",
    "Проверить подсос воздуха и вентиляцию картера, считать параметры смеси, исключить первопричину повреждения мембраны.",
    "GM PI0850A","https://static.nhtsa.gov/odi/tsbs/2015/SB-10074586-2280.pdf","2015-10",(r"свист|нестабил\w* холост|плава\w* оборот",P0171))
add([("Mitsubishi",m,y1,y2,"",t) for m,y1,y2 in [
    ("Lancer",2016,2017),("Lancer Sportback",2016,2017),("Outlander Sport",2015,2021),("Outlander",2016,2020),("Eclipse Cross",2018,2020)
    ] for t in ("F1CJC","W1CJC")],
    "Вариатор","P0776 P084A и провал разгона",
    "Для вариаторов F1CJC/W1CJC завод обновил процедуру диагностики кодов P0776/P084A и недостаточного ускорения, включая проверку ремня и шкивов.",
    "Сохранить коды блока вариатора; мастер проверит давление и узлы по актуальной процедуре. При потере тяги или сильных рывках прекратить движение.",
    "Mitsubishi TSB-24-23-001","https://static.nhtsa.gov/odi/tsbs/2024/MC-10250860-0001.pdf","2024-02",
    (r"\b[pр](?:0776|084a)\b",))
add([("Volkswagen",m,y1,y2,e,"") for m,y1,y2,e in [
    ("GTI",2008,2012,"CCTA"),("GTI",2008,2012,"CBFA"),("CC",2009,2012,"CBFA"),
    ("Eos",2009,2012,"CCTA"),("Jetta",2008,2010,"CBFA"),("Jetta SportWagen",2009,2009,"CBFA"),
    ("Passat",2008,2010,"CCTA"),("Tiguan",2009,2013,"CCTA")]],
    "Цепь ГРМ","P0016 треск после запуска не заводится",
    "Для двигателей CCTA/CBFA описана потеря натяжения цепи с риском нарушения синхронизации и механического повреждения.",
    "Не повторять попытки запуска при сильном треске или отказе пуска; доставить на проверку фаз, цепи и натяжителя специалистом.",
    "Volkswagen 15-12-01 / 2028302","https://static.nhtsa.gov/odi/tsbs/2012/SB-10045560-1452.pdf","2012-07-23",
    (r"\b[pр]0016\b",r"треск|дребезг|грохот|стук|не завод|не запуска"))
add([("Volkswagen",m,2016,2017,"CCTA","") for m in ("CC","Tiguan")],
    "Фазы ГРМ","P0011 P0016 нестабильный холостой",
    "Другая заводская процедура для отдельных CCTA 2016–2017 рассматривает износ опоры распредвала и его осевое перемещение.",
    "Сверить точный диапазон VIN и проверить фазы и осевое перемещение в сервисе; код сам по себе не доказывает износ.",
    "Volkswagen 15-17-01 / 2045939","https://static.nhtsa.gov/odi/tsbs/2017/MC-10121025-9999.pdf","2017",
    (r"\b[pр]001[16]\b",))
# Russia-first guide. Values are intentionally not given as DIY repair directions.
for engine,desc in [("2111","Для 2111 предусмотрены свои нормы давления и регулятор в топливной системе."),
                    ("11183","У 11183 нормы давления и исполнение топливного модуля отличаются от двигателя 2111.")]:
    add([("ВАЗ","2114",2004,2013,engine,"")],
        "Подача топлива","не заводится при вращении стартера провалы разгона",
        desc,"Использовать нормы именно этого мотора; мастер измерит давление специальным манометром и проверит насос, фильтр и регулятор.",
        "Vazbook: ВАЗ-2114, проверка системы питания","https://www.vazbook.ru/15/2114/power/fuel/sistema-pitaniya-proverka-tehnicheskogo-sostoyaniya","",
        (r"не завод|не запуска|провал|глох|дерга",),market="Россия; руководство Samara-2, сверить исполнение",evidence="configuration_reference")
for engine,desc in [("2111","На 2111 возможны разные исполнения модуля/катушки зажигания."),
                    ("11183","На 11183 руководство описывает катушку зажигания.")]:
    add([("ВАЗ","2114",2004,2013,engine,"")],
        "Зажигание","троит пропуски зажигания",
        desc,"Проверить зажигание, высоковольтную часть и питание по схеме именно этого двигателя; исключить топливо и компрессию.",
        "Vazbook: ВАЗ-2114, проверка катушки/модуля зажигания","https://www.vazbook.ru/15/2114/power/manage/katushka-modul-zazhiganiya-proverka-i-zamena","",
        (r"трои|пропуск\w* зажиган|\b[pр]030[0-4]\b",),market="Россия; руководство Samara-2, сверить исполнение",evidence="configuration_reference")

RECORDS=tuple(_ROWS)
def _norm(s):
    return re.sub(r"[^a-zа-я0-9]+","",str(s or "").lower().replace("ё","е"))

_ALIAS={
    "1.6T":("1.6 turbo","1.6 турбо","1.6t-gdi","1.6 т-гди"),
    "2.5T":("2.5 turbo","2.5 турбо"),
    "2.0 T-GDI":("2.0 tgdi","2.0 t-gdi"),
    "7DCT":("7 dct","dct7","7ступенчатый dct"),
    "6AT":("6 at","6 акпп","6-ступенчатая акпп","акпп 6"),
    "AT":("акпп","автомат","automatic"),
    "MT":("мкпп","механика","manual"),
    "CVT":("вариатор",),
    "2111":("ваз 2111","1.5i 2111","2111 1.5i"),
    "11183":("ваз 11183","1.6i 11183","11183 1.6i"),
}
def _matches(required,got):
    return _norm(got) in {_norm(x) for x in (required,*_ALIAS.get(required,()))} if required else True

# Explicit fields only, never infer a configuration from displacement alone,
# a model name, a symptom (e.g. "вариатор шумит"), or a part number.
_FIELD = {
    "engine":r"(?:^|[,;\n])\s*(?:двигатель|мотор|код двигателя|engine)\s*[:=]\s*([^,;\n]+)",
    "transmission":r"(?:^|[,;\n])\s*(?:коробка|кпп|код коробки|трансмиссия|transmission)\s*[:=]\s*([^,;\n]+)",
    "market":r"(?:^|[,;\n])\s*(?:рынок|market)\s*[:=]\s*([^,;\n]+)",
}
def config_values(car,symptoms,field):
    result=[]
    saved=str(car[field] or "").strip() if field in car.keys() else ""
    if saved and saved not in ("—","-","не указан","не знаю"):result.append(saved)
    # A saved field can also include optional explicit details separated by ";".
    if field=="engine" and result:result[0]=result[0].split(";")[0].strip()
    for source in (str(symptoms or ""),str(car["engine"] or "") if "engine" in car.keys() and field!="engine" else ""):
        result.extend(m.group(1).strip() for m in re.finditer(_FIELD[field],source,re.I))
    return result

def _src_key(row):
    return (row["make"],row["model"],row["year_from"],row["year_to"],row["engine"],row["transmission"],row["source_url"],row["component"])

_RECORD_INDEX={(r.make,r.model,r.y1,r.y2,r.engine,r.transmission,r.source_url,r.component):r for r in RECORDS}
def scoped_match(row,car,symptoms):
    rec=_RECORD_INDEX.get(_src_key(row))
    if not rec:return False
    text=str(symptoms or "").casefold().replace("ё","е")
    # Require positive symptom evidence; don't present a technical bulletin on
    # a negated code, e.g. "нет P17F0", or bare "ошибок нет".
    if re.search(r"\b(?:нет|без|отсутствует)\s+(?:кода\s+|ошибки\s+)?[pр][0-9][0-9a-f]{3}\b",text):return False
    if re.search(r"\b(?:нет|без|отсутству\w*|не наблюда\w*|не слыш\w*)\s+(?:рыв\w*|вибра\w*|дрож\w*|стук\w*|треск\w*|расход\w* масла|свист\w*|пропуск\w*)",text):return False
    if not all(re.search(pattern,text,re.I) for pattern in rec.patterns):return False
    for field in ("engine","transmission"):
        required=getattr(rec,field)
        if required:
            vals=config_values(car,symptoms,field)
            if not vals or not all(_matches(required,v) for v in vals):return False
    # Foreign case explicitly excluded if user identifies different market.
    markets=config_values(car,symptoms,"market")
    acceptable=("сша","usa","us","америка","американский","севернаяамерика","northamerica")
    if rec.market.startswith("Северная Америка"):acceptable+=("канада","canada","мексика","mexico")
    if rec.market.startswith("Россия"):acceptable=("россия","рф","russia","ru")
    if markets and not all(_norm(m) in acceptable for m in markets):return False
    return True

def seed_scoped(conn):
    for r in RECORDS:
        conn.execute("""INSERT INTO vehicle_issues
        (make,model,year_from,year_to,engine,transmission,market,component,symptoms,known_issue,checks,evidence_type,source_title,source_url,source_date,confidence)
        SELECT ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'conditional'
        WHERE NOT EXISTS(SELECT 1 FROM vehicle_issues WHERE make=? AND model=? AND year_from=? AND year_to=? AND engine=? AND transmission=? AND source_url=? AND component=? AND evidence_type=?)""",
        (r.make,r.model,r.y1,r.y2,r.engine,r.transmission,r.market,r.component,r.symptoms,r.issue,r.checks,r.evidence,r.source_title,r.source_url,r.source_date,
         r.make,r.model,r.y1,r.y2,r.engine,r.transmission,r.source_url,r.component,r.evidence))
