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


def measure(samples):
    """Report observable acoustic features; never infer a failed part from a sound frequency."""
    import numpy as np
    samples = np.asarray(samples,dtype=np.float32).reshape(-1)[:RATE*SECONDS]
    if len(samples) < RATE * 2:
        return "Слишком короткая запись. Нужно от 2 секунд."
    if not np.all(np.isfinite(samples)):
        return "Запись содержит некорректные данные."
    if np.sqrt(np.mean(samples**2)) < .003:
        return "Слишком тихо для оценки спектра."
    if np.mean(abs(samples) > .995) > .01:
        return "Перегрузка микрофона. Запиши звук с большего расстояния."
    frames = samples[:len(samples)//1600*1600].reshape(-1,1600)
    power = abs(np.fft.rfft(frames*np.hanning(1600)))**2
    power[:,:4] = 0  # reject DC / very-low-frequency handling noise
    spectrum = np.median(power,axis=0)
    peak = int(spectrum.argmax())
    summary = f"Измерено {len(frames)/10:.1f} с. "
    # Pooled spectral energy (10 Hz bins); compare observable frequency bands only.
    bands = (np.sum(power[:,4:30]),np.sum(power[:,30:150]),np.sum(power[:,150:]))
    band_names = ("40–300 Гц (низкие частоты)","300–1500 Гц (средние частоты)",
                  "1500–8000 Гц (высокие частоты)")
    total = sum(bands)
    if total > 0 and max(bands)/total >= .55:
        summary += "Преобладает диапазон " + band_names[int(np.argmax(bands))] + ". "
    levels = np.sqrt(np.mean(frames**2,axis=1))
    low,high = np.percentile(levels,[10,90])
    if high > max(low,.003)*4:
        summary += "Уровень звука заметно меняется. "
    if spectrum.sum() < 1e-6 or spectrum[peak] < spectrum.sum()*.08:
        return summary + "Устойчивого выраженного тона не выделено. Источник звука по спектру определить нельзя."
    stable = np.mean(abs(power.argmax(axis=1)-peak)<=2)
    if stable < .55:
        return summary + "Основная частота меняется. Источник звука по спектру определить нельзя."
    kind = "Высокий устойчивый тон" if peak >= 100 else "Устойчивый тон"
    return summary + f"{kind} около {peak*10} Гц. Источник звука по частоте определить нельзя."
