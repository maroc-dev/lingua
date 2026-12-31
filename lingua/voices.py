"""Reads words and sentences aloud, with Lingua's own voices and the ones installed in Windows."""
import math
import queue
import sys
import threading
from contextlib import suppress

from loguru import logger
from PyQt5.QtCore import QObject, pyqtSignal

from lingua import speakers

# Language packs add OneCore voices; the classic SAPI list only has the older desktop ones.
ONECORE, CLASSIC = r"SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens", r"SOFTWARE\Microsoft\Speech\Voices\Tokens"
LANGUAGE_IDS = {0x09: "en", 0x04: "zh", 0x11: "ja", 0x12: "ko", 0x19: "ru",
                0x16: "pt", 0x07: "de"}  # primary language of a Windows LCID
LONGEST = 500
STEP = 50  # ms between checks for a newer request while a voice speaks
IDLE = 60  # seconds without a request until the last model leaves the memory
FAILED = "Lingua could not read that aloud. Choose another voice on the Pronunciation page or add one in Windows."


def _text(winreg, key, name):
    value = winreg.QueryValueEx(key, name)[0]
    if not isinstance(value, str):
        raise ValueError(name)
    return value


def installed():
    """(token id, name, language codes) of every voice Microsoft ships, read fresh so a voice added while Lingua runs
    counts. Other vendors' voices may send the text to a cloud service, so they are left out."""
    if sys.platform != "win32":
        return []
    import winreg
    found, seen = [], set()
    for root in (ONECORE, CLASSIC):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as tokens:
                index = 0
                while True:
                    try:
                        key = winreg.EnumKey(tokens, index)
                    except OSError:  # the end of the list, also when a voice was removed while we read it
                        break
                    index += 1
                    try:
                        with winreg.OpenKey(tokens, key + r"\Attributes") as attributes:
                            name, lcids = _text(winreg, attributes, "Name"), _text(winreg, attributes, "Language")
                            if root == CLASSIC and _text(winreg, attributes, "Vendor") != "Microsoft":
                                continue
                        codes = {LANGUAGE_IDS.get(int(part, 16) & 0x3FF) for part in lcids.split(";") if part.strip()}
                    except (OSError, ValueError):
                        continue
                    codes.discard(None)
                    if (name, frozenset(codes)) not in seen:  # the same voice is often in both lists
                        seen.add((name, frozenset(codes)))
                        found.append((rf"HKEY_LOCAL_MACHINE\{root}\{key}", name, codes))
        except OSError:
            continue
    return found


def choices(found, language):
    """(token id, name) of the voices in `found` for a language, any region."""
    return [(token, name) for token, name, codes in found if language in codes]


def offered(found, language):
    """The same with Lingua's own voices. The first one speaks until somebody chooses: Darian for English, and a voice of
    Windows for the other languages."""
    own, windows = speakers.choices(language), choices(found, language)
    return own + windows if language == "en" else windows + own


def sapi_rate(speed):
    """SAPI goes from a third (-10) to three times (10) the normal speed."""
    return round(10 * math.log(max(0.5, min(1.5, speed)), 3))


class Voices(QObject):
    failed = pyqtSignal(str)  # a short sentence for the user, never the text to be said

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self._jobs, self._thread, self._closed = queue.SimpleQueue(), None, False
        self._own = False  # whether one of Lingua's own voices was asked

    def choices(self, language):
        return offered(installed(), language)

    def available(self, language) -> bool:
        return bool(self.choices(language))

    def say(self, text, language):
        """Returns at once. A new call, or an empty text, stops what is still being said."""
        if self._closed:
            return
        self._jobs.put((str(text)[:LONGEST], language))
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="voices", daemon=True)
            self._thread.start()

    def close(self):
        """Stops at once; the worker lets go of the voice on its own. When this returns, Lingua's own voices are silent and
        stay so. The worker cuts the ones of Windows."""
        self._closed = True
        self._jobs.put(None)
        if self._own:
            with suppress(OSError):
                speakers.silence()

    def _cancelled(self):
        return self._closed or not self._jobs.empty()

    def _run(self):
        started = False
        try:
            while (job := self._latest()) is not None:
                try:
                    if job[0] and not started:  # tried again for every request until it works
                        com_start()
                        started = True
                    if not self._speak(*job):
                        self.failed.emit(FAILED)
                except Exception as exc:  # one bad request must not end the worker
                    logger.warning("voice failed: {}", type(exc).__name__)
                    self.failed.emit(FAILED)
                job = None  # what was read aloud isn't kept until the next request
        finally:
            if started:
                com_end()

    def _speak(self, text, language):
        """False when no voice for the language could say it."""
        if self._own:  # the last text can still be heard when its device started late
            with suppress(OSError):
                speakers.silence()
        if not text:
            return True
        found = dict(self.choices(language))
        saved = self.settings.voices.get(language)
        tokens = sorted(found, key=lambda token: token != saved)
        for token in tokens:
            if self._cancelled():
                return True
            try:
                own = token.partition(":")[0] in speakers.NAMES
                self._own |= own
                speaker = (speakers.Speaker(token, max(0.5, min(1.5, self.settings.voice_rate)),
                                            self._cancelled) if own
                           else Speaker(token, sapi_rate(self.settings.voice_rate)))
            except OSError as exc:
                logger.warning("voice {} failed: {}", found[token], exc)
                continue
            speaking = False
            try:
                if self._cancelled():
                    return True
                speaking = True
                speaker.speak(text)
                while not speaker.wait(STEP):
                    if self._cancelled():
                        return True
                speaking = False
                return True
            except OSError as exc:
                logger.warning("voice {} failed: {}", found[token], exc)
            finally:
                try:
                    if speaking:  # also after an error, or two voices could talk at once
                        speaker.stop()
                except OSError as exc:
                    logger.warning("voice {} did not stop: {}", found[token], exc)
                finally:
                    speaker.close()
        return self._cancelled()

    def _latest(self):
        try:
            job = self._jobs.get(timeout=IDLE)
        except queue.Empty:
            speakers.Speaker.forget()
            job = self._jobs.get()
        while job is not None and not self._jobs.empty():
            job = self._jobs.get()
        return job


if sys.platform == "win32":
    import ctypes
    from ctypes import POINTER, byref, c_long, c_ulong, c_void_p, c_wchar_p

    SPF_ASYNC, SPF_PURGEBEFORESPEAK, SPF_IS_NOT_XML = 1, 2, 16
    # Positions in the COM tables, counted from sapi.h.
    RELEASE, TOKEN_SET_ID = 2, 15
    VOICE_SET_VOICE, VOICE_SPEAK, VOICE_GET_STATUS, VOICE_SET_RATE, VOICE_WAIT = 18, 20, 22, 28, 32
    ole32 = ctypes.OleDLL("ole32")
    uninitialize = ctypes.WinDLL("ole32").CoUninitialize
    uninitialize.restype = None  # it returns nothing, unlike the rest of ole32
    free = ctypes.WinDLL("ole32").CoTaskMemFree
    free.restype = None

    def com_start():
        ole32.CoInitializeEx(None, 0)  # raises when it fails, so com_end only follows a success

    def com_end():
        uninitialize()

    class GUID(ctypes.Structure):
        _fields_ = [("data", ctypes.c_byte * 16)]

        def __init__(self, text):
            super().__init__()
            ole32.CLSIDFromString(text, byref(self))

    def _create(clsid, iid):
        result = c_void_p()
        # In this process only, so whole-PC capture leaves the voice out like the rest of Lingua.
        ole32.CoCreateInstance(byref(GUID(clsid)), None, 1, byref(GUID(iid)), byref(result))
        return result

    def _call(target, index, *args, kinds=(), result=ctypes.HRESULT):
        table = ctypes.cast(target, POINTER(POINTER(c_void_p))).contents
        return ctypes.WINFUNCTYPE(result, c_void_p, *kinds)(table[index])(target, *args)

    class Speaker:
        """A fresh SAPI voice for one request, so it plays on the current default output and one failure stays there."""

        def __init__(self, token, rate):
            self._voice = _create("{96749377-3391-11D2-9EE3-00C04F797396}", "{6C44DF74-72B9-4992-A1EC-EF996E0422D4}")
            try:
                chosen = _create("{EF411752-3736-4CB4-9C8C-8EF4CCB58EFE}", "{14056589-E16C-11D2-BB90-00C04F8EE6C0}")
                try:
                    _call(chosen, TOKEN_SET_ID, None, token, False, kinds=(c_wchar_p, c_wchar_p, c_long))
                    _call(self._voice, VOICE_SET_VOICE, chosen, kinds=(c_void_p,))
                finally:
                    _call(chosen, RELEASE, result=c_ulong)
                _call(self._voice, VOICE_SET_RATE, rate, kinds=(c_long,))
            except OSError:
                self.close()
                raise

        def speak(self, text):
            _call(self._voice, VOICE_SPEAK, text, SPF_ASYNC | SPF_IS_NOT_XML, None, kinds=(c_wchar_p, c_ulong, c_void_p))

        def wait(self, ms):
            """True when the voice is done; raises when the sound could not be played."""
            done = _call(self._voice, VOICE_WAIT, ms, kinds=(c_ulong,), result=c_long)
            if done < 0:
                raise ctypes.WinError(done)
            if done == 1:  # S_FALSE: still speaking
                return False
            status, bookmark = (c_long * 16)(), c_void_p()  # SPVOICESTATUS is 52 bytes
            _call(self._voice, VOICE_GET_STATUS, byref(status), byref(bookmark), kinds=(c_void_p, c_void_p))
            free(bookmark)
            if status[2] < 0:  # hrLastResult
                raise ctypes.WinError(status[2])
            return True

        def stop(self):
            _call(self._voice, VOICE_SPEAK, None, SPF_PURGEBEFORESPEAK, None, kinds=(c_wchar_p, c_ulong, c_void_p))

        def close(self):
            _call(self._voice, RELEASE, result=c_ulong)
else:
    def com_start():
        pass

    def com_end():
        pass

    class Speaker:
        def __init__(self, token, rate):
            raise OSError("voices need Windows")
