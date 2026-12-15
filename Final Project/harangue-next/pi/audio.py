"""Sample-rate helpers. The USB microphone only offers 48 kHz; the models want 16 kHz."""
import numpy as np

TARGET_RATE = 16000


class Decimator3:
    """Streaming 48 kHz -> 16 kHz: low-pass at 7 kHz, then keep every third sample.

    Chunks can be any length. The filter tail and the sample phase carry over, so
    the output is the same as filtering the whole recording at once.
    """

    def __init__(self, taps=63, cutoff_hz=7000.0, rate=48000):
        n = np.arange(taps) - (taps - 1) / 2
        fc = cutoff_hz / rate
        kernel = 2 * fc * np.sinc(2 * fc * n) * np.hamming(taps)
        self.kernel = (kernel / kernel.sum()).astype(np.float32)
        self.tail = np.zeros(taps - 1, dtype=np.float32)
        self.position = 0  # filtered samples produced so far, modulo 3

    def process(self, chunk):
        chunk = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if chunk.size == 0:
            return chunk
        joined = np.concatenate([self.tail, chunk])
        filtered = np.convolve(joined, self.kernel, mode="valid")  # same length as chunk
        self.tail = joined[-(self.kernel.size - 1):]
        first = (-self.position) % 3
        self.position = (self.position + filtered.size) % 3
        return filtered[first::3].astype(np.float32)


def resample_linear(samples, rate, target=TARGET_RATE):
    """Whole-file resampling for test recordings. Good enough for speech models."""
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    if rate == target or samples.size == 0:
        return samples
    count = int(round(samples.size / rate * target))
    source_times = np.arange(samples.size) / rate
    target_times = np.arange(count) / target
    return np.interp(target_times, source_times, samples).astype(np.float32)


def level_dbfs(samples):
    samples = np.asarray(samples, dtype=np.float32)
    if samples.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(samples * samples)))
    return round(20 * float(np.log10(rms + 1e-9)), 1)
