"""Offline vehicle-name dictionary (not a list of defects or configurations).

Canonical model names and explicit Russian spellings; exact whole-name matches.
Unknown models, generations and suffixes remain literal; never infer engine.
No model production-year ranges are inferred from this naming dictionary.

Brand references: https://www.lada.ru/, https://haval.ru/owners/instructions/,
https://www.geely-motors.com/for-owners/technical-center/usermanual/,
https://www.chery.ru/. Model-specific references live in vehicle_reference.py.
"""
import re
from collections import defaultdict

# Each entry is one distinct model label; slashes separate explicit aliases.
_DATA = {
    "ВАЗ": "2101;2102;2103;2104;2105;2106;2107/семерка/семёрка;2108/восьмерка/восьмёрка;2109/девятка;21099/девяносто девятая;2110/десятка;2111;2112/двенашка;2113;2114/четырка/четырнадцатая;2115/пятнашка;2121;21213;21214;2131;Granta/Гранта;Granta Cross/Гранта Кросс;Kalina/Калина;Kalina II/Калина 2;Kalina Cross/Калина Кросс;Priora/Приора;Vesta/Веста;Vesta SW/Веста СВ;Vesta SW Cross/Веста СВ Кросс;Largus/Ларгус;Largus Cross/Ларгус Кросс;XRAY/Иксрей/Хрей;XRAY Cross/Иксрей Кросс;Niva/Нива;Niva Legend/Нива Легенд;Niva Travel/Нива Тревел;4x4;Samara/Самара",
    "ГАЗ": "3110;31105;3102;ГАЗель/Газель;ГАЗель Next/Газель Некст;Соболь;Соболь NN",
    "УАЗ": "Patriot/Патриот;Hunter/Хантер;Пикап;452/Буханка",
    "Toyota": "Camry/Камри;Camry XV40/Камри XV40/Камри 40;Camry XV50/Камри XV50/Камри 50;Camry XV70/Камри XV70/Камри 70;Corolla/Королла;Corolla Cross/Королла Кросс;RAV4/Рав4/Рав 4;Yaris/Ярис;Land Cruiser/Ленд Крузер/Ланд Крузер;Land Cruiser Prado/Ленд Крузер Прадо/Прадо;Land Cruiser 200/Ленд Крузер 200;Land Cruiser 300/Ленд Крузер 300;Highlander/Хайлендер;Hilux/Хайлюкс;Prius/Приус;Avensis/Авенсис;Auris/Аурис;Fortuner/Фортунер;C-HR/Си Эйч Ар;Mark II/Марк 2;Vitz/Витц;Crown/Краун;Alphard/Альфард;Harrier/Харриер;Probox/Пробокс;Camry HV/Камри Гибрид;Matrix/Матрикс;Solara/Солара;Sienna/Сиенна;Venza/Венза",
    "Hyundai": "Solaris/Солярис;Accent/Акцент;Creta/Крета;Tucson/Туссан/Туксон;Santa Fe/Санта Фе;Sonata/Соната;Elantra/Элантра;Getz/Гетц/Гетз;i30/ай30;i40/ай40;Palisade/Палисад;Staria/Стария;Porter/Портер;ix35;Kona/Кона;Santa Fe Sport/Санта Фе Спорт;Veloster N/Велостер N",
    "Kia": "Rio/Рио;Rio X/Рио Икс;Rio X-Line/Рио Икс Лайн;Ceed/Сид/Cee'd;Cerato/Церато/Серато;Sportage/Спортейдж/Спортэйдж;Sorento/Соренто;Seltos/Селтос;Optima/Оптима;K5/К5;Soul/Соул;Picanto/Пиканто;Mohave/Мохав;Carnival/Карнивал;Stinger/Стингер;Spectra/Спектра",
    "Renault": "Logan/Логан;Logan II/Logan 2/Логан 2;Sandero/Сандеро;Sandero Stepway/Сандеро Степвей;Duster/Дастер;Kaptur/Каптюр;Captur/Каптур;Arkana/Аркана;Megane/Меган;Fluence/Флюенс;Scenic/Сценик;Koleos/Колеос;Symbol/Симбол;Clio/Клио;Kangoo/Кангу",
    "Nissan": "Almera/Альмера;Almera Classic/Альмера Классик;Qashqai/Кашкай;X-Trail/Икс Трейл/Х Трейл;Juke/Джук/Жук;Note/Ноут;Tiida/Тиида;Terrano/Террано;Murano/Мурано;Patrol/Патрол;Pathfinder/Патфайндер;Teana/Теана;Sentra/Сентра;Leaf/Лиф;Rogue Sport/Рог Спорт;Rogue/Рог;Micra/Микра;Serena/Серена;Altima/Альтима",
    "Volkswagen": "Polo/Поло;Polo Sedan/Поло Седан;Golf/Гольф;Passat/Пассат;Jetta/Джетта;Tiguan/Тигуан;Touareg/Туарег;Teramont/Терамонт;Taos/Таос;Transporter/Транспортер;Caravelle/Каравелла;Caddy/Кадди;Amarok/Амарок;GTI/ГТИ;CC/СС/Пассат СС;Eos/Эос;Jetta SportWagen/Джетта Спортваген",
    "Skoda": "Rapid/Рапид;Octavia/Октавия;Octavia A5/Октавия А5;Octavia A7/Октавия А7;Octavia A8/Октавия А8;Superb/Суперб;Kodiaq/Кодиак;Karoq/Карок;Fabia/Фабия;Yeti/Йети;Roomster/Румстер;Kamiq/Камик",
    "Ford": "Focus/Фокус;Focus II/Focus 2/Фокус 2;Focus III/Focus 3/Фокус 3;Focus IV/Focus 4/Фокус 4;Fusion/Фьюжн;Fiesta/Фиеста;Mondeo/Мондео;Kuga/Куга;EcoSport/Экоспорт;Explorer/Эксплорер;Escape/Эскейп;Transit/Транзит;Ranger/Рейнджер;Mustang/Мустанг",
    "Chevrolet": "Niva/Нива;Cruze/Круз;Lacetti/Лачетти;Aveo/Авео;Cobalt/Кобальт;Spark/Спарк;Captiva/Каптива;Orlando/Орландо;Tahoe/Тахо;Trailblazer/Трейлблейзер;Malibu/Малибу",
    "Mitsubishi": "Lancer/Лансер;Outlander/Аутлендер;ASX/АСХ;Pajero/Паджеро;Pajero Sport/Паджеро Спорт;L200/Л200;Eclipse Cross/Эклипс Кросс;Colt/Кольт;Lancer Sportback/Лансер Спортбэк;Outlander Sport/Аутлендер Спорт",
    "Mazda": "2/Мазда 2;3/Мазда 3/Мазда3;6/Мазда 6/Мазда6;CX-3/СХ-3;CX-5/СХ-5;CX-7/СХ-7;CX-9/СХ-9;CX-30/СХ-30;CX-50/СХ-50;Demio/Демио;Axela/Аксела",
    "Honda": "Civic/Цивик/Сивик;Accord/Аккорд;CR-V/ЦРВ/СРВ;HR-V/ХРВ;Fit/Фит;Jazz/Джаз;Freed/Фрид;Stepwgn/Степвагон;Pilot/Пилот",
    "Subaru": "Forester/Форестер;Outback/Аутбек;Impreza/Импреза;Legacy/Легаси;XV/ХВ;Levorg/Леворг;WRX;XV Crosstrek/ХВ Кросстрек",
    "Suzuki": "Vitara/Витара;Grand Vitara/Гранд Витара;SX4/СХ4;Swift/Свифт;Jimny/Джимни;S-Cross",
    "BMW": "1 Series/1 серия;2 Series/2 серия;3 Series/3 серия;4 Series/4 серия;5 Series/5 серия;6 Series/6 серия;7 Series/7 серия;X1/Х1;X2/Х2;X3/Х3;X4/Х4;X5/Х5;X6/Х6;X7/Х7;i3;iX",
    "Mercedes-Benz": "A-Class/А класс;B-Class/Б класс;C-Class/С класс;E-Class/Е класс;S-Class/С класс S;GLA;GLB;GLC;GLE;GLS;G-Class/Г класс/Гелендваген;CLA;CLS;V-Class;Vito/Вито;Sprinter/Спринтер",
    "Audi": "A1/А1;A3/А3;A4/А4;A5/А5;A6/А6;A7/А7;A8/А8;Q2;Q3;Q5;Q7;Q8;TT/ТТ",
    "Opel": "Astra/Астра;Corsa/Корса;Vectra/Вектра;Insignia/Инсигния;Zafira/Зафира;Mokka/Мокка;Antara/Антара",
    "Peugeot": "206;207;208;307;308;408;508;2008;3008;5008;Partner/Партнер",
    "Citroen": "C3/С3;C4/С4;C4 Sedan/С4 Седан;C5/С5;Berlingo/Берлинго;C5 Aircross/С5 Эйркросс",
    "Volvo": "S40;S60;S80;S90;V40;V60;V90;XC40/ХС40;XC60/ХС60;XC70/ХС70;XC90/ХС90",
    "Lexus": "IS;ES;GS;LS;NX;RX;GX;LX;UX",
    "Land Rover": "Range Rover/Рендж Ровер;Range Rover Sport/Рендж Ровер Спорт;Range Rover Evoque/Рендж Ровер Эвок;Discovery/Дискавери;Discovery Sport/Дискавери Спорт;Freelander/Фрилендер;Defender/Дефендер",
    "Porsche": "Cayenne/Кайен;Macan/Макан;Panamera/Панамера;911;Taycan/Тайкан",
    "Geely": "Coolray/Кулрей/Кулрэй;Atlas/Атлас;Atlas Pro/Атлас Про;Monjaro/Монджаро;Tugella/Тугелла;Emgrand/Эмгранд;Emgrand 7/Эмгранд 7;Emgrand X7/Эмгранд Х7;Okavango/Окаванго;Preface/Префейс;Cityray/Ситирей",
    "Haval": "Jolion/Джолион;F7/Ф7;F7x/Ф7х;Dargo/Дарго;Dargo X/Дарго Икс;M6/М6;H2/Н2;H3/Н3;H5/Н5;H6/Н6;H7/Н7;H9/Н9",
    "Chery": "Tiggo/Тигго;Tiggo 2/Тигго 2;Tiggo 3/Тигго 3;Tiggo 4/Тигго 4;Tiggo 4 New/Тигго 4 Нью/Новый Тигго 4;Tiggo 4 Pro/Тигго 4 Про;Tiggo 7/Тигго 7;Tiggo 7 Pro/Тигго 7 Про;Tiggo 7 Pro Max/Тигго 7 Про Макс;Tiggo 8/Тигго 8;Tiggo 8 Pro/Тигго 8 Про;Tiggo 8 Pro Max/Тигго 8 Про Макс;Tiggo 9/Тигго 9;Arrizo 8/Арризо 8;M11;Amulet/Амулет",
    "Changan": "CS35;CS35 Plus/CS35 Плюс;CS55;CS55 Plus/CS55 Плюс;CS75;CS75 Plus/CS75 Плюс;UNI-K/Юни К;UNI-T/Юни Т;UNI-V/Юни В;Alsvin/Алсвин;Eado/Эадо;Lamore/Ламоре",
    "Exeed": "LX;TXL;VX;RX",
    "Omoda": "C5/С5;S5/С5 седан;S5 GT/С5 ГТ;C7/С7",
    "Jaecoo": "J7/Джей 7;J8/Джей 8",
    "Belgee": "X50/Х50;X70/Х70;S50/С50",
    "GAC": "GS3;GS4;GS5;GS8;M8;Empow/Эмпоу",
    "Jetour": "Dashing/Дашинг;X70/Х70;X70 Plus/Х70 Плюс;X90 Plus/Х90 Плюс;T2/Т2",
    "Great Wall": "Hover/Ховер;Hover H3/Ховер Н3;Hover H5/Ховер Н5;Wingle/Вингл;Poer/Поэр",
    "Tank": "300;500;700",
    "Moskvich": "3/3;3e/3е;6;8",
    "Daewoo": "Nexia/Нексия;Matiz/Матиз;Gentra/Джентра;Lanos/Ланос",
    "Ravon": "R2/Р2;R3/Р3;R4/Р4;Gentra/Джентра",
    "Datsun": "on-DO/он-ДО;mi-DO/ми-ДО",
    "Fiat": "Albea/Альбеа;Punto/Пунто;Doblo/Добло;Ducato/Дукато;500",
    "Lifan": "Solano/Солано;X50/Х50;X60/Х60;X70/Х70;Smily/Смайли",
    "Dongfeng": "AX7;580;H30 Cross",
    "FAW": "Besturn X40;Bestune T77;Bestune T99",
    "Dacia": "Logan/Логан;Sandero/Сандеро;Duster/Дастер;Jogger/Джоггер",
    "Tesla": "Model 3/Модель 3;Model Y/Модель Y;Model S;Model X;Cybertruck",
}
EXTRA_BRANDS={
    "хавейл":"Haval","хавал":"Haval","хавэйл":"Haval","чери":"Chery","черри":"Chery",
    "changan":"Changan","чанган":"Changan","чанъань":"Changan","exeed":"Exeed","эксид":"Exeed",
    "omoda":"Omoda","омода":"Omoda","jaecoo":"Jaecoo","джейку":"Jaecoo",
    "belgee":"Belgee","белджи":"Belgee","gac":"GAC","гак":"GAC","jetour":"Jetour","джетур":"Jetour",
    "tank":"Tank","танк":"Tank","moskvich":"Moskvich","москвич":"Moskvich",
    "daewoo":"Daewoo","дэу":"Daewoo","деу":"Daewoo","ravon":"Ravon","равон":"Ravon",
    "datsun":"Datsun","датсун":"Datsun","fiat":"Fiat","фиат":"Fiat",
    "lifan":"Lifan","лифан":"Lifan","dongfeng":"Dongfeng","донгфенг":"Dongfeng","faw":"FAW",
    "dacia":"Dacia","дачия":"Dacia","tesla":"Tesla","тесла":"Tesla",
    "land rover":"Land Rover","ленд ровер":"Land Rover","ланд ровер":"Land Rover",
    "great wall":"Great Wall","грейт вол":"Great Wall","мерседес бенц":"Mercedes-Benz",
}
def model_key(text):
    return re.sub(r"[\s‐‑–—-]+","",str(text or "").casefold().replace("ё","е"))

MODELS={}
ALIASES={}
BARE=defaultdict(set)
for brand,raw in _DATA.items():
    names=[]
    for group in raw.split(";"):
        name,*aliases=group.split("/")
        names.append(name)
        for variant in (name,*aliases):
            k=model_key(variant)
            # Refuse to silently resolve an ambiguous spelling *within* a make.
            if (brand,k) in ALIASES and ALIASES[brand,k]!=name:
                raise ValueError(f"Ambiguous {brand}: {variant}")
            ALIASES[brand,k]=name
            BARE[k].add((brand,name))
    MODELS[brand]=tuple(names)

def canonical_model(brand,model):
    return ALIASES.get((brand,model_key(model)),str(model or "").strip())

def bare_choices(value):
    return BARE.get(model_key(value),set())

def unique_model(value):
    choices=bare_choices(value)
    # Bare numeric entries risk mistaking year, rpm, or codes for a vehicle.
    if len(choices)==1 and not re.fullmatch(r"\d+",value.strip()):
        candidate=next(iter(choices))
        if len(model_key(value))>=3:return candidate
    return None

def catalog_stats():
    return len(MODELS),sum(map(len,MODELS.values())),len(ALIASES)
