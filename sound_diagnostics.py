"""Conservative acoustic triage. Heuristics, not a trained fault classifier.

Sources for contextual checks (not frequency-to-component mappings):
https://www.gates.com/content/dam/documents-library/operating-manuals/preventive-maintenance-manual-en.pdf
https://aem65.moogparts.com/content/dam/marketing/emea/moog/pdf/technical-tips/lv/uae/MOOG-ESB-Diagnosis-of-worn-wheel-end-bearings.pdf
https://www.theaa.com/car-care/advice/servicing/how-to-tell-if-your-brake-pads-or-discs-need-replacing
"""
import re
import math

PROFILE_LIMITS = {
    "active_fraction": (0, 1), "tonal_fraction": (0, 1),
    "tone_hz": (0, 8000), "tone_span": (0, 8000),
    "centroid": (0, 8000), "rolloff": (0, 8000),
    "spectral_flux": (0, 2), "crest": (1, 200),
    "impact_rate": (0, 100), "impact_regularity": (0, 1),
}


def profile(samples, rate=16000):
    """Short windows resolve transients; long windows resolve prominent tones.
    All values describe a recording, not its source; bounded to 20 seconds."""
    import numpy as np
    x = np.asarray(samples, dtype=np.float64).reshape(-1)[:rate*20]
    n = 2048
    hop = 512
    window = np.hanning(n)
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::hop]
    rms = np.sqrt(np.mean(frames**2, axis=1))
    active = rms >= max(.003, float(np.percentile(rms, 90))*.05)
    if not np.any(active):
        return None
    power = np.abs(np.fft.rfft(frames*window))**2
    freq = np.fft.rfftfreq(n, 1/rate)
    power[:, freq < 40] = 0
    normalized = power / np.maximum(power.sum(axis=1, keepdims=True), 1e-12)
    peaks = np.argmax(normalized, axis=1)
    # Energy clustered within the resolved peak, rather than a single FFT bin.
    near = np.abs(np.arange(len(freq))[None, :] - peaks[:,None]) <= 2
    concentration = np.sum(normalized*near, axis=1)
    tonal = active & (concentration >= .38)
    tones = freq[peaks[tonal]]
    tone_hz = float(np.median(tones)) if len(tones) else 0.
    span = float(np.diff(np.percentile(tones,[10,90]))[0]) if len(tones) else 0.
    centroid = float(np.median((normalized[active]*freq).sum(axis=1)))
    rolloff = float(np.median(freq[np.argmax(np.cumsum(normalized[active],axis=1)>=.85,axis=1)]))
    # Spectral flux independent of absolute recorder gain.
    amp = np.sqrt(normalized)
    flux = np.sqrt(np.sum((amp[1:]-amp[:-1])**2,axis=1))
    good_pairs = active[1:] & active[:-1]
    flux_value = float(np.percentile(flux[good_pairs],75)) if np.any(good_pairs) else 0.
    # Brief impulses: local envelope change at 5 ms, separated by at least 45 ms.
    step = rate//200
    chunks = x[:len(x)//step*step].reshape(-1,step)
    env = np.sqrt(np.mean(chunks**2,axis=1))
    background = max(.003,float(np.median(env)))
    events = []
    for i in np.flatnonzero((env[1:] > np.maximum(background*2.7,env[:-1]*2.2)) & (env[1:] > .012))+1:
        if not events or i-events[-1]>=9:
            events.append(int(i))
    regularity = 0.
    if len(events)>=4:
        intervals = np.diff(events)
        center = np.median(intervals)
        regularity = float(np.mean(np.abs(intervals-center)<=center*.20))
    crest = float(np.max(np.abs(x))/max(np.sqrt(np.mean(x*x)),1e-12))
    values = dict(active_fraction=float(active.mean()),
                  tonal_fraction=float(tonal.sum()/active.sum()),
                  tone_hz=tone_hz,tone_span=span,centroid=centroid,rolloff=rolloff,
                  spectral_flux=flux_value,crest=crest,
                  impact_rate=len(events)/(len(chunks)/200),
                  impact_regularity=regularity)
    return {k:round(max(lo,min(hi,values[k])),4) for k,(lo,hi) in PROFILE_LIMITS.items()}


def checked_profile(value):
    if not isinstance(value,dict):
        return None
    out = {}
    for key,(lo,hi) in PROFILE_LIMITS.items():
        v = value.get(key)
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not lo<=v<=hi:
            return None
        out[key]=round(v,4)
    return out


def patterns(features):
    p = checked_profile((features or {}).get("profile"))
    if not p or p["active_fraction"]<.5:
        return ("unclear",)
    result=[]
    if p["tonal_fraction"]>=.55:
        if p["tone_hz"]>=950:
            result.append("whistle")
        elif p["tone_hz"]<=350:
            result.append("hum")
        else:
            result.append("tone")
        if p["tone_span"]>=max(100,p["tone_hz"]*.28):
            result.append("variable")
    if p["impact_rate"]>=.8 and p["crest"]>=2.8:
        result.append("repeated_impacts" if p["impact_regularity"]>=.75 else "impacts")
    if p["tonal_fraction"]<.35 and p["centroid"]>=1000 and p["rolloff"]>=2400:
        result.append("broadband")
    if (features or {}).get("modulation",0)>=1:
        result.append("pulsing")
    return tuple(result or ["unclear"])


NAMES = {
    "whistle":"выраженный высокий тон (похож на свист/писк)",
    "hum":"выраженный низкий тон (похож на гул)",
    "tone":"выраженный тон средней частоты",
    "variable":"частота тона меняется",
    "repeated_impacts":"серия примерно равномерных резких всплесков",
    "impacts":"отдельные резкие всплески",
    "broadband":"широкополосный шум (возможен скрежет, ветер или фон)",
    "pulsing":"периодические изменения громкости",
    "unclear":"характерный рисунок устойчиво не выделен",
}
# Context is supplied by the owner; never infer vehicle speed, load or RPM from audio.
# The same waveform can come from unrelated parts, music or voices.
CONTEXTS = {
    "brakes": r"тормо[зж]\w*|педал\w* тормо[зж]\w*",
    "wheel": r"колес\w*|ступиц\w*|скорост\w*|на ходу|в движении",
    "turn": r"поворот\w*|выворот\w*|рул\w*",
    "bumps": r"кочк\w*|ям\w*|неровност\w*|лежач\w*",
    "start": r"пуск\w*|запуск\w*|завод\w*|холодн\w*|прогрев\w*",
    "engine": r"двигател\w*|мотор\w*|под капот\w*|холост\w*|оборот\w*",
    "load": r"разгон\w*|нагрузк\w*|газу|газа|наддув\w*",
    "gear": r"передач\w*|сцеплен\w*|коробк\w*",
    "exhaust": r"выхлоп\w*|глушител\w*",
}
def contexts(text):
    text=(text or "").lower().replace("ё","е")
    result=set()
    for key,regex in CONTEXTS.items():
        for match in re.finditer(r"(?<!\w)(?:"+regex+r")(?!\w)",text):
            before=text[max(0,match.start()-35):match.start()]
            after=text[match.end():match.end()+22]
            if re.search(r"\b(?:не|нет|без|кроме)\s+(?:\w+\s+){0,3}$",before) or re.match(r"\s+(?:не\s+(?:влия\w*|меня\w*|слыш\w*|шум\w*|стуч\w*)|нет\b)",after):
                continue
            result.add(key)
            break
    return result


# Rules require BOTH a measured sound pattern and a compatible owner observation.
# List possibilities, not failed parts; safety always comes before recording.
RULES = (
    ({"brakes"},{"whistle","broadband","impacts","repeated_impacts","tone"},
     "Тормозная система: колодки, диски, защитный щиток или посторонний предмет. Если есть скрежет при торможении, не продолжай поездку до проверки тормозов.",
     "Звук был только при нажатии педали или также без торможения?"),
    ({"turn"},{"impacts","repeated_impacts"},
     "Приводы колёс и подвеска: ШРУС, крепления, шарниры. Требуется осмотр; по щелчкам нельзя определить сторону или конкретный шарнир.",
     "Щелчки уже слышались в повороте, при трогании или на ровной дороге?"),
    ({"bumps"},{"impacts","repeated_impacts","broadband"},
     "Подвеска и рулевое: стойки, шарниры, втулки, крепления и другие источники люфта. Нужен осмотр.",
     "Стук был на неровностях или также на месте?"),
    ({"start","engine"},{"whistle","tone"},
     "Подкапотный привод: ремень, натяжитель и ролики; возможны и другие вращающиеся детали или утечка воздуха.",
     "Писк уже возникал только при запуске или продолжался после прогрева?"),
    ({"wheel"},{"hum","tone","variable","broadband","pulsing"},
     "Колёсный узел, шины или трансмиссия: проверить ступичные подшипники, колёса и связанные детали. Не определяй сторону по одной записи.",
     "Гул ранее зависел больше от скорости машины или от оборотов двигателя?"),
    ({"start","engine"},{"impacts","repeated_impacts","pulsing"},
     "Двигатель и навесное оборудование: проверить смазку, клапанный механизм, привод ГРМ и крепления по регламенту именно этой модификации. Глухой сильный стук требует прекращения эксплуатации.",
     "Стук был на холодном двигателе, после прогрева или постоянно?"),
    ({"gear"},{"hum","tone","impacts","broadband"},
     "Трансмиссия и сцепление: уточнить связь с передачей и педалью, проверить у специалиста.",
     "Шум раньше возникал на определённой передаче или при нажатии сцепления?"),
    ({"exhaust"},{"pulsing","impacts","repeated_impacts","broadband"},
     "Выхлопная система: проверить герметичность и крепления у мастера; не находиться рядом с выхлопом в закрытом помещении.",
     "Изменился ли звук выхлопа или был слышен дополнительный дребезг?"),
    ({"load"},{"whistle","variable"},
     "Впуск, наддув (если есть) или привод агрегатов: проверить герметичность и вращающиеся узлы с учётом комплектации.",
     "Свист ранее менялся вместе с оборотами или только под нагрузкой?"),
)


def triage(features, symptoms=""):
    """Return a short deterministic, user-facing result even with no external API."""
    observed = patterns(features)
    context = contexts(symptoms)
    matches = [(hypothesis,question) for keys,signals,hypothesis,question in RULES
               if context & keys and set(observed) & signals]
    lines = ["Что различимо в записи: "+ "; ".join(NAMES[k] for k in observed)+"."]
    if matches:
        lines.append("С учётом твоего описания стоит проверить:")
        lines.extend("• "+h for h,_ in matches[:2])
        lines.append("Уточни по уже наблюдавшемуся: "+matches[0][1])
    else:
        if observed != ("unclear",) and not context:
            lines.append("Без места и условий появления звука нельзя отличить похожие шумы двигателя, колёс, тормозов и других узлов.")
        elif context:
            lines.append("Условия из описания есть, но акустика не даёт устойчивого подтверждения конкретной версии.")
        else:
            lines.append("Фоновый шум, речь или особенности микрофона могут скрывать неисправность.")
        lines.append("Уточни по уже наблюдавшемуся: откуда звук и когда он возникает — при пуске, торможении, повороте, на кочках или в движении?")
    lines.append("Это предварительное направление проверки, не доказательство поломки. Не воспроизводи шум специально и не заменяй детали только по записи. Нормальный звук не подтверждает безопасность автомобиля.")
    return "\n".join(lines)
