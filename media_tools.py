"""Bounded local audio measurements and metadata-free photo previews."""
import base64
import io
import os
import subprocess

RATE = 16000
SECONDS = 20


def preview(path):
    from PIL import Image, ImageOps
    with Image.open(path, formats=("JPEG", "PNG", "WEBP")) as img:
        max_pixels = 8_000_000 if os.getenv("AUTODOCTOR_MAX_IMAGE_PIXELS") == "8000000" else 16_000_000
        if img.width * img.height > max_pixels or min(img.size) < 80:
            raise ValueError("image size")
        if img.format == "JPEG":
            img.draft("RGB", (1280, 1280))
        img.thumbnail((1280, 1280))
        out = io.BytesIO()
        ImageOps.exif_transpose(img).convert("RGB").save(out, "JPEG", quality=85)
        return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def sound(path):
    import imageio_ffmpeg
    with open(path, "rb") as src:
        pcm = subprocess.run([
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-nostdin",
            "-protocol_whitelist", "pipe", "-threads", "1", "-i", "pipe:0",
            "-vn", "-t", str(SECONDS), "-ac", "1", "-ar", str(RATE),
            "-f", "s16le", "pipe:1"
        ], stdin=src, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=18, check=True).stdout
    import numpy as np
    return measure(np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768)


class SoundResult(str):
    """String-compatible result plus a small structured numeric feature vector."""
    def __new__(cls,text,features):
        value=super().__new__(cls,text)
        value.features=features
        return value


def measure(samples):
    """Report observable acoustic features; never infer a failed part from a sound frequency."""
    import numpy as np
    samples = np.asarray(samples,dtype=np.float32).reshape(-1)[:RATE*SECONDS]
    if len(samples) < RATE * 2:
        return "Слишком короткая запись. Нужно от 2 секунд."
    if not np.all(np.isfinite(samples)):
        return "Запись содержит некорректные данные."
    if np.mean(abs(samples) > .995) > .01:
        return "Перегрузка микрофона. Пришли уже имеющуюся запись без перегрузки. Не воспроизводи шум специально."
    # Remove a constant recorder bias. A silent track with DC offset is not sound.
    samples=samples-np.mean(samples)
    if np.sqrt(np.mean(samples**2)) < .003:
        return "Слишком тихо для оценки спектра."
    frames = samples[:len(samples)//1600*1600].reshape(-1,1600)
    power = abs(np.fft.rfft(frames*np.hanning(1600)))**2
    power[:,:4] = 0  # reject DC / very-low-frequency handling noise
    levels = np.sqrt(np.mean(frames**2,axis=1))
    # Silence must not dominate the median FFT or turn a clean tone into a
    # misleading 0 Hz peak. Require an adequate audible portion first.
    active=levels>=max(.003,float(np.percentile(levels,90))*.05)
    if np.count_nonzero(active)<20:
        return "Полезного звука меньше двух секунд. Пришли уже имеющуюся более длинную запись."
    if np.mean(active)<.5:
        return "Большая часть записи слишком тихая для устойчивой оценки. Пришли уже имеющуюся запись с более отчётливым звуком."
    spectrum = np.median(power[active],axis=0)
    peak = int(spectrum.argmax())
    summary = f"Измерено {len(frames)/10:.1f} с. "
    # Pooled spectral energy (10 Hz bins); compare observable frequency bands only.
    bands = (np.sum(power[active,4:30]),np.sum(power[active,30:150]),np.sum(power[active,150:]))
    band_names = ("40–300 Гц (низкие частоты)","300–1500 Гц (средние частоты)",
                  "1500–8000 Гц (высокие частоты)")
    total = sum(bands)
    if total > 0 and max(bands)/total >= .55:
        summary += "Преобладает диапазон " + band_names[int(np.argmax(bands))] + ". "
    low,high = np.percentile(levels,[10,90])
    if high > max(low,.003)*4:
        summary += "Уровень звука заметно меняется. "
    if not np.isfinite(total) or total < 1e-10:
        return "Не удалось выделить полезный спектр."
    stable = float(np.mean(abs(power[active].argmax(axis=1)-peak)<=2))
    peak_fraction=float(spectrum[peak]/max(spectrum.sum(),1e-12))
    ratios=[float(b/total*100) for b in bands]
    positive=spectrum[4:]+1e-12
    flatness=float(np.exp(np.mean(np.log(positive)))/np.mean(positive))
    # Count distinct, abrupt amplitude rises relative to the surrounding recording
    # at 100 Hz resolution, not "knocks" or any diagnostic label.
    chunks=samples[:len(samples)//160*160].reshape(-1,160)
    envelope=np.sqrt(np.mean(chunks**2,axis=1))
    med=float(np.median(envelope)); floor=max(med,.003)
    jumps=np.where((envelope[1:]>floor*3)&(envelope[1:]>envelope[:-1]*2))[0]+1
    events=[] 
    for j in jumps:
        if not events or j-events[-1]>=10:
            events.append(j)
    # Repeating amplitude modulation only when normalized autocorrelation
    # exhibits a clear peak in the observable 1–20 Hz interval.
    modulation=0.
    z=envelope-np.mean(envelope)
    energy=float(np.dot(z,z))
    if len(z)>=300 and energy>1e-7 and np.std(envelope)>max(.002,med*.08):
        corr=np.correlate(z,z,mode="full")[len(z)-1:]/energy
        candidates=[lag for lag in range(5,min(101,len(corr)-1))
                    if corr[lag]>=.45 and corr[lag]>=corr[lag-1] and corr[lag]>corr[lag+1]]
        if candidates:
            # First peak close to strongest reduces octave/submultiple ambiguity.
            best=max(float(corr[lag]) for lag in candidates)
            lag=next(lag for lag in candidates if corr[lag]>=best*.9)
            modulation=round(100/lag,2)
    if peak_fraction<.08:
        summary+="Устойчивого выраженного тона не выделено. "
        stable=0.
    elif stable<.55:
        summary+="Основная частота меняется. "
    else:
        kind="Высокий устойчивый тон" if peak>=100 else "Устойчивый тон"
        summary+=f"{kind} около {peak*10} Гц. "
    summary+=f"Энергия спектра: низкие {ratios[0]:.0f}%, средние {ratios[1]:.0f}%, высокие {ratios[2]:.0f}%. "
    if events:
        summary+=f"Резких всплесков громкости: {len(events)}. "
    if modulation:
        summary+=f"Повторение изменения уровня: примерно {modulation:g} Гц. "
    # Track prominent tones over time only in frames with a resolved peak.
    # This is not engine RPM and cannot label a source or a failed component.
    dominant=np.argmax(power,axis=1)
    prominence=np.max(power,axis=1)/np.maximum(power.sum(axis=1),1e-12)
    good=active & (prominence>=.20)
    if np.count_nonzero(good)>=max(20,len(frames)*.5):
        usable=dominant[good]*10
        lower,upper=np.percentile(usable,[10,90])
        if upper-lower>=max(100,lower*.30):
            summary+=f"Выраженный тон менялся примерно от {lower:.0f} до {upper:.0f} Гц (10–90-й процентили). "
    # Check for periodically spaced prominent peaks, rather than naming a part.
    if len(events)>=4:
        intervals=np.diff(events)/100
        med_interval=float(np.median(intervals))
        if med_interval>=.1 and np.median(abs(intervals-med_interval))/med_interval<=.12 and np.mean(abs(intervals-med_interval)<=med_interval*.25)>=.8:
            summary+=f"Всплески повторялись с интервалом примерно {med_interval:.2f} с. "
    if flatness>.45:
        summary+="Спектр широкополосный; выраженный тон может быть скрыт фоновым шумом. "
    summary+="Это признаки записи, не обороты двигателя и не распознавание детали. Источник звука по частоте определить нельзя."
    features={"version":2,"duration":len(frames)/10,"low":ratios[0],"mid":ratios[1],"high":ratios[2],
              "peak":float(peak*10),"stability":stable,"flatness":max(0.,min(1.,flatness)),
              "modulation":modulation,"transient_rate":len(events)/(len(chunks)/100),
              "relative_level_db":float(20*np.log10(max(1e-5,np.sqrt(np.mean(samples**2)))))}
    from sound_diagnostics import profile
    features["profile"] = profile(samples, RATE)
    return SoundResult(summary,features)
