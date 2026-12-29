"""Finta sounddevice: una scheda ASIO a 8 ingressi con un tono diverso per ognuno, una WASAPI. Il ponte vero ci gira sopra."""
import math
import os
import struct
import threading
import time
import types


class PortAudioError(Exception):
    pass


class WasapiSettings:
    def __init__(self, exclusive=False):
        self._streaminfo = types.SimpleNamespace(flags=int(exclusive))


class AsioSettings:
    def __init__(self, channel_selectors):
        self.canali = channel_selectors


def _terminate():
    pass


_initialize = _terminate
DISPOSITIVI = [{"name": "Scheda finta 8", "hostapi": 0, "max_input_channels": 8, "max_output_channels": 2, "default_samplerate": 48000.0},
               {"name": "Microfono finto", "hostapi": 1, "max_input_channels": 2, "max_output_channels": 0, "default_samplerate": 48000.0},
               {"name": "Cuffie finte", "hostapi": 1, "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000.0},
               {"name": "Vecchia strada", "hostapi": 2, "max_input_channels": 2, "max_output_channels": 2, "default_samplerate": 44100.0}]


def query_hostapis():
    return [{"name": n} for n in ("ASIO", "Windows WASAPI", "MME")]


def query_devices():
    return DISPOSITIVI


def check_input_settings(i, canali, tipo, extra, freq):
    if freq > 48000:
        raise PortAudioError("Invalid sample rate")


check_output_settings = check_input_settings
SUONATO = bytearray()
FRETTA = 1.0          # 1.5 = driver che ripete pacchetti


class _Stato:
    input_overflow = input_underflow = output_underflow = False


class RawInputStream:
    def __init__(self, device, channels, samplerate, callback, extra_settings=None, dtype=None, latency=None):
        self.due = isinstance(device, tuple)
        self.canali, self.esce = channels if self.due else (channels, 0)
        for e in extra_settings if self.due else (extra_settings,):
            if isinstance(e, WasapiSettings) and e._streaminfo.flags != 0b1001:
                raise PortAudioError("WASAPI senza sondaggio")
        extra = extra_settings[0] if self.due else extra_settings
        self.quali = extra.canali if isinstance(extra, AsioSettings) else list(range(self.canali))
        if samplerate == 192000:
            raise PortAudioError("Error opening stream: Invalid sample rate [PaErrorCode -9997]")
        self.passo = {"int16": 2, "int24": 3, "float32": 4}[dtype[1]] * self.esce if self.due else 0
        self.freq, self.cb, self.latency, self.va = samplerate, callback, (0.005, 0.005) if self.due else 0.005, False

    def start(self):
        self.va = True
        self.filo = threading.Thread(target=self._gira)
        self.filo.start()

    def _gira(self):
        n, k, t0 = 480, 0, time.monotonic()
        while self.va:
            dati = bytearray()
            for i in range(k, k + n):
                for c in self.quali:         # ingresso c: tono a 100*(c+1) Hz, ampiezza 0,1*(c+1)
                    dati += struct.pack("<i", int(0.1 * (c + 1) * 8388607 * math.sin(2 * math.pi * 100 * (c + 1) * i / self.freq)))[:3]
            k += n
            if self.due:
                fuori = bytearray(n * self.passo)
                self.cb(bytes(dati), memoryview(fuori), n, None, _Stato)
                SUONATO.extend(fuori)
            else:
                self.cb(bytes(dati), n, None, _Stato)
            time.sleep(max(0, t0 + k / self.freq / FRETTA - time.monotonic()))

    def stop(self):
        self.va = False
        self.filo.join()

    def close(self):
        pass


RawStream = RawInputStream
if os.environ.get("SD_ENABLE_ASIO") != "1":
    raise ImportError("ASIO non chiesto")
